"""Run the local footage search and shot indexing service."""
import argparse
import json
import os
import re
import threading
import traceback
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import catalog
from crawler import Crawler
from drafts import assemble, interpret
from projects import Workspace
from semantic import SemanticIndex
from semantic_worker import SemanticWorker
from sequence import Sequence, page as ranked_page
from shots import ShotIndex, index_reel
from sources import SEARCH, SOURCES, browse, resolve_record
from vision import Encoder, Ranker, catalog_queries, probe

ROOT = Path(__file__).resolve().parent
MIME = {"html": "text/html; charset=utf-8", "css": "text/css; charset=utf-8",
        "js": "text/javascript; charset=utf-8", "jpg": "image/jpeg"}


def discovery_priority(clip, terms):
    title = clip["title"].casefold()
    exact = max((len(term.split()) for term in terms if term.casefold() in title), default=0)
    words = {word for term in terms for word in re.findall(r"[\w']+", term.casefold())}
    overlap = len(words.intersection(re.findall(r"[\w']+", title)))
    return (-exact, -overlap, clip["duration"] or 180)


class Search:
    PAGE_SIZE = 3

    def __init__(self, cache):
        self.index = ShotIndex(cache)
        self.lock = threading.RLock()
        self.model_lock = threading.Lock()
        self.reel_locks = [threading.Lock() for _ in range(32)]
        self.decode_slots = threading.Semaphore(3)
        self.encoder = None
        self.jobs = {}
        self.pools = {}

    def model(self):
        with self.model_lock:
            if self.encoder is None:
                self.encoder = Encoder()
            return self.encoder

    def start(self, query, avoid, terms, sources, deep, indexed_only, page, replace=True, sequence=False):
        anchors = [] if indexed_only else catalog.phrases(query, terms)
        if not indexed_only and not anchors:
            raise ValueError("Include a subject or mood to search the catalogs.")
        with self.lock:
            if replace:
                for key, job in self.jobs.items():
                    if job["kind"] == "search" and job["state"] == "running":
                        self.stop_search(key)
            return self.start_job("search", "Loading vision model and shot index", sources, anchors,
                                  self.run, query, avoid, deep, indexed_only, page, sequence)

    def start_draft(self, workspace, name, brief, duration, sources, indexed_only):
        beats = interpret(brief)
        if not beats:
            raise ValueError("Describe the footage or sequence you want.")
        return self.start_job("draft", "Breaking the brief into scenes", sources, [],
                              self.run_draft, workspace, name, beats, duration, indexed_only)

    def start_import(self, sources, links, mode):
        return self.start_job("import", "Finding reels to index", sources, [],
                              self.run_import, links, mode)

    def start_job(self, kind, stage, sources, terms, target, *args):
        with self.lock:
            if any(job["kind"] == kind and job["state"] == "running" for job in self.jobs.values()):
                raise RuntimeError(f"A {kind} is already running.")
            if len(self.jobs) >= 12:
                expired = next((key for key, job in self.jobs.items() if job.get("settled")), None)
                if expired:
                    self.jobs.pop(expired)
                    if expired in self.pools:
                        self.pools.pop(expired)[0].db.close()
            key = uuid.uuid4().hex
            self.jobs[key] = dict(kind=kind, state="running", stage=stage, candidates=0, processed=0,
                                  results={}, sources={source: dict(state="searching") for source in sources},
                                  terms=terms, issues=[], indexed=0, shots=0, reels={}, completed=[], next_page=None, cancelled=False)
        threading.Thread(target=self.guard_job, args=(key, target, sources, terms, *args), daemon=True).start()
        return key

    def guard_job(self, key, target, sources, terms, *args):
        try:
            target(key, sources, terms, *args)
        except Exception as error:
            with self.lock:
                job = self.jobs[key]
                if job["cancelled"]:
                    return
                job["state"] = "error"
                job["stage"] = "Indexing interrupted" if job["kind"] == "import" else "Search interrupted"
                job["issues"].append(str(error))
            traceback.print_exc()
        finally:
            with self.lock:
                self.jobs[key]["settled"] = True

    def stop_search(self, key):
        with self.lock:
            job = self.jobs.get(key)
            if not job or job["kind"] != "search":
                raise ValueError("Search not found.")
            if job["state"] == "running":
                for info in job["sources"].values():
                    if info["state"] == "searching":
                        info.update(state="partial",message=info.get("message") or "Stopped before catalog completion.")
                job.update(state="stopped", stage="Scan stopped", cancelled=True,
                           results={identity: clip for identity, clip in job["results"].items()
                                    if not clip.get("indexing")}, reels={})

    def status(self, key):
        with self.lock:
            job = self.jobs.get(key)
            if not job:
                return None
            rows = job["results"].values()
            if job.get("sequence"):
                # Use the same top-ten budget and deduplication as the offline audit.
                order = {id(m): n for n, (_, m) in enumerate(ranked_page(rows))}
                rows = [{**row, "moments": [{**m, "position": order.get(id(m))}
                         for m in row["moments"] if m["lane"] != "direct" or id(m) in order]}
                        for row in rows]
                rows = [row for row in rows if row["moments"]]
            return {**job, "results": sorted(rows,
                    key=lambda row: (-row["score"], row["title"], row["id"])),
                    "sources": {name: dict(state) for name, state in job["sources"].items()},
                    "issues": list(job["issues"]), "reels": dict(job["reels"]),
                    "completed": list(job["completed"])}

    def run(self, key, sources, anchors, query, avoid, deep, indexed_only, page, sequence=False):
        job = self.jobs[key]
        pool = catalog.Pool(query, anchors) if anchors else None
        with ThreadPoolExecutor(max_workers=len(SOURCES)) as discovery:
            streams = {s: catalog.pages(s, anchors, lambda: job["cancelled"]) for s in sources if anchors}
            track = {discovery.submit(next, stream, None): s for s, stream in streams.items()}
            ranker = Ranker(self.model(), query, avoid)
            verifier = Sequence(ranker, self.model(), self.index.frames) if sequence else None
            seen = set()
            with self.lock:
                job["sequence"] = sequence
                job["stage"] = "Searching live archives for this prompt" if anchors else "Checking indexed shots"
                if not anchors:
                    for source in sources:
                        job["sources"][source] = dict(state="cache", count=0)
            if indexed_only:
                for clip, windows, vectors in self.index.collection(sources):
                    if job["cancelled"]:
                        return
                    try:
                        match = self.evaluate(ranker, verifier, clip, windows, vectors)
                    except OSError as exc:
                        with self.lock:
                            job["issues"].append(f"Could not check {clip['title']}: {exc}")
                        continue
                    with self.lock:
                        if job["cancelled"]:
                            return
                        job["indexed"] += 1
                        job["shots"] += clip["shot_count"]
                        if match:
                            job["results"][clip["id"]] = match
                    seen.add(clip["id"])
            if pool:
                self.check_pool(key, sources, pool, ranker, verifier, seen, deep, discovery, streams, track)
        self.finish(key, "Search complete")

    def more(self, key):
        with self.lock:
            job = self.jobs.get(key)
            if not job or job["state"] != "done" or not job.get("next_page") or key not in self.pools:
                raise ValueError("No remaining catalog records for this search.")
            if any(j["kind"] == "search" and j["state"] == "running" for j in self.jobs.values()):
                raise ValueError("Another search is running.")
            job.update(state="running", settled=False, next_page=None, remaining=0, stage="Checking more ranked records")
            args = self.pools.pop(key)
            threading.Thread(target=self.guard_job, args=(key, self.resume, list(job["sources"]),
                             job["terms"], *args), daemon=True).start()

    def resume(self, key, sources, terms, *args):
        self.check_pool(key, sources, *args)
        self.finish(key, "Search complete")

    def check_pool(self, key, sources, pool, ranker, verifier, seen, deep,
                   discovery=None, streams=None, track=None):
        """Catalog reads continue independently of the cost of decoding a full reel."""
        job = self.jobs[key]
        track = track or {}
        checking = {}

        def inspect(source, row):
            if job["cancelled"]:
                return False
            try:
                reels = catalog.resolve(source, row)
            except (OSError, TypeError, ValueError, KeyError, IndexError) as exc:
                with self.lock:
                    info = job["sources"][source]
                    info["failed_records"] = info.get("failed_records",0)+1
                    if info["failed_records"]==1:
                        job["issues"].append(f"{SOURCES[source]} record unavailable: {exc}")
                return False
            added = False
            for reel in reels:
                with self.lock:
                    if job["cancelled"]:
                        break
                    if reel["id"] in seen:
                        continue
                    seen.add(reel["id"])
                    job["candidates"] += 1
                added = True
                self.analyze(key, reel, ranker, verifier)
            return added

        with ThreadPoolExecutor(max_workers=3) as video:
            while not job["cancelled"]:
                reading = set(track.values())
                with self.lock:
                    job["stage"] = "Searching live catalogs and checking footage" if reading else "Checking ranked footage"
                for source in sources:
                    if source in checking.values():
                        continue
                    row = pool.take(source)
                    if row:
                        checking[video.submit(inspect, source, row)] = source
                if not track and not checking:
                    break
                ready, _ = wait([*track, *checking], timeout=.4, return_when=FIRST_COMPLETED)
                for task in ready:
                    if job["cancelled"]:
                        return
                    if task in checking:
                        source = checking.pop(task)
                        task.result()
                        continue
                    source = track.pop(task)
                    result = task.result()
                    if result is not None:
                        phrase, rows, warning = result
                        count = pool.add(source, phrase, rows)
                        track[discovery.submit(next, streams[source], None)] = source
                    with self.lock:
                        state = job["sources"][source]
                        if result is None:
                            state["state"] = ("partial" if state.get("pages") else "error") if state.get("message") else "done"
                        else:
                            state["pages"] = state.get("pages",0) + int(not warning)
                            state["count"] = state.get("count",0) + count
                            if warning:
                                state["message"] = (state.get("message","")+" "+warning).strip()
        with self.lock:
            if job["cancelled"]:
                return
            job["remaining"] = pool.remaining()
            if job["remaining"]:
                self.pools[key] = (pool,ranker,verifier,seen,deep)
                job["next_page"] = True
            else:
                pool.db.close()

    def run_draft(self, key, sources, _terms, workspace, name, beats, duration, indexed_only):
        job = self.jobs[key]
        pools = [[] for _ in beats]
        rankers = [Ranker(self.model(), visual, "") for _, visual in beats]
        seen = set()

        def score(reel, windows, vectors):
            for pool, ranker in zip(pools, rankers):
                pool.append(ranker.rank(reel, windows, vectors))

        with self.lock:
            job["beats"] = [label for label, _ in beats]
            job["stage"] = "Matching scenes against indexed footage"
        for clip, windows, vectors in self.index.collection(sources):
            seen.add(clip["id"])
            score(clip, windows, vectors)
            with self.lock:
                job["indexed"] += 1
                job["shots"] += clip["shot_count"]

        if not indexed_only:
            shortlist = [[] for _ in beats]
            with self.lock:
                job["stage"] = "Looking for more footage across archives"
            with ThreadPoolExecutor(max_workers=5) as discovery:
                tasks = {}
                for number, (label, _) in enumerate(beats):
                    anchors = catalog_queries(label, "")[:3]
                    if anchors:
                        for source in sources:
                            task = discovery.submit(SEARCH[source], anchors, 6, 1)
                            tasks[task] = (number, source, anchors)
                for task in as_completed(tasks):
                    number, source, anchors = tasks[task]
                    try:
                        reels, warning = task.result()
                        reels.sort(key=lambda clip: discovery_priority(clip, anchors))
                        shortlist[number].extend((discovery_priority(clip, anchors), clip)
                                                 for clip in reels[:2] if clip["id"] not in seen)
                        with self.lock:
                            prior = job["sources"][source]
                            job["sources"][source] = dict(state="done", count=prior.get("count", 0) + len(reels), message=warning)
                    except Exception as error:
                        with self.lock:
                            job["sources"][source] = dict(state="error", message=str(error))
            selected = {}
            for group in shortlist:
                group.sort(key=lambda pair: pair[0])
                added = 0
                for _, clip in group:
                    if clip["id"] in selected:
                        continue
                    selected[clip["id"]] = clip
                    added += 1
                    if added >= 3:
                        break
            with self.lock:
                job["candidates"] = len(selected)
                job["stage"] = "Indexing footage for the draft"

            def scan(clip):
                def progress(seconds, clip_duration):
                    with self.lock:
                        job["reels"][clip["id"]] = dict(title=clip["title"], seconds=seconds, duration=clip_duration)
                try:
                    return self.obtain(clip, progress)
                except Exception as error:
                    with self.lock:
                        job["issues"].append(f"{clip['title']}: {error}")
                    return None
                finally:
                    with self.lock:
                        job["processed"] += 1
                        job["reels"].pop(clip["id"], None)

            with ThreadPoolExecutor(max_workers=3) as video:
                for task in as_completed([video.submit(scan, clip) for clip in selected.values()]):
                    if reel := task.result():
                        score(*reel)
                        with self.lock:
                            job["shots"] += reel[0]["shot_count"]

        timeline, missing = assemble(pools, beats, duration)
        with self.lock:
            job["missing"] = missing
            job["draft_seconds"] = round(sum(end - start for _, start, end, _ in timeline), 2)
            job["draft_clips"] = len(timeline)
        if timeline:
            project = workspace.create_draft(name or beats[0][0][:75], timeline)
            with self.lock:
                job["project"] = project
        self.finish(key, "Rough cut ready" if timeline else "No matching footage found")

    def run_import(self, key, sources, _terms, links, mode):
        job = self.jobs[key]
        clips, advance = [], {}
        if mode == "links":
            for link in links:
                try:
                    reels = resolve_record(link)
                    if not reels:
                        raise ValueError("No publicly accessible video was found.")
                    clips.extend(reels)
                except (OSError, ValueError) as error:
                    with self.lock:
                        job["issues"].append(f"{link}: {error}")
        elif mode == "previous":
            previous = self.index.previous_reels(sources)
            for source in sources:
                reels = [clip for clip in previous if clip["source"] == source][:self.PAGE_SIZE]
                clips.extend(reels)
                with self.lock:
                    job["sources"][source] = dict(state="done", count=len(reels))
        else:
            with ThreadPoolExecutor(max_workers=3) as discovery:
                pages = {discovery.submit(browse, source, self.index.page(source), self.PAGE_SIZE): source
                         for source in sources}
                for future in as_completed(pages):
                    source = pages[future]
                    try:
                        reels, warning, has_rows = future.result()
                        clips.extend(reels)
                        if has_rows:
                            advance[source] = self.index.page(source) + 1
                        with self.lock:
                            job["sources"][source] = dict(state="done", count=len(reels), message=warning)
                    except (OSError, ValueError, TypeError, KeyError) as error:
                        with self.lock:
                            job["sources"][source] = dict(state="error", message=str(error))
        clips = list({clip["id"]: clip for clip in clips}.values())
        with self.lock:
            job["candidates"] = len(clips)
            job["stage"] = "Indexing reels from start to finish"
        if clips:
            with ThreadPoolExecutor(max_workers=2) as video:
                for result in video.map(lambda clip: self.analyze(key, clip), clips):
                    pass
        else:
            with self.lock:
                job["issues"].append("There were no accessible reels in this batch.")
        for source, page in advance.items():
            self.index.set_page(source, page)
        self.finish(key, "Indexing complete")

    def finish(self, key, stage):
        with self.lock:
            if not self.jobs[key]["cancelled"]:
                self.jobs[key].update(state="done", stage=stage)

    @staticmethod
    def evaluate(ranker, verifier, clip, windows, vectors):
        if verifier and (vectors @ ranker.embeddings[:2].mean(0)).max() < .098:
            return None
        row = ranker.rank(clip, windows, vectors)
        return verifier.search(clip, windows, vectors, row) if verifier else row

    def analyze(self, key, clip, ranker=None, verifier=None):
        identity = clip["id"]
        job = self.jobs[key]

        if job["cancelled"]:
            return

        def progress(seconds, duration):
            with self.lock:
                if job["cancelled"]:
                    return
                job["reels"][identity] = dict(title=clip["title"], seconds=seconds, duration=duration)

        def publish(reel, windows, vectors):
            match = ranker.rank(reel, windows, vectors)
            with self.lock:
                if not job["cancelled"]:
                    job["results"][identity] = {**match,"discovered":True}

        try:
            reel, windows, vectors = self.obtain(clip, progress, publish if ranker and not verifier else None, lambda: job["cancelled"])
            match = self.evaluate(ranker, verifier, reel, windows, vectors) if ranker else None
            with self.lock:
                if job["cancelled"]:
                    return
                job["shots"] += reel["shot_count"]
                job["checked"] = job.get("checked",0) + 1
                if match:
                    job["results"][reel["id"]] = {**match,"discovered":True}
                elif job["kind"] == "import":
                    job["completed"].append(dict(title=reel["title"], shots=reel["shot_count"]))
        except Exception as error:
            with self.lock:
                if not job["cancelled"]:
                    job["results"].pop(identity, None)
                    job["issues"].append(f"{clip['title']}: {error}")
        finally:
            with self.lock:
                job["processed"] += 1
                job["reels"].pop(identity, None)

    def obtain(self, clip, progress=lambda seconds, duration: None, on_partial=None, cancelled=lambda: False):
        progress(0, clip["duration"])
        reel_lock = self.reel_locks[hash(clip["id"]) % len(self.reel_locks)]
        with reel_lock, self.decode_slots:
            if cancelled():
                raise InterruptedError("Scan stopped")
            return index_reel(clip, self.model(), self.index, progress, on_partial, cancelled)

    def result(self, key, clip_id):
        with self.lock:
            job = self.jobs.get(key)
            return job["results"].get(clip_id) if job else None

    def resolution(self, key, clip_id, version):
        with self.lock:
            job = self.jobs.get(key)
            clip = job and job["results"].get(clip_id)
            if clip is None or not 0 <= version < len(clip["files"]):
                raise ValueError("That file is not in this search.")
            file = clip["files"][version]
        if not file["width"] or not file["height"]:
            _, (width, height) = probe(file["url"])
            if not width or not height:
                raise ValueError("The archive file did not report a resolution.")
            with self.lock:
                file.update(width=width, height=height)
        return {"width": file["width"], "height": file["height"]}


