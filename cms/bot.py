"""Telegram bot that searches one channel.

Any text sent to the bot is a query. The index is built from the channel export:
pictures are described by a vision model, speech is transcribed, and search mixes
word matches with semantic similarity (``cms.search``). With several content groups
in "separate" mode a panel of group buttons sits under the input field; a pressed
button switches search to that group and groups never mix. In "combined" mode, or
with a single enabled group, there is no panel. Round video messages are never sent.
New channel posts are queued in ``state/new/``; ``cms.nightly`` describes them and
rebuilds the index.

The bot serves one owner (CMS_OWNER_ID) and one channel where it is an admin. It
sends posts by forwarding them by number (the Bot API cannot read channel history;
the export provides it). A deleted number raises an error; the bot remembers it and
never touches it again.

Private chat commands:
  any text                  search in the current group; results with «More» and «List»
  a group button            search only in that group from now on
  a photo                   find similar pictures
  /random, /r               a random batch from the current group
  /max <link or number>     set the number of the last channel post (owner)
  /stats                    what the bot knows about the channel (owner)
  /help

Only channel subscribers may use it: the bot checks getChatMember and caches the
answer for ten minutes. The owner always may.

The bot learns its channel from ``cms ingest`` (written into the state) or from a
post the owner forwards to it; as a channel admin it sees new posts itself.

Folder mode (CMS_SOURCE=folder): the posts are files of a folder (``cms.folder``).
There are no channel posts to forward, so the bot sends the files themselves: by a
file_id from ``state/media.db`` when it has one, otherwise by uploading the file and
recording the file_id Telegram returns. Access follows CMS_ACCESS (an allowlist by
default) instead of channel membership, and channel posts are ignored. A contributor
(CMS_CONTRIBUTORS, the owner by default) adds memes by forwarding them to the bot
(``cms.add``); the next nightly run indexes them.

Run from the instance directory (CMS_HOME): ``python -m cms.bot``.
"""
import json
import mimetypes
import random
import re
import secrets
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from cms import add, config, folder, inline, media, search_ui
from cms.strings import all_locale_texts, group_label, t

BOT = sys.modules[__name__]  # search_ui and inline call send/forward/call/ApiError from here
TOKEN = config.BOT_TOKEN
OWNER = config.OWNER_ID
STATE_DIR = config.STATE_DIR
STATE_FILE = STATE_DIR / "state.json"
OFFSET_FILE = STATE_DIR / ".offset"
NEW_DIR = STATE_DIR / "new"
API = "https://api.telegram.org/bot{}/{}"
FILE_API = "https://api.telegram.org/file/bot{}/{}"
POLL_TIMEOUT = 50
MAX_TRIES = 40               # attempts to find a live post for one /random
MEMBER_TTL = 600             # seconds a getChatMember answer is cached
MAX_PHOTO_QUERY = 10 * 1024 * 1024
MAX_UPLOAD = 50 * 1024 * 1024          # Bot API upload limit
MAX_PHOTO_UPLOAD = 10 * 1024 * 1024    # larger pictures are sent as documents
UPLOAD_TIMEOUT = 300
# The panel stays with a user until the bot sends a new one. Bump this when the
# buttons change so everybody gets the new panel with their next message.
PANEL_VERSION = 3
LEGACY_PANEL = ["🎨", "💬", "🎬", "🎙", "📝"]  # the buttons PANEL_VERSION 3 was issued with
MEDIA = ("photo", "video", "animation")
TYPES = MEDIA + ("document", "audio", "voice", "video_note", "sticker", "poll", "text")
UPDATES = ["message", "channel_post", "callback_query", "inline_query"]

MEMBERS = {}                 # user_id -> (checked at, is subscribed)
RUNNING = True
MDB = None                   # state/media.db: file_ids of posts for inline mode
ME = ""                      # bot username without @, for the help text


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


# ---------------------------------------------------------------- Bot API

class ApiError(Exception):
    def __init__(self, code, description):
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description or ""


