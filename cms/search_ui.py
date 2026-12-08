"""Search results inside the selected content group, with «More» and «List» buttons.

The group comes ready from the bot's panel (``cms.bot``). In "separate" mode an empty
result tells the user which other groups have hits; in "combined" mode every enabled
group is searched at once under the pseudo-group ``config.COMBINED``. Pictures are
sent as native albums of up to 10 when their file_ids are known (``cms.media``),
everything else is forwarded from the channel. In folder mode (``config.SOURCE``)
files are sent instead of forwarded (``bot.send_post``), pictures without a known
file_id are uploaded inside the album, and captions show file paths.

The index is loaded once; without it the bot keeps running without search.

``bot`` arguments are the ``cms.bot`` module or any object with the same
``call``, ``send``, ``forward``, ``log``, ``ApiError`` and ``MDB`` attributes
(plus ``send_post`` and ``MAX_PHOTO_UPLOAD`` in folder mode).
"""
import json
import random
import secrets
import time

from cms import config, media
from cms.strings import group_label, t

PAGE = 10
MAX_RESULTS = 100
RANDOM_FALLBACK_TRIES = 40
SESSION_TTL = 6 * 3600
PICTURE_GROUPS = ("art", "meme")
SESSIONS = {}          # chat_id -> {"q", "grp", "ids", "pos", "t", "sid", "random", "page_start"}
IX = None              # the cms.search.Index, or None when search is unavailable


# ---------------------------------------------------------------- groups

def panel_groups() -> list:
    """Groups that get a panel button; empty when no choice is needed."""
    if config.SEARCH_MODE == "combined" or len(config.GROUPS_ENABLED) < 2:
        return []
    return list(config.GROUPS_ENABLED)


def default_group() -> str:
    return config.COMBINED if config.SEARCH_MODE == "combined" else config.DEFAULT_GROUP


def valid_group(group: str) -> str:
    """``group`` if a user may search it under the current settings, else the default."""
    if config.SEARCH_MODE == "combined":
        return config.COMBINED
    return group if group in config.GROUPS_ENABLED else config.DEFAULT_GROUP


def in_view(raw_group: str, group: str) -> bool:
    """True when a post of ``raw_group`` belongs to the selected (visible) ``group``."""
    return config.visible_group(raw_group) == group


def is_picture_group(group: str) -> bool:
    if group == config.COMBINED:
        return any(g in config.GROUPS_ENABLED for g in PICTURE_GROUPS)
    return group in PICTURE_GROUPS


def group_ids(group: str) -> list:
    """All indexed post ids visible under ``group``."""
    if group == config.COMBINED:
        return [pid for g in config.GROUPS_ENABLED for pid in IX.in_group(g)]
    return list(IX.in_group(group))


# ---------------------------------------------------------------- index

def load(log, factory=None):
    """Load the search index once; on failure the bot runs without search."""
    global IX
    _loader.update(log=log, factory=factory)
    _last_attempt[0] = time.time()
    try:
        started = time.time()
        if factory is None:
            from cms.search import Index as factory
        IX = factory()
        log(f"search: index loaded in {time.time() - started:.0f} s, {len(IX.ids)} posts")
    except Exception as error:
        IX = None
        log("search unavailable:", repr(error))
    return IX


RETRY_EVERY = 60        # seconds between attempts to load a missing index
_last_attempt = [0.0]
_loader = {"log": print, "factory": None}


def ensure():
    """The index, loading it again when it was missing (e.g. the bot started before build)."""
    if IX is None and time.time() - _last_attempt[0] >= RETRY_EVERY:
        _last_attempt[0] = time.time()
        load(_loader["log"], _loader["factory"])
    return IX


# ---------------------------------------------------------------- keyboards

def more_keyboard(pos: int, total: int, sid: str) -> str:
    row = []
    if pos < total:
        row.append({"text": t("more_button"), "callback_data": f"{sid}:more"})
    row.append({"text": t("list_button"), "callback_data": f"{sid}:list"})
    return json.dumps({"inline_keyboard": [row]}, ensure_ascii=False)


