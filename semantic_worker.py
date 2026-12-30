"""Incrementally build the separate SigLIP index from committed archive reels."""
import json
import sqlite3
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from semantic import INGEST_VERSION
from vision import ffmpeg, input_args


class SemanticWorker:
    def __init__(self, search, index):
        self.search, self.index = search, index
        self.enabled = (index.root / "archive-indexing").is_file()
        self.wake = threading.Event()
        self.current = ""
        with sqlite3.connect(index.db) as db:
            db.execute("CREATE TABLE IF NOT EXISTS archive_errors (id TEXT PRIMARY KEY, error TEXT NOT NULL)")
        self.thread = threading.Thread(target=self.run, daemon=True, name="siglip-archive-index")
        self.thread.start()

    def configure(self, enabled, retry=False):
        marker = self.index.root / "archive-indexing"
        if enabled:
            marker.touch(exist_ok=True)
        else:
            marker.unlink(missing_ok=True)
        if retry:
            with sqlite3.connect(self.index.db) as db:
                db.execute("DELETE FROM archive_errors")
        self.enabled = enabled
        self.wake.set()

    def status(self):
        with self.index.lock, sqlite3.connect(self.index.db) as db:
            media, shots = db.execute("SELECT COUNT(*),COALESCE(SUM(shots),0) FROM media").fetchone()
            failed = db.execute("SELECT COUNT(*) FROM archive_errors").fetchone()[0]
        counts = self.search.index.summary()
        return dict(enabled=self.enabled, current=self.current, media=media, shots=shots, failed=failed,
                    archive_reels=sum(row["reels"] for row in counts.values()))

    def next_reel(self):
        with self.index.lock, sqlite3.connect(self.index.db) as db:
            indexed = dict(db.execute("SELECT id,signature FROM media"))
            failed = {row[0] for row in db.execute("SELECT id FROM archive_errors")}
        with self.search.index.connect() as db:
            rows = db.execute("SELECT id,key,clip FROM shot_reels")
            for identity, key, raw in rows:
                signature = f"{INGEST_VERSION}:{key}"
                if identity not in failed and indexed.get(identity) != signature:
                    return json.loads(raw), signature

    def run(self):
        while True:
            try:
                with self.search.lock:
                    busy = any(job["state"] == "running" for job in self.search.jobs.values())
                if self.enabled and not busy and (entry := self.next_reel()):
                    self.process(*entry)
            except Exception as error:
                self.current = str(error)[:300]
            self.wake.wait(8)
            self.wake.clear()

    def process(self, clip, signature):
        self.current = clip["title"]
        try:
            with TemporaryDirectory(prefix="archive-", dir=self.index.root) as directory:
                file = Path(directory) / "video.mkv"
                result = subprocess.run(
                    [ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error", "-discard:a", "all",
                     *input_args(clip["preview"]), "-map", "0:v:0", "-an", "-sn", "-dn",
                     "-c:v", "copy", str(file)],
                    capture_output=True, timeout=1800, check=False,
                )
                if result.returncode:
                    raise ValueError(result.stderr.decode(errors="replace")[-400:] or "Could not stage the archive reel.")
                if self.enabled:
                    self.index.ingest(file, clip["id"], clip["preview"], signature,
                                      title=clip["title"], source_page=clip["page"])
        except Exception as error:
            with sqlite3.connect(self.index.db) as db:
                db.execute("INSERT OR REPLACE INTO archive_errors VALUES (?,?)", (clip["id"], str(error)[:500]))
        finally:
            self.current = ""