def multipart(params: dict, files: dict) -> tuple:
    """(body, content type) of a multipart/form-data request; ``files`` maps field -> path."""
    boundary = "cms-" + secrets.token_hex(16)
    parts = []
    for key, value in (params or {}).items():
        if value is None:
            continue
        parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'.encode(),
                  str(value).encode(), b"\r\n"]
    for field, path in files.items():
        path = Path(path)
        name = re.sub(r'["\r\n\\]', "_", path.name)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        parts += [(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
                   f'filename="{name}"\r\nContent-Type: {mime}\r\n\r\n').encode(),
                  path.read_bytes(), b"\r\n"]
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


def _request(method: str, params: dict, timeout: int, files: dict = None) -> dict:
    """One HTTP round trip; returns the decoded Bot API body (ok or not)."""
    if files:
        data, content_type = multipart(params, files)
        request = urllib.request.Request(API.format(TOKEN, method), data=data,
                                         headers={"Content-Type": content_type})
    else:
        data = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None}).encode()
        request = urllib.request.Request(API.format(TOKEN, method), data=data)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        try:
            return json.loads(error.read().decode())
        except Exception:
            return {"ok": False, "error_code": error.code, "description": str(error)}


def call(method: str, params: dict = None, timeout: int = 70, attempts: int = 3, files: dict = None):
    """Call a Bot API method and return its result, retrying network errors and 429.

    ``files`` ({field: path}) uploads files as multipart/form-data."""
    for attempt in range(attempts):
        try:
            body = _request(method, params, timeout, files) if files else _request(method, params, timeout)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            # A lost album reply is ambiguous: retrying could send it twice.
            if attempt == attempts - 1 or method == "sendMediaGroup":
                raise ApiError(0, "network: " + type(error).__name__)
            time.sleep(2 + attempt * 3)
            continue
        if body.get("ok"):
            return body.get("result")
        code = body.get("error_code", 0)
        if code == 429:
            wait = int((body.get("parameters") or {}).get("retry_after", 3))
            log("429, waiting", wait)
            time.sleep(wait + 1)
            continue
        raise ApiError(code, body.get("description", ""))
    raise ApiError(0, "retries exhausted")


def download(file_path: str, limit: int, timeout: int = 60) -> bytes:
    """Download a file by its getFile path, refusing anything larger than ``limit``."""
    with urllib.request.urlopen(FILE_API.format(TOKEN, file_path), timeout=timeout) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("file exceeds size limit")
    return data


# ---------------------------------------------------------------- state

def empty_state() -> dict:
    return {"channel_id": None, "channel_title": "", "channel_username": "", "max_id": 0,
            "known": {}, "gone": []}


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            st.pop("bookmarks", None)  # word bookmarks of the first version are gone
            st.setdefault("channel_username", "")
            return st
        except Exception as error:
            log("state.json is unreadable, starting over:", error)
    return empty_state()


def save_state(st: dict):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


def kind_of(msg: dict) -> str:
    return next((kind for kind in TYPES if kind in msg), "other")


def remember(st: dict, mid: int, kind: str):
    st["known"][str(mid)] = kind


def mark_gone(st: dict, mid: int):
    if mid not in st["gone"]:
        st["gone"].append(mid)
    st["known"].pop(str(mid), None)


def parse_max(text: str):
    """«/max 12345» or a link t.me/c/123/12345, t.me/name/12345 -> 12345."""
    match = re.search(r"t\.me/(?:c/\d+|[A-Za-z0-9_]+)/(\d+)", text)
    if match:
        return int(match.group(1))
    match = re.search(r"\b(\d{1,7})\b", text)
    return int(match.group(1)) if match else None


def pick(st: dict, want=None) -> int:
    """A random post number. ``want`` is a set of kinds: when many posts of those kinds
    are already known, 70 % of the time one of them is taken, otherwise new numbers are explored."""
    gone = set(st["gone"])
    wrong = set()
    if want:
        matching = [int(k) for k, v in st["known"].items() if v in want]
        if len(matching) >= 30 and random.random() < 0.7:
            return random.choice(matching)
        wrong = {int(k) for k, v in st["known"].items() if v not in want}
    for _ in range(200):
        mid = random.randint(1, st["max_id"])
        if mid not in gone and mid not in wrong:
            return mid
    return random.randint(1, st["max_id"])