def list_keyboard(start: int, count: int, total: int, sid: str) -> str:
    numbers = [{"text": str(start + k + 1), "callback_data": f"{sid}:pick:{start + k}"}
               for k in range(count)]
    nav = []
    if start > 0:
        nav.append({"text": "◀", "callback_data": f"{sid}:page:{max(0, start - PAGE)}"})
    if start + count < total:
        nav.append({"text": "▶", "callback_data": f"{sid}:page:{start + PAGE}"})
    rows = [numbers[:5], numbers[5:], nav]
    return json.dumps({"inline_keyboard": [row for row in rows if row]}, ensure_ascii=False)


# ---------------------------------------------------------------- text search

def run(bot, st, chat_id: int, query: str, group: str):
    """Send the first result page of ``query`` in ``group``, with navigation."""
    if ensure() is None:
        bot.send(chat_id, t("search_unavailable"), keyboard=True)
        return
    ids, counts = collect_hits(IX.search(query), set(st["gone"]), group)
    if not ids:
        bot.send(chat_id, empty_result_text(group, counts), keyboard=True)
        return
    start_results(bot, st, chat_id, query, group, ids)


def collect_hits(hits, gone: set, group: str):
    """Up to MAX_RESULTS ids in ``group`` and the hit count of every visible group."""
    ids, counts = [], {}
    for pid, raw_group in hits:
        visible = config.visible_group(raw_group)
        if pid in gone or visible is None:
            continue
        counts[visible] = counts.get(visible, 0) + 1
        if visible == group and len(ids) < MAX_RESULTS:
            ids.append(pid)
    return ids, counts


def empty_result_text(group: str, counts: dict) -> str:
    if not panel_groups():
        return t("nothing_found")
    elsewhere = ", ".join(t("elsewhere_item", group=group_label(g), count=n)
                          for g, n in counts.items() if g != group)
    tail = t("found_elsewhere", elsewhere=elsewhere) if elsewhere else t("try_other_words")
    return t("nothing_in_group", group=group_label(group)) + tail


def start_results(bot, st, chat_id, query, group, ids, is_random=False):
    """Start a navigable result collection for a text, image or random query."""
    SESSIONS[chat_id] = {"q": query, "grp": group, "ids": ids, "pos": 0, "t": time.time(),
                         "sid": secrets.token_hex(4), "random": is_random}
    show_next(bot, st, chat_id)


def session(bot, chat_id):
    """The live session of ``chat_id``, or None after telling the user it expired."""
    s = SESSIONS.get(chat_id)
    if not s or time.time() - s["t"] > SESSION_TTL:
        bot.send(chat_id, t("session_expired"))
        return None
    s.setdefault("sid", secrets.token_hex(4))
    s["t"] = time.time()
    return s


def post_link(st, pid) -> str:
    if config.folder_mode():
        from cms import folder
        return folder.display_path(pid)
    username = st.get("channel_username")
    if username:
        return f"https://t.me/{username}/{pid}"
    channel = str(st["channel_id"])
    return f"https://t.me/c/{channel.removeprefix('-100')}/{pid}"


# ---------------------------------------------------------------- delivery

PROTECTION_TTL = 300            # seconds a channel's protected-content flag is cached
_protection = {"checked": 0.0, "protected": True}


def content_protected(bot, st) -> bool:
    """True when the channel forbids copying (or its status is unknown); cached briefly."""
    if config.folder_mode():
        return False                # the files are the owner's own
    if time.time() - _protection["checked"] < PROTECTION_TTL:
        return _protection["protected"]
    try:
        channel = bot.call("getChat", {"chat_id": st["channel_id"]})
        protected = not isinstance(channel, dict) or bool(channel.get("has_protected_content", False))
    except bot.ApiError:
        return True                 # unknown now; do not cache a failure
    _protection.update(checked=time.time(), protected=protected)
    return protected


