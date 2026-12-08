"""Every user-facing text of the bot, one dictionary per locale.

The active locale is ``config.LOCALE`` (default "en"); a key missing from it falls
back to English. Any string can be overridden without touching code through an
optional ``<CMS_HOME>/strings.json``, either flat::

    {"help": "My own help text", "group.meme": "😂 Memes"}

which applies to the active locale, or per locale::

    {"en": {"help": "..."}, "ru": {"help": "..."}}

Texts are ``str.format`` templates: ``t("max_set", n=5)``.
"""
import json
import logging

from cms import config

STRINGS_FILE = config.ROOT / "strings.json"
DEFAULT_LOCALE = "en"

STRINGS = {
    "en": {
        # Content groups: the first word (the emoji) is the panel button.
        "group.art": "🎨 Art",
        "group.meme": "💬 Memes",
        "group.video": "🎬 Video",
        "group.audio": "🎙 Audio",
        "group.text": "📝 Texts",
        "group.all": "🔎 Everything",
        # Button of a panel from an earlier version; still recognised when pressed.
        "legacy.random_button": "🎲 Random",
        # Inline mode: words that switch the group when they start the query.
        "prefix.art": "art",
        "prefix.meme": "meme",
        "prefix.video": "video",
        "prefix.audio": "audio",
        "prefix.text": "text",

        "help": ("Pick «🎨 Art» or «💬 Memes» and type what you are looking for, for example "
                 "«cat in a spacesuit» or a phrase from a screenshot. I will send up to 10 pictures "
                 "as one album with links to the originals. «More ▶» opens the next batch, "
                 "«List» lets you pick a single post.\n\n"
                 "Send a photo to find similar pictures. A downscaled copy of it is sent to "
                 "Voyage through OpenRouter for the search.\n"
                 "/random — a random batch from the selected group.\n\n"
                 "For video, audio and texts press the matching button. "
                 "In any chat type @{bot} and a query to search memes, or put 🎨 before the query "
                 "to search art."),
        "help_no_panel": ("Type what you are looking for, for example «cat in a spacesuit» or a phrase "
                          "from a screenshot. Pictures come as albums of up to 10 with links to the "
                          "originals. «More ▶» opens the next batch, «List» lets you pick a single post.\n\n"
                          "Send a photo to find similar pictures. A downscaled copy of it is sent to "
                          "Voyage through OpenRouter for the search.\n"
                          "/random — a random batch.\n\n"
                          "In any chat type @{bot} and a query to search right from the input field."),
        "new_panel": ("There is a new panel below: {groups}. A button selects where to search; "
                      "now it is {current}."),
        "panel_removed": "The group panel is gone: every query now searches the whole channel.",
        "group_selected": "Searching only here: {group}. Type a query.",

        "search_unavailable": "Search is not working right now, try again later.",
        "photo_search_unavailable": "Search is unavailable right now, try again later.",
        "nothing_in_group": "Found nothing in {group}.",
        "found_elsewhere": " Other groups have results: {elsewhere}. Switch with a button below.",
        "elsewhere_item": "{group} — {count}",
        "try_other_words": " Try other words.",
        "nothing_found": "Found nothing. Try other words.",
        "session_expired": "This search has expired, type the query again.",
        "callback_expired": "This search has expired. Type the query again.",
        "no_more": "Nothing more for this query.",
        "random_label": "Random batch",
        "query_label": "«{query}»",
        "page_footer": "{start}–{stop} of {total} · {group} · {label}",
        "list_header": "{group} · «{query}», {start}–{stop} of {total}:",
        "more_button": "More ▶",
        "list_button": "List",
        "no_live_post": "Could not find a live post, try again.",

        "image_query": "By picture",
        "image_nothing": "No similar pictures in the selected group. Try switching between art and memes.",
        "image_nothing_no_panel": "No similar pictures found.",
        "image_failed": "Could not find similar pictures. Try again a bit later.",

        "inline_untitled": "Post",
        "inline_members_only": "Only for channel subscribers",
        "inline_not_allowed": "Only for allowed users",
        "inline_unavailable": "Search is not working right now",

        "not_member": "This bot is for subscribers of the channel {where}. Subscribe and write again.",
        "channel_quoted": "«{title}»",
        "channel_unknown": ("I do not know the channel yet. Forward me any recent post from it: "
                            "from the forward I will take both the channel and the number of its last post."),
        "too_many_gone": ("Forty attempts in a row hit deleted posts. Check /stats: "
                          "the number of the last post may be wrong."),
        "other_channel": ("This is a forward from another channel («{other}»). I am bound to «{current}». "
                          "To change the channel, delete state/state.json."),
        "channel_learned": "Saved: channel «{title}», last known post No. {max_id}.",
        "stats_no_channel": "No channel set. Forward me a post from it.",
        "stats": ("Channel: {title} ({channel_id})\n"
                  "Last known post: No. {max_id}\n"
                  "Posts seen: {known} (pictures and videos {media}, text {text}), "
                  "deleted numbers: {gone}"),
        "max_usage": "Give me a post link or a number: /max 12345",
        "max_set": "The upper bound is now No. {n}.",
        "api_error": "Failed: {error}",

        # Folder mode (CMS_SOURCE=folder).
        "not_allowed": "This bot is private. Ask its owner to add your Telegram id: {user_id}.",
        "file_too_large": "{path} is larger than 50 MB, Telegram does not let bots send it.",
        "stats_folder": ("Folder: {folder}\nIndexed files: {files}\n"
                         "Files already on Telegram (file_id known): {file_ids}"),
        "help_add": ("To add a meme, forward it to me: a picture, GIF, video or audio up to 20 MB. "
                     "I save it to the folder and react with 👌; it becomes searchable after the "
                     "nightly run."),
        "added": "Saved: {path}. It becomes searchable after the nightly run.",
        "add_duplicate": "This file is already in the folder: {path}",
        "add_too_large": "The file is larger than 20 MB, bots cannot download it. Put it into the folder by hand.",
        "add_unsupported": "I save pictures, GIFs, videos and audio only.",
        "add_failed": "Could not save the file: {error}",
    },
    "ru": {
        "group.art": "🎨 Арты",
        "group.meme": "💬 Мемы",
        "group.video": "🎬 Видео",
        "group.audio": "🎙 Аудио",
        "group.text": "📝 Тексты",
        "group.all": "🔎 Всё",
        "legacy.random_button": "🎲 Случайный",
        "prefix.art": "арт",
        "prefix.meme": "мем",
        "prefix.video": "видео",
        "prefix.audio": "аудио",
        "prefix.text": "текст",

        "help": ("Выбери «🎨 Арты» или «💬 Мемы» и напиши, что ищешь. Например, «кот в скафандре» "
                 "или фразу со скриншота. Пришлю до 10 картинок одним альбомом со ссылками на оригиналы. "
                 "«Ещё ▶» откроет следующую подборку, «Список» позволит выбрать один пост.\n\n"
                 "Пришли фото, чтобы найти похожие картинки. Для поиска его уменьшенная копия "
                 "передаётся в Voyage через OpenRouter.\n"
                 "/random — случайная подборка из выбранной группы.\n\n"
                 "Для видео, аудио и текстов выбери соответствующую кнопку. "
                 "В любом чате напиши @{bot} и запрос для мемов или добавь 🎨 перед запросом для артов."),
        "help_no_panel": ("Напиши, что ищешь. Например, «кот в скафандре» или фразу со скриншота. "
                          "Картинки приходят альбомами до 10 штук со ссылками на оригиналы. "
                          "«Ещё ▶» откроет следующую подборку, «Список» позволит выбрать один пост.\n\n"
                          "Пришли фото, чтобы найти похожие картинки. Для поиска его уменьшенная копия "
                          "передаётся в Voyage через OpenRouter.\n"
                          "/random — случайная подборка.\n\n"
                          "В любом чате напиши @{bot} и запрос, чтобы искать прямо из поля ввода."),
        "new_panel": "Внизу новая панель: {groups}. Кнопка выбирает, где искать; сейчас — {current}.",
        "panel_removed": "Панели групп больше нет: каждый запрос ищет по всему каналу.",
        "group_selected": "Ищу только здесь: {group}. Напиши запрос.",

        "search_unavailable": "Поиск сейчас не работает, попробуй позже.",
        "photo_search_unavailable": "Поиск сейчас недоступен, попробуй позже.",
        "nothing_in_group": "В группе {group} ничего не нашёл.",
        "found_elsewhere": " Есть в других: {elsewhere}. Переключись кнопкой внизу.",
        "elsewhere_item": "{group} — {count}",
        "try_other_words": " Попробуй другими словами.",
        "nothing_found": "Ничего не нашёл. Попробуй другими словами.",
        "session_expired": "Этот поиск устарел, напиши запрос заново.",
        "callback_expired": "Этот поиск устарел. Напиши запрос заново.",
        "no_more": "Больше ничего по этому запросу.",
        "random_label": "Случайная подборка",
        "query_label": "«{query}»",
        "page_footer": "{start}–{stop} из {total} · {group} · {label}",
        "list_header": "{group} · «{query}», {start}–{stop} из {total}:",
        "more_button": "Ещё ▶",
        "list_button": "Список",
        "no_live_post": "Не нашёл живого поста, попробуй ещё раз.",

        "image_query": "По картинке",
        "image_nothing": "Похожих картинок в выбранной группе не нашёл. Попробуй переключить арты и мемы.",
        "image_nothing_no_panel": "Похожих картинок не нашёл.",
        "image_failed": "Не удалось найти похожие картинки. Попробуй ещё раз чуть позже.",

        "inline_untitled": "Пост",
        "inline_members_only": "Только для подписчиков канала",
        "inline_not_allowed": "Только для тех, кому разрешено",
        "inline_unavailable": "Поиск сейчас не работает",

        "not_member": "Этот бот для подписчиков канала {where}. Подпишись и напиши снова.",
        "channel_quoted": "«{title}»",
        "channel_unknown": ("Я ещё не знаю канал. Перешли мне любой свежий пост из него — "
                            "из пересылки возьму и канал, и номер последнего поста."),
        "too_many_gone": ("Сорок попыток подряд попали в удалённые посты. Проверь /stats: "
                          "может, номер последнего поста задан неверно."),
        "other_channel": ("Это пересылка из другого канала («{other}»). Я привязан к «{current}». "
                          "Чтобы сменить канал, удали state/state.json."),
        "channel_learned": "Запомнил: канал «{title}», последний известный пост № {max_id}.",
        "stats_no_channel": "Канал не задан. Перешли мне пост из него.",
        "stats": ("Канал: {title} ({channel_id})\n"
                  "Последний известный пост: № {max_id}\n"
                  "Уже видел постов: {known} (картинок и видео {media}, текстовых {text}), "
                  "удалённых номеров: {gone}"),
        "max_usage": "Дай ссылку на пост или число: /max 12345",
        "max_set": "Верхняя граница теперь № {n}.",
        "api_error": "Не вышло: {error}",

        "not_allowed": "Это закрытый бот. Попроси владельца добавить твой Telegram id: {user_id}.",
        "file_too_large": "{path} больше 50 МБ, Telegram не даёт ботам его отправить.",
        "stats_folder": ("Папка: {folder}\nФайлов в индексе: {files}\n"
                         "Уже загружено в Telegram (известен file_id): {file_ids}"),
        "help_add": ("Чтобы добавить мем, перешли его мне: картинку, GIF, видео или аудио до 20 МБ. "
                     "Я сохраню его в папку и поставлю 👌, искаться он начнёт после ночной обработки."),
        "added": "Сохранил: {path}. Искаться начнёт после ночной обработки.",
        "add_duplicate": "Этот файл уже есть в папке: {path}",
        "add_too_large": "Файл больше 20 МБ, боты не могут его скачать. Положи его в папку вручную.",
        "add_unsupported": "Сохраняю только картинки, GIF, видео и аудио.",
        "add_failed": "Не получилось сохранить файл: {error}",
    },
}