# ---------------------------------------------------------------- panel

def panel_buttons() -> dict:
    """{button text: group}; buttons show only the group emoji to keep the panel one row."""
    return {group_label(g).split()[0]: g for g in search_ui.panel_groups()}


def keyboard_markup() -> str:
    buttons = list(panel_buttons())
    if not buttons:
        return json.dumps({"remove_keyboard": True})
    return json.dumps({"keyboard": [[{"text": b} for b in buttons]], "resize_keyboard": True,
                       "is_persistent": True}, ensure_ascii=False)


def panel_version():
    """Identity of the current panel; the legacy panel keeps its old number."""
    buttons = list(panel_buttons())
    if buttons == LEGACY_PANEL:
        return PANEL_VERSION
    return f"{PANEL_VERSION}:" + "".join(buttons)


def old_buttons() -> set:
    """Labels of earlier panels in every locale: pressing one only refreshes the panel."""
    labels = all_locale_texts("legacy.random_button")
    for group in config.ALL_GROUPS + (config.COMBINED,):
        labels |= all_locale_texts("group." + group)
    return labels - set(panel_buttons())


def mode_of(st: dict, user_id: int) -> str:
    stored = st.setdefault("modes", {}).get(str(user_id), search_ui.default_group())
    return search_ui.valid_group(stored)


# ---------------------------------------------------------------- actions

def send(chat_id: int, text: str, keyboard: bool = False):
    call("sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True,
                         "reply_markup": keyboard_markup() if keyboard else None})


def forward(st: dict, chat_id: int, mid: int):
    """Forward post ``mid``; return the message, or None when the post is deleted.
    A channel ban on forwarding propagates as ApiError."""
    try:
        msg = call("forwardMessage", {"chat_id": chat_id, "from_chat_id": st["channel_id"],
                                      "message_id": mid})
    except ApiError as error:
        text = error.description.lower()
        if "not found" in text or "message_id_invalid" in text or "message to forward" in text:
            mark_gone(st, mid)
            return None
        raise
    remember(st, mid, kind_of(msg))
    try:
        media.remember(MDB, mid, msg)
    except Exception as error:  # the file_id store must never break delivery
        log("media:", repr(error))
    return msg


# ---------------------------------------------------------------- folder mode delivery

SEND_BY_TYPE = {       # media.py type -> (method, field) to send a known file_id
    "photo": ("sendPhoto", "photo"), "animation": ("sendAnimation", "animation"),
    "video": ("sendVideo", "video"), "audio": ("sendAudio", "audio"), "voice": ("sendVoice", "voice"),
    "sticker": ("sendSticker", "sticker"), "document": ("sendDocument", "document"),
}
DOCUMENT = ("sendDocument", "document")


class TooLarge(Exception):
    """The file is over the Bot API upload limit."""


def upload_method(kind: str, path: Path, size: int) -> tuple:
    """(method, field) to upload a folder file of ``kind``."""
    if kind == "photo":
        return ("sendPhoto", "photo") if size <= MAX_PHOTO_UPLOAD else DOCUMENT
    if kind == "animation":
        return "sendAnimation", "animation"
    if kind == "video_file" and path.suffix.lower() == ".mp4":
        return "sendVideo", "video"
    if kind == "audio_file" and path.suffix.lower() in (".mp3", ".m4a"):
        return "sendAudio", "audio"
    return DOCUMENT


