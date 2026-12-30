"""PySceneDetect ingestion and grouped cosine retrieval in embedded Qdrant."""
import hashlib
import sqlite3
import threading
import uuid
from pathlib import Path

from PIL import Image

from embeddings import get_embedder

COLLECTION = "siglip_so400m_384_shots_v1"
INGEST_VERSION = "adaptive-keyframes-1"
WIDTH = 1152


def shot_ranges(path):
    from scenedetect import SceneManager, open_video
    from scenedetect.detectors import AdaptiveDetector

    video = open_video(str(path))
    manager = SceneManager()
    # A short minimum still lets the adaptive detector identify brief inserts.
    manager.add_detector(AdaptiveDetector(min_scene_len=5))
    try:
        manager.detect_scenes(video, show_progress=False)
        return [(start.get_frames(), end.get_frames(), start.get_seconds(), end.get_seconds())
                for start, end in manager.get_scene_list(start_in_scene=True)]
    finally:
        video.capture.release()


def keyframes(path):
    import cv2

    ranges = shot_ranges(path)
    video = cv2.VideoCapture(str(path))
    try:
        fps = video.get(cv2.CAP_PROP_FPS)
        if not video.isOpened() or not fps or not ranges:
            raise ValueError("Video has no decodable shots.")
        for shot, (first, stop, start, end) in enumerate(ranges):
            midpoint = first + (stop - first) // 2
            positions = (first, midpoint, stop - 1) if end - start > 5 else (midpoint,)
            for position in positions:
                if not video.set(cv2.CAP_PROP_POS_FRAMES, position):
                    raise ValueError(f"Could not seek to frame {position}.")
                ok, frame = video.read()
                if not ok:
                    raise ValueError(f"Could not decode frame {position}.")
                yield shot, start, end, position / fps, Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    finally:
        video.release()


class SemanticIndex:
    def __init__(self, root, embedder_factory=get_embedder):
        from qdrant_client import QdrantClient, models

        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "manifest.sqlite"
        self.lock = threading.RLock()
        self.ingest_lock = threading.Lock()
        self.encoder = embedder_factory
        self.models = models
        with sqlite3.connect(self.db) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS media (
                          id TEXT PRIMARY KEY, signature TEXT NOT NULL, generation TEXT NOT NULL,
                          shots INTEGER NOT NULL, frames INTEGER NOT NULL)""")
        self.client = QdrantClient(path=str(self.root / "vectors"), force_disable_check_same_thread=True)
        if not self.client.collection_exists(COLLECTION):
            self.client.create_collection(COLLECTION, vectors_config=models.VectorParams(
                size=WIDTH, distance=models.Distance.COSINE))

    def close(self):
        with self.lock:
            self.client.close()

    def indexed(self, media_id, signature):
        with self.lock, sqlite3.connect(self.db) as db:
            return db.execute("SELECT shots,frames FROM media WHERE id=? AND signature=?",
                              (media_id, signature)).fetchone()

    def ingest_local(self, path, force=False):
        path = Path(path).resolve(strict=True)
        if not path.is_file():
            raise ValueError("Expected a video file.")
        stamp = path.stat()
        media_id = "local:" + hashlib.sha256(str(path).encode()).hexdigest()[:32]
        signature = f"{INGEST_VERSION}:{stamp.st_size}:{stamp.st_mtime_ns}"
        return self.ingest(path, media_id, str(path), signature, force=force, title=path.name)

    def _delete(self, generation):
        self.client.delete(COLLECTION, points_selector=self.models.FilterSelector(
            filter=self.models.Filter(must=[self.models.FieldCondition(
                key="generation", match=self.models.MatchValue(value=generation))])), wait=True)

    def ingest(self, path, media_id, file_path, signature, *, force=False, title="", source_page=""):
        with self.ingest_lock:
            existing = self.indexed(media_id, signature)
            if existing and not force:
                return dict(media_id=media_id, shots=existing[0], keyframes=existing[1], skipped=True)
            generation = uuid.uuid4().hex
            shots = frames = 0
            batch = []
            try:
                for shot, start, end, timestamp, image in keyframes(path):
                    shots = shot + 1
                    frames += 1
                    batch.append((image, dict(media_id=media_id, file_path=file_path, title=title,
                                              source_page=source_page, generation=generation,
                                              shot_id=f"{generation}:{shot}", start_time=start,
                                              end_time=end, keyframe_timestamp=timestamp)))
                    if len(batch) == 4:
                        self._write(batch)
                        batch.clear()
                if batch:
                    self._write(batch)
                if not frames:
                    raise ValueError("No keyframes were generated.")
                with self.lock, sqlite3.connect(self.db) as db:
                    old = db.execute("SELECT generation FROM media WHERE id=?", (media_id,)).fetchone()
                    db.execute("INSERT OR REPLACE INTO media VALUES (?,?,?,?,?)",
                               (media_id, signature, generation, shots, frames))
            except Exception:
                with self.lock:
                    self._delete(generation)
                raise
            if old:
                with self.lock:
                    self._delete(old[0])
            return dict(media_id=media_id, shots=shots, keyframes=frames, skipped=False)

    def _write(self, batch):
        vectors = self.encoder().embed_images([image for image, _ in batch])
        points = [self.models.PointStruct(id=uuid.uuid4().hex, vector=vector, payload=payload)
                  for (_, payload), vector in zip(batch, vectors)]
        with self.lock:
            self.client.upsert(COLLECTION, points=points, wait=True)

    def search(self, query, limit=20):
        query = query.strip()
        if not query or len(query) > 500:
            raise ValueError("Enter a query of 1 to 500 characters.")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Limit must be an integer from 1 to 100.")
        with self.lock, sqlite3.connect(self.db) as db:
            if not db.execute("SELECT 1 FROM media LIMIT 1").fetchone():
                return []
        vector = self.encoder().embed_text(query)
        with self.lock, sqlite3.connect(self.db) as db:
            active = [generation for (generation,) in db.execute("SELECT generation FROM media")]
            groups = self.client.query_points_groups(
                COLLECTION, query=vector, group_by="shot_id", group_size=1, limit=limit, with_payload=True,
                query_filter=self.models.Filter(must=[self.models.FieldCondition(
                    key="generation", match=self.models.MatchAny(any=active))])).groups
        fields = ("media_id", "file_path", "title", "source_page", "start_time", "end_time", "keyframe_timestamp")
        return [{**{field: hit.payload[field] for field in fields}, "score": hit.score}
                for group in groups for hit in group.hits[:1]]