def cached_files(bot, st, ids: list) -> dict:
    """Known file_ids for ``ids``, unless the channel forbids copying its content."""
    if content_protected(bot, st):
        return {}
    return media.lookup(bot.MDB, ids)


def album_run(ids: list, cached: dict, gone: set, uploadable: dict = None) -> list:
    """Leading run of [(post id, file_id)] that are known photos, ready for one album.

    With ``uploadable`` ({post id: path}, folder mode) photos without a file_id join
    the run as (post id, None) and are uploaded with the album."""
    photos = []
    for pid in ids:
        entry = cached.get(pid)
        if pid in gone:
            break
        if entry and entry[0] == "photo":
            photos.append((pid, entry[1]))
        elif not entry and uploadable and pid in uploadable:
            photos.append((pid, None))
        else:
            break
    return photos


def uploadable_photos(bot, ids: list) -> dict:
    """{post id: path} of folder pictures small enough to upload as album photos."""
    from cms import folder
    found = {}
    for pid, (kind, path, _) in folder.posts_info(ids).items():
        try:
            if kind == "photo" and path.stat().st_size <= bot.MAX_PHOTO_UPLOAD:
                found[pid] = path
        except OSError:
            continue
    return found


def remember_album(bot, photos: list, sent) -> None:
    """Record the file_ids of an uploaded album (folder mode)."""
    for (pid, _), msg in zip(photos, sent if isinstance(sent, list) else []):
        try:
            media.remember(bot.MDB, pid, msg)
        except Exception as error:  # the file_id store must never break delivery
            bot.log("media:", repr(error))


def send_album(bot, st, chat_id, photos: list, first_number: int, uploads: dict = None) -> bool:
    """Send photos as one album; False when Telegram rejected the cached files.

    ``uploads`` ({post id: path}) supplies the files of photos without a file_id."""
    payload = [{"type": "photo", "media": file_id or f"attach://p{k}",
                "caption": f"{first_number + k}. {post_link(st, pid)}"}
               for k, (pid, file_id) in enumerate(photos)]
    params = {"chat_id": chat_id, "media": json.dumps(payload, ensure_ascii=False)}
    try:
        if not uploads:
            bot.call("sendMediaGroup", params)
        else:
            files = {f"p{k}": uploads[pid] for k, (pid, file_id) in enumerate(photos) if not file_id}
            sent = bot.call("sendMediaGroup", params, files=files, timeout=300)
            remember_album(bot, photos, sent)
    except bot.ApiError as error:
        # A rejected cached file is recovered by forwarding the source posts.
        # An uncertain network result must not trigger duplicate sends.
        if error.code != 400:
            raise
        bot.log("album rejected, forwarding source posts:", error.description)
        return False
    return True


def send_page(bot, st, chat_id, s, single=False) -> bool:
    """Deliver one page and advance the session only past delivered or skipped posts."""
    start = s["pos"]
    albums = not single and is_picture_group(s["grp"])
    stop = min(len(s["ids"]), start + (PAGE if albums else 1))
    cached = cached_files(bot, st, s["ids"][start:stop]) if albums else {}
    uploads = uploadable_photos(bot, s["ids"][start:stop]) if albums and config.folder_mode() else None
    sent = False
    while s["pos"] < stop:
        pos = s["pos"]
        gone = set(st["gone"])
        if s["ids"][pos] in gone:
            s["pos"] += 1
            continue
        photos = album_run(s["ids"][pos:stop], cached, gone, uploads) if albums else []
        if len(photos) >= 2 and send_album(bot, st, chat_id, photos, pos + 1, uploads):
            s["pos"] += len(photos)
            sent = True
            continue
        if deliver(bot, st, chat_id, s["ids"][pos], pos + 1):
            sent = True
        s["pos"] += 1
    s["page_start"] = start
    return sent


def deliver(bot, st, chat_id, pid, number=None):
    """Send one post: forward it from the channel, or send the file in folder mode."""
    if config.folder_mode():
        return bot.send_post(st, chat_id, pid, number)
    return bot.forward(st, chat_id, pid)


