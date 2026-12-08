"""Check that each description belongs to its picture; fix swapped ones, drop the rest.

Why: legacy descriptions were made in batches of up to 30 pictures, and the model
sometimes shifted them by a position or two. New descriptions come from one-post
requests and only their own pair is checked.

How: ``VISUAL_MODEL`` (a multimodal embedding model) puts pictures and text in one
space. Within a batch (descriptions sharing a write time, ``descr.ts``) every picture
is compared with every description. A picture's own description scores about
0.5-0.7, another one 0.1-0.4.
  * the best description for the picture is its own -> correct;
  * the best is another one, the match is mutual and at least ``MOVE_MIN`` ->
    that description moves to this picture;
  * otherwise, or if the own similarity is below ``OWN_MIN`` -> the description is
    deleted and the post is described again by the next ``describe`` run.
Checked pairs (post id + description hash) go to the ``verified`` table and are not
checked twice. Picture vectors are saved to ``img_vectors.npy`` for search by picture.

Cost: pictures are shrunk to 448 px, about $0.0001 each.
With ``VISUAL_MODEL`` empty the step is skipped.
"""
import hashlib
import json
import logging
import sqlite3

import numpy as np
from PIL import Image

from cms import config, search

log = logging.getLogger(__name__)

IMG_VEC = search.IMG_VEC
IMG_IDS = search.IMG_IDS
OWN_MIN = 0.25     # below this the description is surely not about this picture
MOVE_MIN = 0.45    # needed to move a description to another picture
VISUAL = ("photo", "sticker", "video_file", "animation", "video_message")
EMBED_BATCH = 16
EMPTY_DIM = 1024


def embed(inputs: list) -> np.ndarray:
    return search.embed_inputs(config.VISUAL_MODEL, inputs, batch=EMBED_BATCH, timeout=180,
                               attempts=4, retry_delay=5)


def image_file(pid: int, kind: str, rel: str):
    """The picture the describer saw: the still image, or the middle video frame."""
    frames = config.WORK / "frames"
    if kind in ("photo", "sticker"):
        path = config.ROOT / rel
        image = config.still_image(path, pid)
        if image or kind != "sticker" or path.suffix.lower() != ".webm":
            return image
        frame = frames / f"{pid}_0.jpg"
        return frame if frame.is_file() else None
    frame = frames / f"{pid}_1.jpg"
    return frame if frame.exists() else None


def image_input(path) -> dict:
    with Image.open(path) as image:
        url = search.jpeg_data_url(image, 448, 85)
    return {"content": [{"type": "image_url", "image_url": {"url": url}}]}


def text_of(descr: dict) -> str:
    tags = descr.get("tags") or []
    tags = tags if isinstance(tags, list) else [tags]
    return "\n".join([descr.get("ru", ""), descr.get("text", "") or "", ", ".join(map(str, tags))])


def dhash(data: str) -> str:
    return hashlib.sha1(data.encode("utf-8")).hexdigest()[:16]


# Fields derived from the description text, not from the picture: adding them
# (``enrich``) must not send an already verified description back to verification.
DERIVED_FIELDS = ("gist", "subjects")
LEGACY_BATCH_MODELS = ("claude-sonnet-5", "")


def content_hash(data: str) -> str:
    """Hash of the picture-dependent part of a stored description."""
    try:
        descr = json.loads(data)
    except ValueError:
        return dhash(data)
    if isinstance(descr, dict) and any(k in descr for k in DERIVED_FIELDS):
        descr = {k: v for k, v in descr.items() if k not in DERIVED_FIELDS}
        data = json.dumps(descr, ensure_ascii=False)
    return dhash(data)


class ImageVectors:
    """Cache of picture vectors: each post is embedded once."""

    def __init__(self):
        self.vec = {}
        made_by = search.image_model()
        if made_by not in (None, config.VISUAL_MODEL):
            log.warning("Image vectors were made by %s: embedding pictures again", made_by)
        elif IMG_VEC.exists() and IMG_IDS.exists():
            matrix = np.load(IMG_VEC)
            self.vec = dict(zip(json.loads(IMG_IDS.read_text()), matrix))

    def get(self, items: list) -> dict:
        todo = [(pid, path) for pid, path in items if pid not in self.vec]
        if todo:
            vectors = embed([image_input(path) for _, path in todo])
            for (pid, _), vector in zip(todo, vectors):
                self.vec[pid] = vector
        return {pid: self.vec[pid] for pid, _ in items}

    def save(self):
        """Publish ids first, then the matrix (search checks that their sizes agree)."""
        ids = sorted(self.vec)
        tmp_ids = IMG_IDS.with_suffix(".tmp")
        tmp_ids.write_text(json.dumps(ids))
        tmp_ids.replace(IMG_IDS)
        tmp_vec = IMG_VEC.with_suffix(".tmp")
        with open(tmp_vec, "wb") as fh:
            np.save(fh, np.stack([self.vec[i] for i in ids]) if ids else np.zeros((0, EMPTY_DIM), np.float32))
        tmp_vec.replace(IMG_VEC)
        search.IMG_MODEL.write_text(config.VISUAL_MODEL + "\n")


