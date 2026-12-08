"""Channel retrieval: lexical, text-semantic and image-semantic ranks fused with RRF.

A post's document is everything known about it: the describer's output (what is
shown, the text in the picture, type, style, mood, colours, tags), the post or album
caption, where it was forwarded from, and the transcript. Every document has a
content group (``config.group_of``); hidden posts and posts of disabled groups are
never returned.

Three rankings are fused:
  * FTS5 over snowball word stems (Russian stemmer for Cyrillic words, English otherwise);
  * text vectors (``EMBED_MODEL`` through OpenRouter), ``vectors.npy`` next to the DB;
  * image vectors (``VISUAL_MODEL``), ``img_vectors.npy``, written by ``verify``.
Memes whose lettering contains the query words get a small bounded boost. Without
network or a key, search falls back to words only.

This module also holds the small OpenRouter helpers that describe and verify reuse.
"""
import concurrent.futures
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np
import snowballstemmer

from cms import config

log = logging.getLogger(__name__)

VEC = config.INDEX_DIR / "vectors.npy"
VEC_IDS = config.INDEX_DIR / "vectors.ids.json"
IMG_VEC = config.INDEX_DIR / "img_vectors.npy"
IMG_IDS = config.INDEX_DIR / "img_vectors.ids.json"

# Seconds a live query waits for the embedding providers. The text embedding model
# answers in about 1.5 s typically but past 2.5 s for roughly a third of queries
# (measured 2026-12-08), so a tight deadline silently dropped the semantic ranker.
QUERY_TIMEOUT = float(config.setting("QUERY_TIMEOUT") or "5")
# A second identical request is sent when the first has not answered by then;
# whichever returns first wins. Query embeddings cost a millionth of a dollar.
QUERY_HEDGE_AFTER = float(config.setting("QUERY_HEDGE_AFTER") or "1.5")
QUERY_CACHE_SIZE = int(config.setting("QUERY_CACHE_SIZE") or "5000")
QUERY_PREFIX = ("Instruct: Given a search query, retrieve saved Telegram posts (pictures, texts, "
                "voice notes) that match it\nQuery: ")
RRF_K = 60
POOL = 300                   # candidates taken from each ranking
DOC_EMBED_CHARS = 4000
MAX_QUERY_PIXELS = 20_000_000

_QUERY_WORKERS = concurrent.futures.ThreadPoolExecutor(max_workers=8)
_QUERY_SLOTS = threading.BoundedSemaphore(8)

_ru = snowballstemmer.stemmer("russian")
_en = snowballstemmer.stemmer("english")
WORD = re.compile(r"[0-9a-zа-яё]+", re.I)
CYR = re.compile(r"[а-яё]")


# ---------------------------------------------------------------- text helpers

def stems(text: str) -> list:
    """Word stems used both for the FTS index and for queries."""
    out = []
    for word in WORD.findall(text.lower().replace("ё", "е")):
        out.append(_ru.stemWord(word) if CYR.search(word) else _en.stemWord(word))
    return out


def as_list(value) -> list:
    """The describer sometimes returns colors/tags as a comma-separated string."""
    if isinstance(value, str):
        return [x.strip() for x in value.split(",") if x.strip()]
    return [str(x) for x in (value or [])]


def doc_text(row, descr: dict) -> str:
    """Searchable document of one post. ``descr["ru"]`` is the description field
    (its name is historical: it holds text in ``DESCRIBE_LANGUAGE``)."""
    parts = []
    if descr:
        parts += [descr.get("ru", ""), descr.get("text", ""), descr.get("type", ""),
                  descr.get("style", ""), descr.get("mood", ""),
                  ", ".join(as_list(descr.get("colors"))), ", ".join(as_list(descr.get("tags")))]
    parts += [row["text"] or "", row["cap"] or "", row["fwd"] or "", row["tr"] or ""]
    return "\n".join(p for p in parts if p).strip()


def hash_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- groups

def allowed_groups(group: str = None) -> set:
    """Groups a search may return.

    ``None`` or ``config.COMBINED`` means every enabled group; a group name restricts
    to that group if it is enabled. Hidden posts are never allowed.
    """
    enabled = set(config.GROUPS_ENABLED) - {config.HIDDEN}
    if group is None or group == config.COMBINED:
        return enabled
    return {group} & enabled


# ---------------------------------------------------------------- OpenRouter

