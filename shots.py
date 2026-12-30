"""Decode reels continuously and store searchable frame embeddings with source timestamps."""
import hashlib
import io
import json
import re
import sqlite3
import subprocess
import threading
from pathlib import Path
from queue import Empty, Queue

import numpy as np
from PIL import Image, ImageOps

from vision import HEIGHT, WIDTH, features, ffmpeg, input_args

INTERVAL = .99
CUT_SCORE = .22
VERSION = "siglip2-p16-shots-1"
STAMP = re.compile(r"frame:\s*(\d+).*?pts_time:\s*(-?[\d.eE+\-]+)")
SCENE = re.compile(r"lavfi.scene_score=([\d.]+)")
DURATION = re.compile(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)")


def key_for(clip):
    return hashlib.sha256((VERSION + "\n" + clip["preview"]).encode()).hexdigest()[:32]


class ReelReader:
    def __init__(self, address):
        self.address = address
        self.duration = 0
        self.stamps = Queue()
        self.errors = []

    def timestamps(self, pipe):
        stamp = None
        try:
            for raw in pipe:
                line = raw.decode(errors="replace")
                if match := DURATION.search(line):
                    self.duration = sum(float(value) * unit for value, unit in zip(match.groups(), (3600, 60, 1)))
                if match := STAMP.search(line):
                    stamp = (int(match[1]), float(match[2]))
                if (match := SCENE.search(line)) and stamp:
                    self.stamps.put((*stamp, float(match[1])))
                    stamp = None
                if any(word in line.lower() for word in ("error", "timed out", "invalid data", "forbidden")):
                    self.errors = [*self.errors[-2:], line.strip()]
        finally:
            self.stamps.put(None)

    def __iter__(self):
        # FFmpeg examines every decoded frame for cuts. Periodic frames cover changes within a shot.
        filters = (f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,setsar=1,"
                   f"select='isnan(prev_selected_t)+gt(scene,{CUT_SCORE})+gte(t-prev_selected_t,{INTERVAL})',"
                   "metadata=mode=print:key=lavfi.scene_score")
        args = [ffmpeg(), "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info", "-xerror",
                *input_args(self.address), "-map", "0:v:0", "-an", "-sn", "-dn", "-threads", "1",
                "-vf", filters, "-fps_mode", "passthrough", "-c:v", "mjpeg", "-q:v", "4",
                "-f", "image2pipe", "pipe:1"]
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            reader = threading.Thread(target=self.timestamps, args=(process.stderr,), daemon=True)
            reader.start()
            pending = bytearray()
            position = 0
            try:
                while chunk := process.stdout.read1(32768):
                    pending.extend(chunk)
                    while (first := pending.find(b"\xff\xd8")) >= 0:
                        end = pending.find(b"\xff\xd9", first + 2)
                        if end < 0:
                            break
                        data = bytes(pending[first:end + 2])
                        del pending[:end + 2]
                        try:
                            stamp = self.stamps.get(timeout=10)
                        except Empty as error:
                            raise ValueError("The video decoder stopped reporting frame timestamps.") from error
                        if stamp is None or stamp[0] != position:
                            raise ValueError("The video decoder could not align frames with their timestamps.")
                        position += 1
                        yield max(0, stamp[1]), stamp[2] > CUT_SCORE, data
                if process.wait(timeout=15) != 0:
                    message = self.errors[-1] if self.errors else "The archive video could not be decoded to the end."
                    raise ValueError(message)
                reader.join(timeout=3)
                if self.stamps.get(timeout=3) is not None:
                    raise ValueError("The reel ended with missing video frames.")
            finally:
                if process.poll() is None:
                    process.kill()
                reader.join(timeout=3)