def send_file(chat_id: int, pid: int, caption: str = None, silent: bool = False, mdb=None):
    """Send folder post ``pid`` as a file; the message, or None when the file is gone.

    A known file_id is reused; otherwise the file is uploaded and the returned
    file_id is recorded. Raises TooLarge for files over the upload limit."""
    mdb = mdb if mdb is not None else MDB
    info = folder.posts_info([pid]).get(pid)
    if not info:
        return None
    kind, path, _ = info
    base = {"chat_id": chat_id, "caption": caption, "disable_notification": True if silent else None}
    known = media.lookup(mdb, [pid]).get(pid) if mdb is not None else None
    if known:
        method, field = SEND_BY_TYPE.get(known[0], DOCUMENT)
        try:
            return call(method, dict(base, **{field: known[1]}))
        except ApiError as error:
            if error.code != 400:
                raise
            log("stored file_id rejected, uploading again:", pid, error.description)
    try:
        size = path.stat().st_size
    except OSError:
        log("file is gone:", path)
        return None
    if size > MAX_UPLOAD:
        raise TooLarge(str(path))
    method, field = upload_method(kind, path, size)
    try:
        msg = call(method, base, timeout=UPLOAD_TIMEOUT, files={field: path})
    except ApiError as error:
        if error.code != 400 or method == DOCUMENT[0]:
            raise
        log(method, "refused", pid, error.description, "- sending as a document")
        msg = call(DOCUMENT[0], base, timeout=UPLOAD_TIMEOUT, files={DOCUMENT[1]: path})
    if mdb is not None:
        try:
            media.remember(mdb, pid, msg)
        except Exception as error:  # the file_id store must never break delivery
            log("media:", repr(error))
    return msg


def send_post(st: dict, chat_id: int, pid: int, number: int = None):
    """Folder mode's ``forward``: send the file captioned with its number and path."""
    rel = folder.display_path(pid)
    caption = f"{number}. {rel}" if number else rel
    try:
        return send_file(chat_id, pid, caption)
    except TooLarge:
        send(chat_id, t("file_too_large", path=rel))
        return None


def serve_folder(st: dict, chat_id: int) -> bool:
    """A random folder file (used when there is no index); True if one went out."""
    ids = folder.all_ids()
    for pid in random.sample(ids, min(MAX_TRIES, len(ids))):
        if send_post(st, chat_id, pid):
            return True
    send(chat_id, t("no_live_post"))
    return False


def serve(st: dict, chat_id: int, want=None) -> bool:
    """Forward a random post by number (used when there is no index); True if one went out."""
    if config.folder_mode():
        return serve_folder(st, chat_id)
    if not st["channel_id"] or not st["max_id"]:
        send(chat_id, t("channel_unknown"))
        return False
    for _ in range(MAX_TRIES):
        msg = forward(st, chat_id, pick(st, want))
        if msg is None:
            continue
        kind = kind_of(msg)
        if kind == "video_note" or (want and kind not in want):  # round videos are never sent
            try:
                call("deleteMessage", {"chat_id": chat_id, "message_id": msg["message_id"]})
            except ApiError:
                pass
            continue
        save_state(st)
        return True
    save_state(st)
    send(chat_id, t("too_many_gone"))
    return False


def learn_from_forward(st: dict, msg: dict) -> bool:
    """Bind the bot to the channel of a post the owner forwarded; True if it was one."""
    origin = msg.get("forward_origin") or {}
    if origin.get("type") != "channel":
        return False
    chat = origin.get("chat") or {}
    mid = origin.get("message_id") or 0
    if st["channel_id"] and st["channel_id"] != chat.get("id"):
        send(OWNER, t("other_channel", other=chat.get("title", ""), current=st["channel_title"]))
        return True
    st["channel_id"] = chat.get("id")
    st["channel_title"] = chat.get("title", "")
    st["channel_username"] = chat.get("username", "") or st.get("channel_username", "")
    st["max_id"] = max(st["max_id"], mid)
    remember(st, mid, kind_of(msg))
    save_state(st)
    send(OWNER, t("channel_learned", title=st["channel_title"], max_id=st["max_id"]), keyboard=True)
    return True


