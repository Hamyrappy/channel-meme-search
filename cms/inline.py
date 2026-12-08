"""Inline mode: «@bot query» in any chat shows channel posts right above the input field.

In "separate" mode the query searches ``INLINE_GROUP`` (default: memes when enabled,
otherwise the default group); a group emoji or word at the start switches the group:
«🎨 cat» or «art cat» searches art. Only enabled groups can be chosen. In "combined"
mode every enabled group is searched and no prefix is needed.
An empty query lists the group's newest posts. Results come in pages of 20 (next_offset).

Only posts with a known file_id (``cms.media``) can be shown: until ``cms.fileids``
has walked the archive, inline sees only what the bot has forwarded or caught as a
new channel post (in folder mode: what it has uploaded). Only users allowed by
CMS_ACCESS (channel subscribers by default) get results; others get an empty answer
with a button leading to the bot's private chat.
"""
import json
import time

from cms import config, media, search_ui
from cms.strings import raw, t

PAGE = 20
CACHE_TTL = 300
CACHE_LIMIT = 500
INLINE_GROUP = config.setting("INLINE_GROUP", "meme")
_cache = {}            # query text -> (time, [(post id, group)])

RESULT_FIELDS = {      # media.py type -> (inline result type, file_id field, has title)
    "photo": ("photo", "photo_file_id", True),
    "animation": ("mpeg4_gif", "mpeg4_file_id", True),
    "sticker": ("sticker", "sticker_file_id", False),
    "video": ("video", "video_file_id", True),
    "voice": ("voice", "voice_file_id", True),
    "audio": ("audio", "audio_file_id", False),
    "document": ("document", "document_file_id", True),
}


def default_group() -> str:
    if config.SEARCH_MODE == "combined":
        return config.COMBINED
    return INLINE_GROUP if INLINE_GROUP in config.GROUPS_ENABLED else config.DEFAULT_GROUP


def prefixes() -> list:
    """[(prefix, group)] that switch the inline group; empty when there is nothing to switch."""
    if not search_ui.panel_groups():
        return []
    found = []
    for group in config.GROUPS_ENABLED:
        found.append((raw("group." + group).split()[0], group))
        found.append((raw("prefix." + group).lower(), group))
    return [(p, g) for p, g in found if p]


def parse(query: str) -> tuple:
    """(group, search text) of an inline query."""
    query = query.strip()
    low = query.lower()
    for prefix, group in prefixes():
        if low.startswith(prefix) and (len(query) == len(prefix) or not query[len(prefix)].isalnum()):
            return group, query[len(prefix):].strip(" :,")
    return default_group(), query


def hits(text: str) -> list:
    """Cached search: Telegram sends a query per keystroke and repeats them."""
    now = time.time()
    got = _cache.get(text)
    if got and now - got[0] < CACHE_TTL:
        return got[1]
    found = search_ui.IX.search(text)
    _cache[text] = (now, found)
    if len(_cache) > CACHE_LIMIT:
        for key in sorted(_cache, key=lambda k: _cache[k][0])[:CACHE_LIMIT // 2]:
            del _cache[key]
    return found


def result(pid: int, kind: str, file_id: str) -> dict:
    """One InlineQueryResultCached* object."""
    result_type, field, has_title = RESULT_FIELDS.get(kind, RESULT_FIELDS["document"])
    item = {"id": str(pid), "type": result_type, field: file_id}
    if has_title:
        item["title"] = (search_ui.IX.brief(pid) or t("inline_untitled")).replace("\n", " ")[:60]
    return item


def candidate_ids(st: dict, group: str, text: str) -> list:
    gone = set(st["gone"])
    if text:
        return [p for p, g in hits(text) if search_ui.in_view(g, group) and p not in gone]
    return sorted((p for p in search_ui.group_ids(group) if p not in gone), reverse=True)


def page_of(db, ids: list, start: int) -> tuple:
    """Up to PAGE results with known file_ids from ``start``, and the next offset."""
    results, pos = [], start
    while pos < len(ids) and len(results) < PAGE:
        chunk = ids[pos:pos + PAGE * 2]
        known = media.lookup(db, chunk)
        for pid in chunk:
            pos += 1
            if pid in known:
                results.append(result(pid, *known[pid]))
                if len(results) == PAGE:
                    break
    return results, (str(pos) if pos < len(ids) else "")


def refuse(bot, base: dict):
    if search_ui.IX is None:
        text = t("inline_unavailable")
    else:
        text = t("inline_members_only" if config.ACCESS == "subscribers" else "inline_not_allowed")
    bot.call("answerInlineQuery", dict(base, results="[]", cache_time=60, button=json.dumps(
        {"text": text, "start_parameter": "inline"}, ensure_ascii=False)))


def answer(bot, st: dict, iq: dict):
    user_id = (iq.get("from") or {}).get("id")
    base = {"inline_query_id": iq["id"], "is_personal": True}
    if search_ui.ensure() is None or not bot.is_member(st, user_id):
        refuse(bot, base)
        return
    group, text = parse(iq.get("query") or "")
    offset = iq.get("offset") or "0"
    start = int(offset) if offset.isdigit() else 0
    if search_ui.content_protected(bot, st):
        bot.call("answerInlineQuery", dict(base, results="[]", cache_time=60))
        return
    results, next_offset = page_of(bot.MDB, candidate_ids(st, group, text), start)
    bot.call("answerInlineQuery", dict(base, results=json.dumps(results, ensure_ascii=False),
                                       cache_time=30, next_offset=next_offset))
    bot.log("inline:", user_id, group, "with query" if text else "without query", len(results))
