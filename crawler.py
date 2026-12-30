"""Persistent, prompt-independent indexing of public archive catalogs."""
import json
import threading

from sources import SOURCES, crawl_page
from shots import key_for


class Crawler:
    def __init__(self, search):
        self.search = search
        self.index = search.index
        self.wake = threading.Event()
        with self.index.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS crawl_sources (
                    source TEXT PRIMARY KEY, enabled INTEGER DEFAULT 0,
                    cursor TEXT DEFAULT '{}', batch TEXT, exhausted INTEGER DEFAULT 0,
                    checked INTEGER DEFAULT 0, deferred INTEGER DEFAULT 0,
                    message TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS crawl_failures (
                    source TEXT, id TEXT, title TEXT, message TEXT, PRIMARY KEY(source,id)
                );
            """)
            db.executemany("INSERT OR IGNORE INTO crawl_sources(source) VALUES (?)", [(s,) for s in SOURCES])
        self.enabled = {source for source, row in self.status().items() if row["enabled"]}
        threading.Thread(target=self.run, daemon=True, name="archive-crawler").start()

    def status(self):
        with self.index.connect() as db:
            rows = db.execute("SELECT source,enabled,exhausted,checked,deferred,message FROM crawl_sources")
            return {s: dict(enabled=bool(on), exhausted=bool(done), checked=checked,
                            deferred=bad, message=msg) for s, on, done, checked, bad, msg in rows}

    def configure(self, sources):
        with self.index.connect() as db:
            db.execute("UPDATE crawl_sources SET enabled=0")
            db.executemany("UPDATE crawl_sources SET enabled=1 WHERE source=?", [(s,) for s in sources])
        self.enabled = set(sources)
        self.wake.set()

    def update(self, sql, values):
        with self.index.connect() as db:
            db.execute(sql, values)

    def run(self):
        while True:
            with self.index.connect() as db:
                rows = db.execute("SELECT source,cursor,batch FROM crawl_sources WHERE enabled=1 AND exhausted=0").fetchall()
            if not rows:
                self.wake.wait(10)
                self.wake.clear()
                continue
            for source, cursor, batch in rows:
                with self.search.lock:
                    interactive = any(job["state"] == "running" for job in self.search.jobs.values())
                if interactive:
                    break
                if source not in self.enabled:
                    continue
                try:
                    self.step(source, json.loads(cursor), json.loads(batch) if batch else None)
                except Exception as error:
                    self.update("UPDATE crawl_sources SET message=? WHERE source=?", (str(error)[:350], source))
            self.wake.wait(5)
            self.wake.clear()

    def step(self, source, cursor, batch):
        if batch is None:
            clips, following, warning = crawl_page(source, cursor)
            if warning:
                # Keep the cursor on a page when a record lookup fails.
                raise ValueError(warning)
            batch = {"clips": clips, "next": following}
            self.update("UPDATE crawl_sources SET batch=?, message=? WHERE source=?",
                        (json.dumps(batch), "Catalog page loaded", source))
        clips = batch["clips"]
        if not clips:
            following = batch["next"]
            self.update("UPDATE crawl_sources SET cursor=?, batch=NULL, exhausted=?, message=? WHERE source=?",
                        (json.dumps(following or cursor), following is None,
                         "Catalog traversal finished" if following is None else "", source))
            return
        clip = clips[0]
        self.update("UPDATE crawl_sources SET message=? WHERE source=?", (clip["title"], source))
        try:
            with self.index.connect() as db:
                exists = db.execute("SELECT 1 FROM shot_reels WHERE key=?", (key_for(clip),)).fetchone()
            if not exists:
                self.search.obtain(clip, cancelled=lambda: source not in self.enabled)
        except InterruptedError:
            return
        except Exception as error:
            with self.index.connect() as db:
                db.execute("INSERT OR REPLACE INTO crawl_failures VALUES (?,?,?,?)",
                           (source, clip["id"], clip["title"], str(error)[:500]))
                db.execute("UPDATE crawl_sources SET deferred=deferred+1 WHERE source=?", (source,))
        batch["clips"] = clips[1:]
        self.update("UPDATE crawl_sources SET batch=?, checked=checked+1 WHERE source=?", (json.dumps(batch), source))