def is_member(st: dict, user_id: int) -> bool:
    """True when ``user_id`` may use the bot under CMS_ACCESS; the owner always may."""
    if user_id == OWNER:
        return True
    if config.ACCESS == "anyone":
        return True
    if config.ACCESS == "allowlist":
        return user_id in config.ALLOWED_USERS
    if not st["channel_id"]:
        return False
    cached = MEMBERS.get(user_id)
    if cached and time.time() - cached[0] < MEMBER_TTL:
        return cached[1]
    try:
        member = call("getChatMember", {"chat_id": st["channel_id"], "user_id": user_id}) or {}
        status = member.get("status", "")
        ok = status in ("creator", "administrator", "member") or \
            (status == "restricted" and bool(member.get("is_member")))
    except ApiError as error:
        log("getChatMember", user_id, error)
        ok = False
    MEMBERS[user_id] = (time.time(), ok)
    return ok


def not_member_text(st: dict, user_id: int = None) -> str:
    if config.ACCESS != "subscribers":
        return t("not_allowed", user_id=user_id or "?")
    if st.get("channel_username"):
        where = "@" + st["channel_username"]
    else:
        where = t("channel_quoted", title=st.get("channel_title", ""))
    return t("not_member", where=where)


def stats(st: dict) -> str:
    if config.folder_mode():
        return t("stats_folder", folder=st.get("folder") or config.FOLDER.name,
                 files=len(folder.all_ids()), file_ids=len(media.known_ids(MDB)) if MDB else 0)
    if not st["channel_id"]:
        return t("stats_no_channel")
    known = st["known"]
    return t("stats", title=st["channel_title"], channel_id=st["channel_id"], max_id=st["max_id"],
             known=len(known), media=sum(1 for v in known.values() if v in MEDIA),
             text=sum(1 for v in known.values() if v == "text"), gone=len(st["gone"]))


def may_add(st: dict, user_id: int) -> bool:
    """True when ``user_id`` may add memes to the folder by forwarding them."""
    if not config.folder_mode():
        return False
    if user_id == OWNER or user_id in config.CONTRIBUTORS:
        return True
    return config.CONTRIBUTORS_ALL and is_member(st, user_id)


def help_text(st: dict = None, user_id: int = None) -> str:
    text = t("help" if panel_buttons() else "help_no_panel", bot=ME)
    if st is not None and may_add(st, user_id):
        text += "\n\n" + t("help_add")
    return text


# ---------------------------------------------------------------- search by picture

def image_groups(mode: str) -> tuple:
    """(raw groups a picture query may return, group to show) for the user's mode."""
    pictures = [g for g in search_ui.PICTURE_GROUPS if g in config.GROUPS_ENABLED]
    if mode == config.COMBINED:
        return tuple(pictures or config.GROUPS_ENABLED), config.COMBINED
    if mode in search_ui.PICTURE_GROUPS:
        return (mode,), mode
    group = pictures[0] if pictures else mode
    return (group,), group


def fetch_photo(msg: dict) -> bytes:
    photo = max(msg["photo"], key=lambda item: item.get("file_size", 0))
    if photo.get("file_size", 0) > MAX_PHOTO_QUERY:
        raise ValueError("photo exceeds size limit")
    path = call("getFile", {"file_id": photo["file_id"]})["file_path"]
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", path) or ".." in path.split("/"):
        raise ValueError("invalid Telegram file path")
    return download(path, MAX_PHOTO_QUERY, timeout=5)


def photo_query(st: dict, msg: dict, chat_id: int, user_id: int):
    """Find pictures similar to a sent photo and show them as a result collection."""
    if search_ui.ensure() is None:
        send(chat_id, t("photo_search_unavailable"))
        return
    try:
        hits = search_ui.IX.search_image(fetch_photo(msg))
        wanted, group = image_groups(mode_of(st, user_id))
        gone = set(st["gone"])
        ids = [pid for pid, raw in hits if raw in wanted and pid not in gone][:search_ui.MAX_RESULTS]
        if not ids:
            send(chat_id, t("image_nothing" if panel_buttons() else "image_nothing_no_panel"))
            return
        search_ui.start_results(BOT, st, chat_id, t("image_query"), group, ids)
    except Exception as error:
        log("image search failed:", type(error).__name__)
        send(chat_id, t("image_failed"))