def judge(items: list, similarity: np.ndarray, individual: bool) -> dict:
    """Verdicts for one batch: {post id: (verdict, new data or None, similarity)}.

    ``items`` are (post id, description JSON, path); ``similarity[k, j]`` compares
    picture k with description j. Individual (one-post) requests only check their own pair.
    """
    best_text = similarity.argmax(axis=1)      # best description for each picture
    best_image = similarity.argmax(axis=0)     # best picture for each description
    verdicts = {}
    for k, (pid, data, _) in enumerate(items):
        j = k if individual else int(best_text[k])
        if j == k and similarity[k, k] >= OWN_MIN:
            verdicts[pid] = ("ok", data, float(similarity[k, k]))
        elif j != k and int(best_image[j]) == k and similarity[k, j] >= MOVE_MIN:
            moved = json.loads(items[j][1])
            moved["id"] = pid
            verdicts[pid] = ("moved", json.dumps(moved, ensure_ascii=False), float(similarity[k, j]))
        else:
            verdicts[pid] = ("dropped", None, float(similarity[k, k]))
    return verdicts


def pending_batches(db) -> dict:
    """Unverified descriptions grouped by (write time, one-post request) -> [(id, data, path)]."""
    done = dict(db.execute("SELECT id, dhash FROM verified"))
    rows = db.execute(f"""SELECT d.id, d.data, d.ts, p.kind, p.file, d.model FROM descr d JOIN posts p USING(id)
        WHERE p.kind IN ({','.join('?' * len(VISUAL))}) AND p.file IS NOT NULL ORDER BY d.ts, d.id""",
                      VISUAL).fetchall()
    batches = {}
    for pid, data, ts, kind, rel, model in rows:
        if done.get(pid) == content_hash(data):
            continue
        path = image_file(pid, kind, rel)
        if path:
            # Only descriptions from the original batch describer (stored under these
            # bare model names) may be permuted inside their batch; all others are
            # one post per request.
            individual = (model or "") not in LEGACY_BATCH_MODELS
            batches.setdefault((ts, individual), []).append((pid, data, path))
    return batches


def apply(db, verdicts: dict) -> None:
    for pid, (verdict, data, sim) in verdicts.items():
        if data is None:
            db.execute("DELETE FROM descr WHERE id=?", (pid,))
            db.execute("DELETE FROM verified WHERE id=?", (pid,))
        else:
            db.execute("UPDATE descr SET data=? WHERE id=?", (data, pid))
            db.execute("INSERT OR REPLACE INTO verified VALUES (?,?,?)", (pid, content_hash(data), sim))


def run(dry: bool = False) -> dict:
    """Verify every unchecked description; return verdict counts."""
    stat = {"ok": 0, "moved": 0, "dropped": 0}
    if not config.VISUAL_MODEL:
        log.info("Verification skipped: CMS_VISUAL_MODEL is empty")
        return stat
    db = sqlite3.connect(config.DB, timeout=60)
    db.execute("CREATE TABLE IF NOT EXISTS verified (id INTEGER PRIMARY KEY, dhash TEXT, sim REAL)")
    batches = pending_batches(db)
    log.info("To verify: %d descriptions in %d batches", sum(map(len, batches.values())), len(batches))
    vectors = ImageVectors()
    for n, ((_, individual), items) in enumerate(batches.items(), 1):
        images = vectors.get([(pid, path) for pid, _, path in items])
        picture = np.stack([images[pid] for pid, _, _ in items])
        texts = embed([{"content": [{"type": "text", "text": text_of(json.loads(d))}]} for _, d, _ in items])
        verdicts = judge(items, picture @ texts.T, individual)
        for pid, (verdict, _, sim) in verdicts.items():
            stat[verdict] += 1
            if dry and verdict != "ok":
                log.info("%s %s %.3f", verdict, pid, sim)
        if not dry:
            apply(db, verdicts)
            db.commit()
        vectors.save()  # picture vectors do not depend on the verdict; kept even in a dry run
        if n % 20 == 0:
            log.info("batch %d/%d: %s", n, len(batches), stat)
    log.info("Result: correct %d, moved %d, to redo %d%s", stat["ok"], stat["moved"], stat["dropped"],
             " (dry run, database untouched)" if dry else "")
    db.close()
    return stat