class Handler(BaseHTTPRequestHandler):
    server_version = "Afterimage"
    protocol_version = "HTTP/1.1"

    def json(self, payload, status=200):
        self.respond(json.dumps(payload).encode(), "application/json", status)

    def respond(self, data, content_type, status=200, cache="no-store", attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        if attachment:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{attachment}")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/search":
            params = parse_qs(parsed.query)
            try:
                return self.semantic_search(params.get("query", [""])[0], int(params.get("limit", ["20"])[0]))
            except ValueError as error:
                return self.json({"error": str(error)}, 400)
        if path == "/api/semantic":
            return self.json(self.server.semantic_worker.status())
        if match := re.fullmatch(r"/api/clip/([a-f0-9]{32})", path):
            export = self.server.workspace.clip_export(match[1])
            return self.json(export if export else {"error": "Clip download not found."}, 200 if export else 404)
        if path == "/api/workspace":
            return self.json(self.server.workspace.snapshot())
        if match := re.fullmatch(r"/api/project/([a-f0-9]{32})/file", path):
            try:
                project = self.server.workspace.manifest(match[1])
            except ValueError as error:
                return self.json({"error": str(error)}, 404)
            name = quote(project["name"], safe="")
            return self.respond(json.dumps(project, indent=2).encode(), "application/json",
                                attachment=f"Afterimage-{name}.json")
        if match := re.fullmatch(r"/renders/([a-f0-9]{32})\.mp4", path):
            return self.serve_render(match[1], parsed.query)
        if path == "/api/crawl":
            return self.json(self.server.crawler.status())
        if path == "/api/index":
            return self.json(self.server.search.index.summary())
        if path.startswith("/api/search/"):
            state = self.server.search.status(path.rsplit("/", 1)[-1])
            return self.json(state if state else {"error": "Search expired."}, 200 if state else 404)
        public = {"/": "index.html", "/style.css": "style.css", "/app.js": "app.js", "/workspace.js": "workspace.js"}
        if path in public:
            file = ROOT / "public" / public[path]
        elif re.fullmatch(r"/frames/[a-f0-9]{32}-\d{1,8}\.jpg", path):
            file = self.server.search.index.frames / path.rsplit("/", 1)[-1]
        else:
            return self.json({"error": "Page not found."}, 404)
        if not file.is_file():
            return self.json({"error": "File not found."}, 404)
        cache = "private, max-age=3600" if file.suffix == ".jpg" else "no-cache"
        self.respond(file.read_bytes(), MIME[file.suffix[1:]], cache=cache)

    def serve_render(self, key, download):
        file = self.server.workspace.renders / f"{key}.mp4"
        if not file.is_file():
            return self.json({"error": "Project video not found."}, 404)
        size = file.stat().st_size
        start, end = 0, size - 1
        requested = self.headers.get("Range")
        if requested:
            match = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", requested.strip())
            if match and match[1]:
                start = int(match[1])
                end = min(end, int(match[2])) if match[2] else end
            elif match and match[2]:
                start = max(0, size - int(match[2]))
            else:
                end = -1
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        self.send_response(206 if requested else 200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if requested:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download in {"download=1", "download=clip"}:
            name = "project" if download == "download=1" else f"clip-{key[:8]}"
            self.send_header("Content-Disposition", f'attachment; filename="afterimage-{name}.mp4"')
        self.end_headers()
        try:
            with file.open("rb") as stream:
                stream.seek(start)
                remaining = end - start + 1
                while remaining and (chunk := stream.read(min(remaining, 1024 * 1024))):
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def semantic_search(self, query, limit):
        try:
            return self.json({"results": self.server.semantic.search(string(query, 500), limit)})
        except ValueError as error:
            return self.json({"error": str(error)}, 400)
        except (OSError, RuntimeError) as error:
            return self.json({"error": str(error)}, 503)

    def do_POST(self):
        path = urlparse(self.path).path
        if self.headers.get_content_type() != "application/json":
            return self.json({"error": "Expected a JSON request."}, 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16384:
                return self.json({"error": "Invalid request size."}, 400)
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object.")
            if path == "/search":
                return self.semantic_search(body.get("query"), body.get("limit", 20))
            if path == "/api/semantic":
                enabled = body.get("enabled")
                if type(enabled) is not bool:
                    raise ValueError("Set enabled to true or false.")
                self.server.semantic_worker.configure(enabled, body.get("retry") is True)
                return self.json(self.server.semantic_worker.status())
            if path == "/api/search":
                query = string(body.get("query"), 500)
                avoid = string(body.get("avoid"), 250)
                terms = string(body.get("terms"), 180)
                selected = body.get("sources")
                if not query or not isinstance(selected, list):
                    raise ValueError("Enter a prompt and select at least one archive.")
                sources = [source for source in SOURCES if source in selected]
                if not sources:
                    raise ValueError("Select at least one archive.")
                page = body.get("page", 1)
                if type(page) is not int or page < 1:
                    raise ValueError("Invalid result page.")
                key = self.server.search.start(query, avoid, terms, sources, body.get("deep") is True,
                                               body.get("indexed_only") is True, page, sequence=body.get("sequence") is True)
                return self.json({"id": key}, 202)
            if path == "/api/search/more":
                key = string(body.get("job"), 32)
                self.server.search.more(key)
                return self.json({"id": key}, 202)
            if path == "/api/search/stop":
                self.server.search.stop_search(string(body.get("job"), 32))
                return self.json({"ok": True})
            if path == "/api/crawl":
                selected = body.get("sources")
                if not isinstance(selected, list) or any(source not in SOURCES for source in selected):
                    raise ValueError("Choose valid archives.")
                self.server.crawler.configure(selected)
                return self.json(self.server.crawler.status())
            if path == "/api/index":
                mode = body.get("mode")
                selected = body.get("sources")
                links = string(body.get("links"), 3000).splitlines()
                if mode not in {"catalog", "previous", "links"}:
                    raise ValueError("Select an indexing mode.")
                sources = [source for source in SOURCES if isinstance(selected, list) and source in selected]
                if mode == "links":
                    links = [link.strip() for link in links if link.strip()]
                    if not 1 <= len(links) <= 5:
                        raise ValueError("Paste one to five archive item links, one per line.")
                    sources = []
                elif not sources:
                    raise ValueError("Select at least one collection.")
                key = self.server.search.start_import(sources, links, mode)
                return self.json({"id": key}, 202)
            if path == "/api/draft":
                brief = string(body.get("brief"), 2700)
                name = string(body.get("name"), 100)
                duration = body.get("duration")
                selected = body.get("sources")
                sources = [source for source in SOURCES if isinstance(selected, list) and source in selected]
                if not brief or not sources or type(duration) is not int or not 10 <= duration <= 900:
                    raise ValueError("Enter a brief, select sources, and choose a length between 10 and 900 seconds.")
                key = self.server.search.start_draft(self.server.workspace, name, brief, duration, sources,
                                                     body.get("indexed_only") is True)
                return self.json({"id": key}, 202)
            if path == "/api/filmstrip":
                result = self.server.search.result(string(body.get("job"), 32), string(body.get("clip"), 260))
                if not result:
                    raise ValueError("Run the search again to load this timeline.")
                frames = self.server.search.index.filmstrip(result)
                if not frames:
                    frames = sorted({frame["time"]: frame for moment in result["moments"]
                                     for frame in moment["frames"]}.values(), key=lambda frame: frame["time"])
                return self.json({"frames": frames})
            if path == "/api/clip":
                result = self.server.search.result(string(body.get("job"), 32), string(body.get("clip"), 260))
                if not result:
                    raise ValueError("Run the search again to download this clip.")
                key = self.server.workspace.quick_export(result, body.get("start"), body.get("end"))
                return self.json({"id": key}, 202)
            if path == "/api/library":
                result = self.server.search.result(string(body.get("job"), 32), string(body.get("clip"), 260))
                if not result:
                    raise ValueError("Run the search again to save this footage.")
                key = self.server.workspace.save(result, body.get("start"), body.get("end"),
                                                 body.get("full") is True, string(body.get("project"), 32))
                return self.json({"id": key}, 201)
            if path == "/api/project":
                key = self.server.workspace.create(string(body.get("name"), 100))
                return self.json({"id": key}, 201)
            if path == "/api/project/item":
                action = body.get("action")
                if action not in {"add", "up", "down", "remove"}:
                    raise ValueError("Choose a valid project action.")
                self.server.workspace.update_item(string(body.get("project"), 32), string(body.get("saved"), 32), action)
                return self.json({"ok": True})
            if path == "/api/project/trim":
                self.server.workspace.retime(string(body.get("project"), 32), string(body.get("saved"), 32),
                                             body.get("start"), body.get("end"))
                return self.json({"ok": True})
            if path == "/api/project/export":
                order = body.get("order", "project")
                if order not in {"project", "vibe"}:
                    raise ValueError("Choose a valid assembly order.")
                key = self.server.workspace.start_export(string(body.get("project"), 32), order)
                return self.json({"id": key}, 202)
            if path == "/api/resolution":
                index = body.get("index")
                if type(index) is not int:
                    raise ValueError("Select a file first.")
                return self.json(self.server.search.resolution(string(body.get("job"), 32),
                                 string(body.get("clip"), 260), index))
            self.json({"error": "Page not found."}, 404)
        except (ValueError, TypeError) as error:
            self.json({"error": str(error)}, 400)
        except RuntimeError as error:
            self.json({"error": str(error)}, 409)
        except Exception as error:
            self.json({"error": str(error)}, 502)


def string(value, length):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > length:
        raise ValueError(f"Text field exceeds {length} characters or is not a string.")
    return value.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--cache", type=Path, default=ROOT / ".afterimage")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(args.cache.resolve() / "models"))
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "90")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.search = Search(args.cache)
        server.semantic = SemanticIndex(args.cache / "semantic")
        server.semantic_worker = SemanticWorker(server.search, server.semantic)
        server.crawler = Crawler(server.search)
        server.workspace = Workspace(args.cache / "workspace")
        print(f"Afterimage is ready at http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