# ---------------------------------------------------------------- updates

def refresh_panel(st: dict, chat_id: int, user_id: int, text: str) -> bool:
    """Send the current panel to users who have an older one; True if ``text`` was an old button."""
    pressed_old = text in old_buttons()
    panels = st.setdefault("panels", {})
    previous = panels.get(str(user_id))
    current = panel_version()
    if previous == current and not pressed_old:
        return False
    panels[str(user_id)] = current
    save_state(st)
    if not text.startswith("/start"):
        if panel_buttons():
            groups = ", ".join(group_label(g) for g in search_ui.panel_groups())
            send(chat_id, t("new_panel", groups=groups, current=group_label(mode_of(st, user_id))),
                 keyboard=True)
        elif previous is not None or pressed_old:
            send(chat_id, t("panel_removed"), keyboard=True)
    return pressed_old


def handle_command(st: dict, chat_id: int, user_id: int, cmd: str, text: str):
    if cmd in ("/start", "/help"):
        send(chat_id, help_text(st, user_id), keyboard=True)
    elif cmd == "/stats":
        if user_id == OWNER:
            send(chat_id, stats(st))
    elif cmd == "/max":
        if user_id == OWNER:
            set_max(st, chat_id, text[4:])
    elif cmd in ("/random", "/r"):
        if not search_ui.random_post(BOT, st, chat_id, mode_of(st, user_id)):
            serve(st, chat_id)
    else:
        send(chat_id, help_text(st, user_id), keyboard=True)


def set_max(st: dict, chat_id: int, arg: str):
    number = parse_max(arg)
    if not number:
        send(chat_id, t("max_usage"))
        return
    st["max_id"] = number
    save_state(st)
    send(chat_id, t("max_set", n=number))


def select_group(st: dict, chat_id: int, user_id: int, group: str):
    st.setdefault("modes", {})[str(user_id)] = group
    save_state(st)
    send(chat_id, t("group_selected", group=group_label(group)), keyboard=True)


def describe_user(msg: dict) -> str:
    user = msg.get("from") or {}
    return "%s %s (%s)" % (user.get("id"), user.get("first_name", ""), user.get("username", "-"))


def handle_message(st: dict, msg: dict):
    user_id = (msg.get("from") or {}).get("id")
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    if chat.get("type") != "private" or user_id != chat_id:
        return  # private chats only
    if user_id == OWNER and not config.folder_mode() and learn_from_forward(st, msg):
        return
    if add.addable(msg) and may_add(st, user_id):
        log("request:", describe_user(msg), "add")
        add.save(BOT, chat_id, msg, MDB)
        return
    text = (msg.get("text") or "").strip()
    if not text and not msg.get("photo"):
        return
    if not is_member(st, user_id):
        log("not a subscriber:", describe_user(msg))
        send(chat_id, not_member_text(st, user_id))
        return
    if msg.get("photo"):
        photo_query(st, msg, chat_id, user_id)
        return
    if refresh_panel(st, chat_id, user_id, text):
        return
    buttons = panel_buttons()
    cmd = text.split()[0].lower().split("@")[0] if text.startswith("/") else ""
    log("request:", describe_user(msg), cmd or ("button" if text in buttons else "search"))
    if cmd:
        handle_command(st, chat_id, user_id, cmd, text)
    elif text in buttons:
        select_group(st, chat_id, user_id, buttons[text])
    else:
        search_ui.run(BOT, st, chat_id, text, mode_of(st, user_id))


def handle_callback(st: dict, cq: dict):
    user_id = (cq.get("from") or {}).get("id")
    if not is_member(st, user_id):
        try:
            call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": not_member_text(st, user_id)})
        except ApiError:
            pass
        return
    search_ui.on_callback(BOT, st, cq)


