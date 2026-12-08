"""Instance location, settings and content groups shared by every module.

One code checkout serves any number of bots. Each bot is an instance directory
(``CMS_HOME``, default: the current directory) holding ``.env``, ``archive/``,
``index/``, ``state/`` and ``work/``. All settings are environment variables with
the ``CMS_`` prefix; ``<CMS_HOME>/.env`` is read for any that are not already set.
"""
import os
from pathlib import Path

CODE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("CMS_HOME") or os.getcwd()).resolve()


def load_env(path: Path = None) -> None:
    """Read KEY=VALUE lines from the instance .env without overriding the environment."""
    env = path or ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env()


def setting(name: str, default: str = "") -> str:
    """Return CMS_<name> from the environment, falling back to ``default``."""
    return os.environ.get("CMS_" + name, default).strip()


def _list(name: str, default: str) -> list:
    return [item.strip() for item in setting(name, default).split(",") if item.strip()]


DB = ROOT / (setting("DB") or "index/channel.db")
STATE_DIR = ROOT / "state"
WORK = ROOT / "work"
INDEX_DIR = DB.parent

BOT_TOKEN = setting("BOT_TOKEN")
OWNER_ID = int(setting("OWNER_ID", "0") or 0)
OPENROUTER_URL = setting("OPENROUTER_URL", "https://openrouter.ai/api/v1")
LOCALE = setting("LOCALE", "en")

# One English phrase about the channel, used in the describer prompt.
CHANNEL_ABOUT = setting("CHANNEL_ABOUT", "a Telegram channel of saved memes")
# Language the describer writes descriptions and tags in (users search in it).
DESCRIBE_LANGUAGE = setting("DESCRIBE_LANGUAGE") or {"ru": "Russian"}.get(LOCALE, "English")

# Chosen 2026-12-08 on 15 memes: Sonnet-level descriptions at about 1/12 of the price.
DESCRIBE_MODEL = setting("DESCRIBE_MODEL") or "anthropic/claude-haiku-5.5"
EMBED_MODEL = setting("EMBED_MODEL", "qwen/qwen3-embedding-8b")
# Empty disables image vectors: no search by picture and no description check.
VISUAL_MODEL = setting("VISUAL_MODEL", "voyageai/voyage-multimodal-3.5")
# Empty disables transcription. Any service compatible with agent-commons stt-server.
STT_URL = setting("STT_URL")


# Where the posts come from: a Telegram channel (an export plus new channel posts)
# or a folder of meme files inside CMS_HOME (posts.file is stored relative to it).
SOURCES = ("channel", "folder")
SOURCE = setting("SOURCE", "channel").lower()
if SOURCE not in SOURCES:
    raise ValueError(f"CMS_SOURCE must be one of {', '.join(SOURCES)}, not {SOURCE!r}")
FOLDER = (ROOT / (setting("FOLDER") or "folder")).resolve()

# Who may use the bot besides the owner: channel subscribers, the owner plus
# CMS_ALLOWED_USERS, or anyone who finds the bot.
ACCESS_MODES = ("subscribers", "allowlist", "anyone")
ACCESS = setting("ACCESS", "subscribers" if SOURCE == "channel" else "allowlist").lower()
if ACCESS not in ACCESS_MODES:
    raise ValueError(f"CMS_ACCESS must be one of {', '.join(ACCESS_MODES)}, not {ACCESS!r}")
if ACCESS == "subscribers" and SOURCE != "channel":
    raise ValueError("CMS_ACCESS=subscribers needs CMS_SOURCE=channel; use allowlist or anyone")


def parse_users(value: str, name: str = "CMS_ALLOWED_USERS") -> frozenset:
    """Numeric Telegram ids from a comma-separated list."""
    users = set()
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        if not item.lstrip("-").isdigit():
            raise ValueError(f"{name} must hold numeric Telegram ids, not {item!r}")
        users.add(int(item))
    return frozenset(users)


ALLOWED_USERS = parse_users(setting("ALLOWED_USERS"))

# Folder mode: who may add memes by forwarding them to the bot. "owner" (default),
# "users" (everyone who may use the bot) or numeric ids added to the owner.
_CONTRIBUTORS = setting("CONTRIBUTORS", "owner").lower()
CONTRIBUTORS_ALL = _CONTRIBUTORS == "users"
CONTRIBUTORS = (frozenset() if _CONTRIBUTORS in ("owner", "users")
                else parse_users(_CONTRIBUTORS, "CMS_CONTRIBUTORS"))
# Subfolder of the folder that forwarded memes are saved into ("" for the folder itself).
ADD_DIR = setting("ADD_DIR", "added")


def folder_mode() -> bool:
    return SOURCE == "folder"


def api_key() -> str:
    key = setting("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("CMS_OPENROUTER_API_KEY is not set")
    return key


# Content groups. Each enabled group gets a button; "separate" search never mixes
# groups, "combined" searches every enabled group at once.
ALL_GROUPS = ("meme", "art", "video", "audio", "text")
GROUPS_ENABLED = [g for g in _list("GROUPS", "meme") if g in ALL_GROUPS] or ["meme"]
SEARCH_MODE = setting("SEARCH_MODE", "separate")
if SEARCH_MODE not in ("separate", "combined"):
    SEARCH_MODE = "separate"
DEFAULT_GROUP = setting("DEFAULT_GROUP", GROUPS_ENABLED[0])
if DEFAULT_GROUP not in GROUPS_ENABLED:
    DEFAULT_GROUP = GROUPS_ENABLED[0]
COMBINED = "all"          # pseudo-group used when SEARCH_MODE is "combined"
HIDDEN = "round"          # round video messages: indexed, never returned
TEXT_PICTURE = ("meme", "screenshot", "diagram")


def group_of(kind: str, descr: dict = None) -> str:
    """Map a post to its content group; the visual role, not the medium, splits memes from art."""
    if kind == "video_message":
        return HIDDEN
    if kind in ("video_file", "animation"):
        return "video"
    if kind in ("voice_message", "audio_file"):
        return "audio"
    if kind in ("text", "file"):
        return "text"
    d = descr or {}
    role = d.get("content_role")
    if role == "artwork":
        return "art"
    if role in ("meme", "information") or d.get("type") in TEXT_PICTURE:
        return "meme"
    return "art"


def visible_group(group: str) -> str:
    """Group a user can see the post under, or None when it is hidden or disabled."""
    if group == HIDDEN or group not in GROUPS_ENABLED:
        return None
    return COMBINED if SEARCH_MODE == "combined" else group


def still_image(path: Path, post_id: int):
    """Give extensionless Telegram photos a readable filename for the vision model."""
    if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return path
    if path.suffix.lower() != ".bin":
        return None
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(path) as image:
            suffix = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}.get(image.format)
    except (OSError, UnidentifiedImageError):
        return None
    if not suffix:
        return None
    directory = WORK / "frames"
    directory.mkdir(exist_ok=True, parents=True)
    alias = directory / f"{post_id}_original{suffix}"
    if not alias.is_symlink():
        alias.symlink_to(path)
    return alias