class ShotIndex:
    def __init__(self, path):
        self.path = Path(path)
        self.frames = self.path / "frames"
        self.frames.mkdir(parents=True, exist_ok=True)
        self.db = self.path / "index.sqlite"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS shot_reels (
                key TEXT PRIMARY KEY, id TEXT UNIQUE NOT NULL, source TEXT NOT NULL, version TEXT NOT NULL,
                clip TEXT NOT NULL, windows TEXT NOT NULL, vectors BLOB NOT NULL,
                shot_count INTEGER NOT NULL, frame_count INTEGER NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS shot_source ON shot_reels (version, source)")
            db.execute("""CREATE TABLE IF NOT EXISTS collection_progress (
                source TEXT PRIMARY KEY, page INTEGER NOT NULL)""")

    def connect(self):
        return sqlite3.connect(self.db, timeout=20)

    @staticmethod
    def unpack(row):
        clip, windows, vectors, frame_count = row
        return json.loads(clip), json.loads(windows), np.frombuffer(vectors, dtype=np.float16).reshape(frame_count, -1).astype(np.float32)

    def read(self, clip):
        with self.connect() as db:
            row = db.execute("""SELECT clip, windows, vectors, frame_count FROM shot_reels
                                WHERE key=? AND version=?""", (key_for(clip), VERSION)).fetchone()
        if row:
            return self.unpack(row)

    def collection(self, sources):
        with self.connect() as db:
            placeholders = ",".join("?" for _ in sources)
            rows = db.execute(f"""SELECT clip, windows, vectors, frame_count FROM shot_reels
                                  WHERE version=? AND source IN ({placeholders})""", (VERSION, *sources))
            for row in rows:
                yield self.unpack(row)

    def filmstrip(self, clip):
        with self.connect() as db:
            row = db.execute("SELECT windows FROM shot_reels WHERE key=? AND version=?",
                             (key_for(clip), VERSION)).fetchone()
        if not row:
            return []
        return [frame for window in json.loads(row[0]) for frame in window["frames"]]

    def summary(self):
        with self.connect() as db:
            rows = db.execute("""SELECT source, COUNT(*), SUM(shot_count), SUM(frame_count)
                                 FROM shot_reels WHERE version=? GROUP BY source""", (VERSION,))
            return {source: dict(reels=reels, shots=shots, frames=frames)
                    for source, reels, shots, frames in rows}

    def write(self, key, clip, windows, vectors, shots):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO shot_reels VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (key, clip["id"], clip["source"], VERSION, json.dumps(clip), json.dumps(windows),
                        vectors.astype(np.float16).tobytes(), shots, len(vectors)))
        # Keep stills from the previous version available to searches already open in the browser.

    def page(self, source):
        with self.connect() as db:
            result = db.execute("SELECT page FROM collection_progress WHERE source=?", (source,)).fetchone()
            return result[0] if result else 1

    def set_page(self, source, page):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO collection_progress VALUES (?, ?)", (source, page))

    def previous_reels(self, sources):
        with self.connect() as db:
            if not db.execute("SELECT name FROM sqlite_master WHERE name='footage'").fetchone():
                return []
            placeholders = ",".join("?" for _ in sources)
            rows = db.execute(f"""SELECT clip FROM footage WHERE source IN ({placeholders})
                AND json_extract(clip, '$.id') NOT IN (SELECT id FROM shot_reels WHERE version=?)
                ORDER BY touched DESC""", (*sources, VERSION))
            return [json.loads(clip) for (clip,) in rows]


def model_image(image):
    if image.width > image.height * 2.4:
        return ImageOps.fit(image, (224, 224))
    return ImageOps.pad(image, (224, 224), color=(124, 116, 104))


def index_reel(clip, encoder, index, progress=lambda seconds, duration: None, on_partial=None, cancelled=lambda: False):
    key = key_for(clip)
    if cached := index.read(clip):
        return cached
    reader = ReelReader(clip["preview"])
    windows, images, vectors, files = [], [], [], []
    current = []
    shot_first = 0
    shot_start = 0
    shot = 0

    def flush_window():
        if not current:
            return
        frames, stills = zip(*current)
        windows.append(dict(start=frames[0]["time"], end=frames[-1]["time"], frames=frames,
                            shot=shot, shot_start=shot_start, signal=features(stills)))
        current.clear()

    def finish_shot(end):
        flush_window()
        for window in windows[shot_first:]:
            window["shot_end"] = end
            window["end"] = min(end, window["end"] + INTERVAL)

    try:
        last = 0
        for stamp, cut, data in reader:
            if cancelled():
                raise InterruptedError("Scan stopped")
            stamp = round(stamp, 3)
            if cut and files:
                finish_shot(stamp)
                shot += 1
                shot_first = len(windows)
                shot_start = stamp
            elif not files:
                shot_start = stamp
            last = stamp
            name = f"{key}-{len(files)}.jpg"
            target = index.frames / name
            target.write_bytes(data)
            files.append(target)
            with Image.open(io.BytesIO(data)) as decoded:
                image = decoded.convert("RGB")
            current.append((dict(url=f"/frames/{name}", time=stamp), image))
            images.append(model_image(image))
            if len(current) == 3:
                flush_window()
            if len(images) == 16:
                vectors.append(encoder.images(images))
                images.clear()
                expected = reader.duration or clip["duration"]
                progress(last, expected)
                if on_partial and expected and (len(files) == 16 or len(files) % 64 == 0):
                    complete_windows = [{**window, "shot_end": window.get("shot_end", last)} for window in windows]
                    frame_count = sum(len(window["frames"]) for window in complete_windows)
                    if frame_count:
                        partial = {**clip, "duration": expected, "shot_count": shot + 1, "indexing": True}
                        on_partial(partial, complete_windows, np.concatenate(vectors)[:frame_count])
        if not files:
            raise ValueError("The archive video did not decode any frames.")
        duration = max(last, reader.duration or clip["duration"] or last + INTERVAL)
        finish_shot(round(duration, 3))
        if images:
            vectors.append(encoder.images(images))
        vectors = np.concatenate(vectors)
        clip = {**clip, "duration": duration, "shot_count": shot + 1}
        index.write(key, clip, windows, vectors, shot + 1)
    except BaseException:
        for target in files:
            target.unlink(missing_ok=True)
        raise
    progress(duration, duration)
    return clip, windows, vectors
