"""Persistent saved footage, project bins, and optional video assembly."""
import hashlib
import json
import math
import os
import sqlite3
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from vision import ffmpeg, input_args


class Workspace:
    def __init__(self, path):
        self.path = Path(path)
        self.path.mkdir(exist_ok=True, parents=True)
        self.renders = self.path / "renders"
        self.renders.mkdir(exist_ok=True)
        self.db = self.path / "workspace.sqlite"
        self.clip_slots = threading.Semaphore(2)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS saved (
                    id TEXT PRIMARY KEY, reel TEXT NOT NULL, in_point REAL NOT NULL,
                    out_point REAL, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS project_items (
                    project TEXT NOT NULL REFERENCES projects(id), saved TEXT NOT NULL REFERENCES saved(id),
                    position INTEGER NOT NULL, label TEXT NOT NULL DEFAULT '', PRIMARY KEY (project, saved)
                );
                CREATE TABLE IF NOT EXISTS clip_exports (
                    id TEXT PRIMARY KEY, state TEXT NOT NULL, message TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS exports (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
                    state TEXT NOT NULL, processed INTEGER NOT NULL, total INTEGER NOT NULL,
                    message TEXT NOT NULL, created REAL NOT NULL
                );
            """)
            if not any(column[1] == "label" for column in db.execute("PRAGMA table_info(project_items)")):
                db.execute("ALTER TABLE project_items ADD COLUMN label TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE clip_exports SET state='error', message='Rendering was interrupted.' WHERE state='running'")
            db.execute("UPDATE exports SET state='error', message='Assembly was interrupted. Export again to retry.' WHERE state='running'")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def slot(row):
        return dict(id=row["id"], reel=json.loads(row["reel"]), start=row["in_point"],
                    end=row["out_point"], created=row["created"])

    def snapshot(self):
        with self.connect() as db:
            saved = [self.slot(row) for row in db.execute("SELECT * FROM saved ORDER BY created DESC")]
            projects = {row["id"]: {**dict(row), "items": [], "labels": {}, "exports": []}
                        for row in db.execute("SELECT * FROM projects ORDER BY updated DESC")}
            for row in db.execute("SELECT project, saved, label FROM project_items ORDER BY position"):
                projects[row["project"]]["items"].append(row["saved"])
                if row["label"]:
                    projects[row["project"]]["labels"][row["saved"]] = row["label"]
            for row in db.execute("SELECT * FROM exports ORDER BY created DESC"):
                projects[row["project"]]["exports"].append(export_record(row))
        return dict(saved=saved, projects=list(projects.values()))

    def create(self, name):
        if not name:
            raise ValueError("Enter a project name.")
        key, now = uuid.uuid4().hex, time.time()
        with self.connect() as db:
            db.execute("INSERT INTO projects VALUES (?, ?, ?, ?)", (key, name, now, now))
        return key

    @staticmethod
    def make_selection(reel, start, end, full):
        duration = reel["duration"]
        if full:
            start, end = 0, None
        else:
            if not all(type(value) in {int, float} and math.isfinite(value) for value in (start, end)):
                raise ValueError("Enter valid start and end times.")
            start, end = round(float(start), 3), round(float(end), 3)
            if start < 0 or end - start < .03999 or end > duration + .001:
                raise ValueError("Choose a range of at least 0.04 seconds within the source.")
        identity = [reel["id"], round(start * 1000), round(end * 1000) if end is not None else None]
        key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:32]
        fields = ("id", "source", "title", "page", "date", "description", "rights", "rights_url",
                  "poster", "preview", "duration", "files", "score")
        payload = {field: reel[field] for field in fields if field in reel}
        matches = [moment for moment in reel.get("moments", [])
                   if full or start <= moment["seek"] < end]
        if matches:
            best = max(matches, key=lambda moment: moment["score"])
            payload.update(poster=best["still"], score=best["score"])
        return dict(id=key, reel=payload, start=start, end=end)

    @staticmethod
    def store_selection(db, selection):
        reel, start, end = selection["reel"], selection["start"], selection["end"]
        # Earlier builds used floating-point values in the identity hash.
        for row in db.execute("SELECT id, reel FROM saved WHERE in_point=? AND out_point IS ?", (start, end)):
            if json.loads(row["reel"])["id"] == reel["id"]:
                return row["id"]
        key = selection["id"]
        db.execute("INSERT OR IGNORE INTO saved VALUES (?, ?, ?, ?, ?)",
                   (key, json.dumps(reel), start, end, time.time()))
        return key

    def save(self, reel, start, end, full, project):
        selection = self.make_selection(reel, start, end, full)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            key = self.store_selection(db, selection)
            if project:
                self.update_items(db, project, key, "add")
        return key

    def create_draft(self, name, clips):
        key, now = uuid.uuid4().hex, time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO projects VALUES (?, ?, ?, ?)", (key, name, now, now))
            seen = set()
            for position, (reel, start, end, beat) in enumerate(clips):
                saved = self.store_selection(db, self.make_selection(reel, start, end, False))
                if saved in seen:
                    continue
                seen.add(saved)
                db.execute("INSERT INTO project_items VALUES (?, ?, ?, ?)", (key, saved, position, beat))
        return key

    def retime(self, project, saved, start, end):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT saved.* FROM project_items JOIN saved ON saved.id=project_items.saved
                                WHERE project_items.project=? AND saved.id=?""", (project, saved)).fetchone()
            if not row:
                raise ValueError("That clip is not in the project.")
            selection = self.make_selection(self.slot(row)["reel"], start, end, False)
            key = self.store_selection(db, selection)
            if key != saved and db.execute("SELECT 1 FROM project_items WHERE project=? AND saved=?", (project, key)).fetchone():
                raise ValueError("That exact range is already in this project.")
            db.execute("UPDATE project_items SET saved=? WHERE project=? AND saved=?", (key, project, saved))
            db.execute("UPDATE projects SET updated=? WHERE id=?", (time.time(), project))

    def quick_export(self, reel, start, end):
        clip = self.make_selection(reel, start, end, False)
        key = clip["id"]
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT state FROM clip_exports WHERE id=?", (key,)).fetchone()
            if previous and (previous["state"] == "running" or
                             (previous["state"] == "done" and (self.renders / f"{key}.mp4").is_file())):
                return key
            db.execute("INSERT OR REPLACE INTO clip_exports VALUES (?, 'running', 'Preparing clip')", (key,))
        threading.Thread(target=self.render_clip, args=(key, clip), daemon=True).start()
        return key

    def clip_export(self, key):
        with self.connect() as db:
            row = db.execute("SELECT * FROM clip_exports WHERE id=?", (key,)).fetchone()
            return export_record(row) if row else None

    def render_clip(self, key, clip):
        try:
            with self.clip_slots, TemporaryDirectory(prefix=f".{key}-", dir=self.renders) as directory:
                file = Path(directory) / "clip.mp4"
                render_segment(clip, file, normalize=False)
                os.replace(file, self.renders / f"{key}.mp4")
            state, message = "done", "Ready to download"
        except Exception as error:
            state, message = "error", str(error)
        with self.connect() as db:
            db.execute("UPDATE clip_exports SET state=?, message=? WHERE id=?", (state, message, key))

    def update_item(self, project, saved, action):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.update_items(db, project, saved, action)

    @staticmethod
    def update_items(db, project, saved, action):
        if not db.execute("SELECT 1 FROM projects WHERE id=?", (project,)).fetchone():
            raise ValueError("That project no longer exists.")
        if not db.execute("SELECT 1 FROM saved WHERE id=?", (saved,)).fetchone():
            raise ValueError("That clip is not in the library.")
        items = [row["saved"] for row in db.execute(
            "SELECT saved FROM project_items WHERE project=? ORDER BY position", (project,))]
        labels = {row["saved"]: row["label"] for row in db.execute(
            "SELECT saved, label FROM project_items WHERE project=?", (project,))}
        if action == "add":
            if saved not in items:
                items.append(saved)
        elif saved in items:
            position = items.index(saved)
            if action == "remove":
                items.pop(position)
            else:
                toward = position + (-1 if action == "up" else 1)
                if 0 <= toward < len(items):
                    items[position], items[toward] = items[toward], items[position]
        db.execute("DELETE FROM project_items WHERE project=?", (project,))
        db.executemany("INSERT INTO project_items VALUES (?, ?, ?, ?)",
                       ((project, key, position, labels.get(key, "")) for position, key in enumerate(items)))
        db.execute("UPDATE projects SET updated=? WHERE id=?", (time.time(), project))

    def project(self, key, db):
        row = db.execute("SELECT * FROM projects WHERE id=?", (key,)).fetchone()
        if not row:
            raise ValueError("Project not found.")
        rows = db.execute("""SELECT saved.*, project_items.label FROM project_items
                          JOIN saved ON saved.id=project_items.saved
                          WHERE project_items.project=? ORDER BY project_items.position""", (key,))
        return {**dict(row), "items": [{**self.slot(item), "beat": item["label"]} for item in rows]}

    def manifest(self, key):
        with self.connect() as db:
            return {"format": "Afterimage project", "version": 1, **self.project(key, db)}

    def start_export(self, project, order):
        key = uuid.uuid4().hex
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM exports WHERE state='running'").fetchone():
                raise RuntimeError("A project video is already being assembled.")
            snapshot = self.project(project, db)
            clips = snapshot["items"]
            if not clips:
                raise ValueError("Add a source or selection to this project first.")
            if order == "vibe":
                clips = sorted(clips, key=lambda clip: -clip["reel"].get("score", 0))
            db.execute("INSERT INTO exports VALUES (?, ?, 'running', 0, ?, ?, ?)",
                       (key, project, len(clips), "Preparing clips", time.time()))
        threading.Thread(target=self.render, args=(key, clips), daemon=True).start()
        return key

    def export(self, key):
        with self.connect() as db:
            row = db.execute("SELECT * FROM exports WHERE id=?", (key,)).fetchone()
        return export_record(row) if row else None

    def update_export(self, key, state, message, processed=None):
        with self.connect() as db:
            if processed is None:
                db.execute("UPDATE exports SET state=?, message=? WHERE id=?", (state, message, key))
            else:
                db.execute("UPDATE exports SET state=?, message=?, processed=? WHERE id=?",
                           (state, message, processed, key))

    def render(self, key, clips):
        try:
            with TemporaryDirectory(prefix=f".{key}-", dir=self.renders) as directory:
                folder = Path(directory)
                listing = []
                for position, clip in enumerate(clips):
                    self.update_export(key, "running", f"Preparing {clip['reel']['title']}", position)
                    target = folder / f"part-{position}.mp4"
                    render_segment(clip, target)
                    listing.append(f"file '{target.name}'")
                self.update_export(key, "running", "Joining clips", len(clips))
                manifest = folder / "parts.txt"
                manifest.write_text("\n".join(listing) + "\n")
                film = folder / "assembled.mp4"
                execute(["-f", "concat", "-safe", "1", "-i", str(manifest), "-map", "0:v:0",
                         "-c", "copy", "-an", "-movflags", "+faststart", str(film)])
                os.replace(film, self.renders / f"{key}.mp4")
            self.update_export(key, "done", "Ready to download")
        except Exception as error:
            self.update_export(key, "error", str(error))


def export_record(row):
    result = dict(row)
    if result["state"] == "done":
        result["url"] = f"/renders/{result['id']}.mp4"
    return result


def execute(args):
    try:
        result = subprocess.run([ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error",
                                 "-xerror", *args], capture_output=True, timeout=10800, check=False)
    except subprocess.TimeoutExpired as error:
        raise ValueError("The video encoder timed out.") from error
    if result.returncode:
        detail = result.stderr.decode(errors="replace").strip().splitlines()
        raise ValueError(detail[-1] if detail else "The footage could not be encoded.")


def render_segment(clip, target, normalize=True):
    start, end = clip["start"], clip["end"]
    seek = ["-ss", f"{start:.3f}"] if start else []
    trim = ["-t", f"{end - start:.3f}"] if end is not None else []
    address = clip["reel"]["preview"]
    filters = ("scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,"
               "pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p") if normalize else (
               "pad=ceil(iw/2)*2:ceil(ih/2)*2,format=yuv420p")
    try:
        execute([*seek, *input_args(address), *trim, "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", filters,
                 "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "19",
                 "-movflags", "+faststart", str(target)])
    except ValueError as error:
        raise ValueError(f"{clip['reel']['title']}: {error}") from error
    if not target.exists() or target.stat().st_size < 512:
        raise ValueError(f"{clip['reel']['title']}: no video frames in this selection.")