def post_json(path: str, payload: dict, timeout: float) -> dict:
    """POST JSON to ``{OPENROUTER_URL}/{path}`` with the instance key; return the decoded reply."""
    request = urllib.request.Request(
        config.OPENROUTER_URL.rstrip("/") + "/" + path, data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {config.api_key()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode())


def normalized(rows: list) -> np.ndarray:
    matrix = np.asarray(rows, dtype=np.float32)
    return matrix / np.linalg.norm(matrix, axis=1, keepdims=True)


def embed_inputs(model: str, inputs: list, batch: int = 64, timeout: float = 120,
                 attempts: int = 4, retry_delay: float = 3, **extra) -> np.ndarray:
    """Unit-length embeddings for ``inputs`` (texts or multimodal items), order preserved."""
    out = []
    for i in range(0, len(inputs), batch):
        payload = {"model": model, "input": inputs[i:i + batch], **extra}
        for attempt in range(attempts):
            try:
                data = post_json("embeddings", payload, timeout)["data"]
                break
            except Exception:
                if attempt == attempts - 1:
                    raise
                time.sleep(retry_delay * (attempt + 1))
        out += [d["embedding"] for d in sorted(data, key=lambda d: d["index"])]
    return normalized(out)


def embed(texts: list, batch: int = 64, timeout: float = 120, attempts: int = 4) -> np.ndarray:
    """Text vectors from ``EMBED_MODEL``."""
    return embed_inputs(config.EMBED_MODEL, texts, batch=batch, timeout=timeout, attempts=attempts)


def require_visual_model() -> str:
    if not config.VISUAL_MODEL:
        raise RuntimeError("Search by image is disabled: CMS_VISUAL_MODEL is empty")
    return config.VISUAL_MODEL


def single_vector(item: dict) -> np.ndarray:
    """Embed one multimodal query item with the visual model and validate the result."""
    reply = post_json("embeddings", {"model": require_visual_model(), "input": [item],
                                     "input_type": "query"}, QUERY_TIMEOUT)
    vector = np.asarray(reply["data"][0]["embedding"], dtype=np.float32)
    norm = np.linalg.norm(vector)
    if vector.ndim != 1 or not np.isfinite(vector).all() or norm == 0:
        raise ValueError("Invalid visual query embedding")
    return vector / norm


def visual_query(text: str) -> np.ndarray:
    """Encode words in the same space as the stored image vectors."""
    return single_vector({"content": [{"type": "text", "text": text}]})


def jpeg_data_url(image, size: int, quality: int) -> str:
    """Shrink a PIL image to fit ``size`` pixels and return it as a JPEG data URL."""
    import base64
    import io
    image = image.convert("RGB")
    image.thumbnail((size, size))
    stream = io.BytesIO()
    image.save(stream, format="JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


def visual_image_query(data: bytes) -> np.ndarray:
    """Encode a user-supplied image (bounded size) without keeping it on disk."""
    import io
    from PIL import Image
    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > MAX_QUERY_PIXELS:
            raise ValueError("Image dimensions exceed the supported limit")
        url = jpeg_data_url(image, 1024, 85)
    return single_vector({"content": [{"type": "image_url", "image_url": {"url": url}}]})


class QueryCache:
    """Persistent query-vector cache: a repeated query answers instantly and identically.

    Keys are (model, text); vectors live in ``query_cache.db`` next to the index, so
    restarts keep them. A late provider answer still lands here for the next query.
    """

    def __init__(self, path: Path = None, size: int = None):
        self.path = path or config.INDEX_DIR / "query_cache.db"
        self.size = QUERY_CACHE_SIZE if size is None else size
        self.lock = threading.Lock()

    def _db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("CREATE TABLE IF NOT EXISTS q (model TEXT, text TEXT, vec BLOB, used REAL, "
                   "PRIMARY KEY (model, text))")
        return db

    def get(self, model: str, text: str):
        if self.size <= 0:
            return None
        with self.lock:
            db = self._db()
            try:
                row = db.execute("SELECT vec FROM q WHERE model=? AND text=?", (model, text)).fetchone()
                if row:
                    db.execute("UPDATE q SET used=? WHERE model=? AND text=?", (time.time(), model, text))
                    db.commit()
            finally:
                db.close()
        return np.frombuffer(row[0], dtype=np.float32).copy() if row else None

    def put(self, model: str, text: str, vector: np.ndarray) -> None:
        if self.size <= 0:
            return
        with self.lock:
            db = self._db()
            try:
                db.execute("INSERT OR REPLACE INTO q VALUES (?,?,?,?)",
                           (model, text, np.asarray(vector, dtype=np.float32).tobytes(), time.time()))
                db.execute("DELETE FROM q WHERE rowid IN (SELECT rowid FROM q ORDER BY used DESC "
                           "LIMIT -1 OFFSET ?)", (self.size,))
                db.commit()
            finally:
                db.close()


QUERY_CACHE = QueryCache()


def hedged(call, hedge_after: float = None):
    """Run ``call()``; if it has not answered within ``hedge_after`` seconds, race a second copy.

    Returns the first successful result; raises the last error when both fail.
    """
    hedge_after = QUERY_HEDGE_AFTER if hedge_after is None else hedge_after
    done = threading.Event()
    results, errors = [], []

    def attempt():
        try:
            value = call()
            results.append(value)
            done.set()
        except Exception as error:  # noqa: BLE001 - reported to the caller below
            errors.append(error)
            if len(errors) >= started[0]:
                done.set()

    started = [1]
    threading.Thread(target=attempt, daemon=True).start()
    if not done.wait(hedge_after) and hedge_after > 0:
        started[0] = 2
        threading.Thread(target=attempt, daemon=True).start()
    done.wait()
    if results:
        return results[0]
    raise errors[-1]


def cached_query_vector(model: str, text: str, compute) -> np.ndarray:
    """Query vector from the cache, else from ``compute()`` (hedged) and stored."""
    vector = QUERY_CACHE.get(model, text)
    if vector is None:
        vector = hedged(compute)
        QUERY_CACHE.put(model, text, vector)
    return vector


def submit_query(function, *args):
    """Run a provider call in the shared pool; None when both slots are busy.

    Bounds both running requests and queued work when a provider is slow.
    """
    if not _QUERY_SLOTS.acquire(blocking=False):
        return None
    try:
        future = _QUERY_WORKERS.submit(function, *args)
    except Exception:
        _QUERY_SLOTS.release()
        raise
    future.add_done_callback(lambda _: _QUERY_SLOTS.release())
    return future


# ---------------------------------------------------------------- build

def post_rows(db) -> list:
    db.row_factory = sqlite3.Row
    return db.execute("""SELECT p.id, p.kind, p.text, p.fwd, d.data, t.text AS tr,
            CASE WHEN p.grp != p.id AND coalesce(p.text,'') = '' THEN g.text END AS cap
        FROM posts p LEFT JOIN descr d USING(id) LEFT JOIN transcript t USING(id)
        LEFT JOIN posts g ON g.id = p.grp ORDER BY p.id""").fetchall()


def collect_docs(db) -> list:
    """[(id, kind, group, text)] for every post that has anything searchable."""
    docs = []
    for row in post_rows(db):
        descr = json.loads(row["data"]) if row["data"] else {}
        text = doc_text(row, descr)
        if text:
            docs.append((row["id"], row["kind"], config.group_of(row["kind"], descr), text))
    return docs


def write_lexical(db, docs: list) -> None:
    db.execute("BEGIN")
    db.execute("DROP TABLE IF EXISTS fts")
    db.execute("CREATE VIRTUAL TABLE fts USING fts5(body, tokenize='unicode61')")
    db.execute("DROP TABLE IF EXISTS docs")
    db.execute("CREATE TABLE docs (id INTEGER PRIMARY KEY, kind TEXT, grp TEXT, body TEXT)")
    db.executemany("INSERT INTO fts(rowid, body) VALUES (?,?)",
                   [(pid, " ".join(stems(text))) for pid, _, _, text in docs])
    db.executemany("INSERT INTO docs VALUES (?,?,?,?)", docs)
    db.commit()


def load_text_vectors() -> dict:
    """Existing text vectors keyed by (post id, document hash)."""
    if not (VEC.exists() and VEC_IDS.exists()):
        return {}
    meta = json.loads(VEC_IDS.read_text())
    matrix = np.load(VEC)
    return {(i, h): matrix[k] for k, (i, h) in enumerate(zip(meta["ids"], meta["hashes"]))}


def write_text_vectors(ids: list, hashes: list, matrix: np.ndarray) -> None:
    """Publish ids first, then the matrix: the bot reloads when the matrix changes."""
    tmp_ids = VEC_IDS.with_suffix(".tmp")
    tmp_ids.write_text(json.dumps({"ids": ids, "hashes": hashes}))
    tmp_ids.replace(VEC_IDS)
    tmp_vec = VEC.with_suffix(".tmp")
    with open(tmp_vec, "wb") as fh:
        np.save(fh, matrix)
    tmp_vec.replace(VEC)


def update_text_vectors(docs: list) -> None:
    """Embed only new or changed documents and rewrite the vector files."""
    old = load_text_vectors()
    hashes = [hash_text(d[3]) for d in docs]
    todo = [k for k, d in enumerate(docs) if (d[0], hashes[k]) not in old]
    log.info("Vectors: %d new or changed of %d", len(todo), len(docs))
    new = {}
    if todo:
        started = time.time()
        new = dict(zip(todo, embed([docs[k][3][:DOC_EMBED_CHARS] for k in todo])))
        log.info("  embedded in %.0f s", time.time() - started)
    rows = [new[k] if k in new else old[(d[0], hashes[k])] for k, d in enumerate(docs)]
    matrix = np.stack(rows).astype(np.float32) if rows else np.zeros((0, 1), np.float32)
    write_text_vectors([d[0] for d in docs], hashes, matrix)


def build() -> int:
    """Rebuild the word index and refresh text vectors; return a process exit code."""
    db = sqlite3.connect(config.DB)
    docs = collect_docs(db)
    write_lexical(db, docs)
    db.close()
    log.info("Words: indexed %d posts", len(docs))
    if config.EMBED_MODEL:
        update_text_vectors(docs)
    else:
        log.info("Text vectors skipped: CMS_EMBED_MODEL is empty")
    log.info("Index built")
    return 0


# ---------------------------------------------------------------- search

def mtime(path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def rrf(ranked_lists: list) -> dict:
    """Reciprocal rank fusion of several ranked id lists."""
    score = {}
    for ranked in ranked_lists:
        for rank, pid in enumerate(ranked):
            score[pid] = score.get(pid, 0) + 1 / (RRF_K + rank + 1)
    return score


def boost_lettering(score: dict, toks: list, lettering: dict) -> None:
    """Raise memes whose picture text covers the query words; the boost is bounded so
    scene and semantic evidence still matter."""
    if not toks:
        return
    query_words = set(toks)
    phrase = " " + " ".join(toks) + " "
    for pid in score.keys() & lettering.keys():
        words, text = lettering[pid]
        coverage = len(query_words & words) / len(query_words)
        phrase_match = len(toks) > 1 and phrase in text
        score[pid] *= 1 + 0.15 * coverage ** 2 + 0.05 * phrase_match


class Index:
    """Loaded once per bot process; reloads itself when the index files are rebuilt.

    Public attributes: ``ids`` (post ids in the index), ``group`` ({post id: group}).
    """

    def __init__(self):
        self.stamp = None
        self.ids = []
        self.mat = None
        self.group = {}
        self.meme_lettering = {}
        self.image_stamp = None
        self.image_ids = []
        self.image_mat = None
        self.reload()

    # -- loading

    def db(self):
        return sqlite3.connect(config.DB.as_uri() + "?mode=ro", uri=True)

    def reload(self):
        """Reload documents and vectors if ``build`` ran since the last load."""
        self.reload_images()
        vec_stamp = mtime(VEC)
        # Without text vectors there is nothing else to watch, so follow the database.
        stamp = (vec_stamp, mtime(config.DB) if vec_stamp is None else None)
        if stamp == self.stamp:
            return
        if not config.DB.exists():
            raise RuntimeError(f"No database at {config.DB}: run ingest and build first")
        db = self.db()
        try:
            self.group = dict(db.execute("SELECT id, grp FROM docs"))
        except sqlite3.OperationalError:
            raise RuntimeError("The search index is not built: run `python -m cms build`")
        self.meme_lettering = self.load_lettering(db)
        db.close()
        self.load_text_vectors()
        self.stamp = stamp

    def load_text_vectors(self):
        if VEC.exists() and VEC_IDS.exists():
            self.mat = np.load(VEC)
            self.ids = json.loads(VEC_IDS.read_text())["ids"]
            if self.mat.shape[0] != len(self.ids):
                raise ValueError("Text vector identity mismatch")
        else:
            self.mat = None
            self.ids = sorted(self.group)

    @staticmethod
    def load_lettering(db) -> dict:
        """Stemmed picture text of memes: {post id: (word set, padded stem string)}."""
        lettering = {}
        for pid, text in db.execute("""
                SELECT id, json_extract(data, '$.text') FROM descr JOIN docs USING(id)
                WHERE docs.grp = 'meme' AND json_type(data, '$.text') = 'text'"""):
            words = stems(text)
            if words:
                lettering[pid] = (frozenset(words), " " + " ".join(words) + " ")
        return lettering

    def reload_images(self):
        """An absent, disabled or partially published image cache leaves text search working."""
        if not config.VISUAL_MODEL:
            self.image_ids, self.image_mat, self.image_stamp = [], None, None
            return
        try:
            stamp = (IMG_VEC.stat().st_mtime_ns, IMG_IDS.stat().st_mtime_ns)
            if stamp == self.image_stamp:
                return
            ids = json.loads(IMG_IDS.read_text())
            matrix = np.load(IMG_VEC, allow_pickle=False)
            if matrix.ndim != 2 or len(ids) != matrix.shape[0] or len(set(ids)) != len(ids):
                raise ValueError("Image vector identity mismatch")
            self.image_ids, self.image_mat, self.image_stamp = ids, matrix, stamp
        except (OSError, ValueError, TypeError):
            self.image_ids, self.image_mat, self.image_stamp = [], None, None

    # -- rankings

    def lexical(self, toks: list) -> list:
        if not toks:
            return []
        query = " OR ".join('"%s"' % t.replace('"', "") for t in toks)
        db = self.db()
        try:
            return [r[0] for r in db.execute(
                "SELECT rowid FROM fts WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?", (query, POOL))]
        finally:
            db.close()

    def dense_text(self, query):
        text = QUERY_PREFIX + query
        vector = cached_query_vector(config.EMBED_MODEL, text, lambda: embed(
            [text], timeout=QUERY_TIMEOUT, attempts=1)[0])
        return [self.ids[k] for k in np.argsort(-(self.mat @ vector))[:POOL]]

    def dense_images(self, query):
        vector = cached_query_vector("visual:" + config.VISUAL_MODEL, query, lambda: visual_query(query))
        return [self.image_ids[k] for k in np.argsort(-(self.image_mat @ vector))[:POOL]]

    def semantic(self, query) -> list:
        """Ranked lists from the embedding providers that answered within the deadline."""
        functions = []
        if self.mat is not None and len(self.ids) and config.EMBED_MODEL:
            functions.append(self.dense_text)
        if self.image_ids:
            functions.append(self.dense_images)
        submitted = [(submit_query(fn, query), fn) for fn in functions]
        for future, fn in submitted:
            if future is None:
                log.warning("Ranker %s skipped: all query workers busy", fn.__name__)
        submitted = [(future, fn) for future, fn in submitted if future]
        futures = [future for future, _ in submitted]
        if not futures:
            return []
        started = time.time()
        completed, pending = concurrent.futures.wait(futures, timeout=QUERY_TIMEOUT)
        ranked_lists = []
        for future, function in submitted:
            if future not in completed:
                log.warning("Ranker %s missed the %.1f s deadline; results use the others",
                            function.__name__, time.time() - started)
                continue
            try:
                ranked_lists.append(future.result())
            except Exception as error:
                log.warning("Query embedding unavailable: %s", type(error).__name__)
        for future in pending:
            future.cancel()
        return ranked_lists

    def visible(self, ranked: list, group: str = None) -> list:
        """[(post id, group)] restricted to the allowed groups, order kept."""
        allowed = allowed_groups(group)
        return [(p, self.group[p]) for p in ranked if self.group.get(p) in allowed]

    # -- public API

    def search(self, query: str, group: str = None) -> list:
        """All matching posts, best first: [(post id, group)].

        ``group``: None or ``config.COMBINED`` for every enabled group, or one group
        name. Hidden posts and disabled groups are never returned.
        """
        self.reload()
        toks = stems(query)
        score = rrf([self.lexical(toks)] + self.semantic(query))
        boost_lettering(score, toks, self.meme_lettering)
        return self.visible(sorted(score, key=lambda p: -score[p]), group)

    def search_image(self, data: bytes, group: str = None) -> list:
        """Visually similar posts for an image (bytes), best first: [(post id, group)]."""
        require_visual_model()
        self.reload()
        if not self.image_ids:
            raise ValueError("Image search index is unavailable: run `python -m cms verify`")
        future = submit_query(visual_image_query, data)
        if future is None:
            raise TimeoutError("Image search is busy")
        vector = future.result(timeout=QUERY_TIMEOUT)
        ranked = np.argsort(-(self.image_mat @ vector))[:POOL]
        return self.visible([self.image_ids[k] for k in ranked], group)

    def in_group(self, grp: str) -> list:
        """Every visible post id of a group (or of all enabled groups for COMBINED)."""
        self.reload()
        allowed = allowed_groups(grp)
        return [p for p, g in self.group.items() if g in allowed]

    def brief(self, pid: int) -> str:
        """First line of the post's document (its description), or ""."""
        db = self.db()
        try:
            row = db.execute("SELECT body FROM docs WHERE id=?", (pid,)).fetchone()
        finally:
            db.close()
        return row[0].split("\n", 1)[0] if row else ""