def _read_overrides(path) -> dict:
    """Return {locale: {key: text}} from the override file, or {} when there is none."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        logging.warning("Ignoring unreadable %s: %s", path, error)
        return {}
    if not isinstance(data, dict):
        return {}
    if data and all(isinstance(value, dict) for value in data.values()):
        return {locale: {k: str(v) for k, v in texts.items()} for locale, texts in data.items()}
    return {locale_name(): {k: str(v) for k, v in data.items() if not isinstance(v, dict)}}


def locale_name() -> str:
    return config.LOCALE if config.LOCALE in STRINGS else DEFAULT_LOCALE


_overrides = None


def reload(path=None) -> None:
    """(Re)read the override file; tests and long-running processes may call it."""
    global _overrides
    _overrides = _read_overrides(path or STRINGS_FILE)


def raw(key: str, locale: str = None) -> str:
    """The unformatted template for ``key``: override, then locale, then English, then the key."""
    if _overrides is None:
        reload()
    locale = locale or locale_name()
    for table in (_overrides.get(locale, {}), STRINGS.get(locale, {}), STRINGS[DEFAULT_LOCALE]):
        if key in table:
            return table[key]
    return key


def t(key: str, **kwargs) -> str:
    """Translated text for ``key`` with ``kwargs`` substituted."""
    text = raw(key)
    if not kwargs:
        return text
    try:
        return text.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return text


def group_label(group: str) -> str:
    """Display name of a content group (or of the combined pseudo-group)."""
    return t("group." + group)


def all_locale_texts(key: str) -> set:
    """Every known text of ``key`` across locales and overrides, for recognising old buttons."""
    if _overrides is None:
        reload()
    found = {table[key] for table in STRINGS.values() if key in table}
    found |= {table[key] for table in _overrides.values() if key in table}
    return found