def handle_channel_post(st: dict, post: dict):
    """Track a new channel post and queue it in full for the nightly run."""
    chat = post.get("chat") or {}
    if st["channel_id"] and chat.get("id") != st["channel_id"]:
        return
    if not st["channel_id"]:
        st["channel_id"] = chat.get("id")
        st["channel_title"] = chat.get("title", "")
    if chat.get("username"):
        st["channel_username"] = chat["username"]
    mid = post.get("message_id", 0)
    st["max_id"] = max(st["max_id"], mid)
    remember(st, mid, kind_of(post))
    save_state(st)
    media.remember(MDB, mid, post)
    NEW_DIR.mkdir(parents=True, exist_ok=True)
    tmp = NEW_DIR / f"{mid}.json.tmp"
    tmp.write_text(json.dumps(post, ensure_ascii=False), encoding="utf-8")
    tmp.replace(NEW_DIR / f"{mid}.json")    # the nightly job never sees a half-written file


def dispatch(st: dict, update: dict):
    if "message" in update:
        handle_message(st, update["message"])
    elif "channel_post" in update:
        if not config.folder_mode():   # a folder instance has no channel
            handle_channel_post(st, update["channel_post"])
    elif "callback_query" in update:
        handle_callback(st, update["callback_query"])
    elif "inline_query" in update:
        inline.answer(BOT, st, update["inline_query"])


def latest_inline(updates: list) -> dict:
    """{user: update_id of their last inline query in the batch}.

    Inline queries arrive on every keystroke and each takes a couple of seconds;
    answering all of them builds a queue Telegram rejects as too old, so only the
    last query of each user in a batch is answered."""
    return {(u["inline_query"].get("from") or {}).get("id"): u["update_id"]
            for u in updates if "inline_query" in u}


def process(st: dict, updates: list) -> int:
    """Handle a batch of updates; return the next getUpdates offset (0 for an empty batch)."""
    latest = latest_inline(updates)
    offset = 0
    for update in updates:
        offset = update["update_id"] + 1
        if "inline_query" in update and \
                latest.get((update["inline_query"].get("from") or {}).get("id")) != update["update_id"]:
            continue
        try:
            dispatch(st, update)
        except ApiError as error:
            log("API error:", error)
            try:
                send(OWNER, t("api_error", error=error.description))
            except ApiError:
                pass
        except Exception as error:  # noqa: BLE001 - one bad update must not stop the bot
            log("update handling failed:", repr(error))
    return offset


# ---------------------------------------------------------------- main loop

def read_offset() -> int:
    try:
        return int(OFFSET_FILE.read_text().strip() or 0)
    except (OSError, ValueError):
        return 0


def poll(offset: int) -> list:
    try:
        return call("getUpdates", {"offset": offset, "timeout": POLL_TIMEOUT,
                                   "allowed_updates": json.dumps(UPDATES)},
                    timeout=POLL_TIMEOUT + 20) or []
    except ApiError as error:
        if error.code == 409:
            log("409: another instance polls with this token. Sleeping a minute.")
            time.sleep(60)
        else:
            log("getUpdates:", error)
            time.sleep(5)
        return []


def stop(*_):
    global RUNNING
    RUNNING = False


def main() -> int:
    global MDB, ME
    if not TOKEN or not OWNER:
        log("CMS_BOT_TOKEN or CMS_OWNER_ID is not set, exiting (78)")
        return 78
    ME = (call("getMe") or {}).get("username", "")
    log("started as @%s" % ME)
    st = load_state()
    if config.folder_mode():
        log("source: folder", config.FOLDER, "access:", config.ACCESS)
    elif st["channel_id"]:
        log("channel:", st["channel_title"], st["channel_id"], "max_id:", st["max_id"])
    search_ui.load(log)
    MDB = media.connect()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    offset = read_offset()
    while RUNNING:
        updates = poll(offset)
        if updates:
            offset = process(st, updates)
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            OFFSET_FILE.write_text(str(offset))
    log("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