def show_next(bot, st, chat_id: int, single=False):
    s = session(bot, chat_id)
    if not s:
        return
    while not send_page(bot, st, chat_id, s, single):
        if s["pos"] >= len(s["ids"]):
            bot.send(chat_id, t("no_more"))
            return
    label = t("random_label") if s.get("random") else t("query_label", query=s["q"][:60])
    footer = t("page_footer", start=s["page_start"] + 1, stop=s["pos"], total=len(s["ids"]),
               group=group_label(s["grp"]), label=label)
    bot.call("sendMessage", {"chat_id": chat_id, "disable_notification": True, "text": footer,
                             "reply_markup": more_keyboard(s["pos"], len(s["ids"]), s["sid"])})


def show_list(bot, chat_id: int, start: int, edit_msg=None):
    s = session(bot, chat_id)
    if not s:
        return
    chunk = s["ids"][start:start + PAGE]
    lines = [t("list_header", group=group_label(s["grp"]), query=s["q"][:60],
               start=start + 1, stop=start + len(chunk), total=len(s["ids"]))]
    paths = {}
    if config.folder_mode():
        from cms import folder
        paths = {pid: info[2] for pid, info in folder.posts_info(chunk).items()}
    for k, pid in enumerate(chunk):
        brief = IX.brief(pid).replace(chr(10), " ")
        if pid in paths:
            lines.append(f"{start + k + 1}. {paths[pid]}: {shorten(brief, 80)}")
        else:
            lines.append(f"{start + k + 1}. {shorten(brief, 110)}")
    params = {"chat_id": chat_id, "text": "\n".join(lines), "disable_web_page_preview": True,
              "reply_markup": list_keyboard(start, len(chunk), len(s["ids"]), s["sid"])}
    if edit_msg:
        try:
            bot.call("editMessageText", dict(params, message_id=edit_msg))
            return
        except bot.ApiError:
            pass
    bot.call("sendMessage", params)


def shorten(text: str, limit: int) -> str:
    return text[:limit] + "…" if len(text) > limit else text


# ---------------------------------------------------------------- random

def random_post(bot, st, chat_id: int, group: str) -> bool:
    """Start a random picture collection, or send one random non-picture post.

    False means the index is unavailable and the caller should fall back."""
    if ensure() is None:
        return False
    gone = set(st["gone"])
    pool = [pid for pid in group_ids(group) if pid not in gone]
    if is_picture_group(group):
        start_results(bot, st, chat_id, "", group, random.sample(pool, min(MAX_RESULTS, len(pool))),
                      is_random=True)
        return True
    for pid in random.sample(pool, min(RANDOM_FALLBACK_TRIES, len(pool))):
        if deliver(bot, st, chat_id, pid):
            return True
    bot.send(chat_id, t("no_live_post"))
    return True


# ---------------------------------------------------------------- buttons under results

def on_callback(bot, st, cq: dict):
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    parts = (cq.get("data") or "").split(":", 2)
    s = SESSIONS.get(chat_id)
    valid = bool(s and time.time() - s["t"] <= SESSION_TTL and len(parts) >= 2
                 and s.get("sid") == parts[0])
    try:
        bot.call("answerCallbackQuery", {"callback_query_id": cq["id"],
                                         "text": None if valid else t("callback_expired")})
    except bot.ApiError:
        pass
    if valid:
        dispatch(bot, st, chat_id, msg.get("message_id"), s, parts)


def dispatch(bot, st, chat_id, message_id, s, parts):
    action = parts[1]
    if action == "more":
        show_next(bot, st, chat_id)
        try:
            bot.call("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id})
        except bot.ApiError:
            pass
    elif action == "list":
        show_list(bot, chat_id, s.get("page_start", 0))
    elif action in ("page", "pick") and len(parts) == 3 and parts[2].isdigit():
        k = int(parts[2])
        if not 0 <= k < len(s["ids"]):
            return
        if action == "page":
            show_list(bot, chat_id, k, edit_msg=message_id)
        else:
            s["pos"] = k
            show_next(bot, st, chat_id, single=True)
