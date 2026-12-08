# Installing channel-meme-search for a human

You are a coding agent setting up this bot for a person: its owner. At the end they have a Telegram bot that searches their memes by words, by picture and inline, running in Docker on their server and updating itself every night. The memes come either from their Telegram channel or from a plain folder of files (no channel needed).

Ground rules:

- **Money.** Describing the archive is the only large expense. Run nothing that calls OpenRouter's paid endpoints (`describe`, `verify`, `build`, `search`, `nightly`) before the human has seen the `estimate` and said yes to the number. `estimate` itself only reads the public price list and is free.
- **One question at a time** during the interview. Explain each choice in a sentence and suggest the default.
- **Secrets.** The bot token and the OpenRouter key go into `.env` only. Do not paste them into chats, commits or logs.
- All commands below run on the server, in the repository directory (the one with `docker-compose.yml`). Inside the container the instance directory is `/data`, which is `./data` on the host. Pipeline commands have the form `docker compose run --rm bot python -m cms <command>`, as listed by `python -m cms --help`.

## Setup interview

Before configuring anything, ask the human these questions. Ask them one at a time, and skip the ones that do not apply. Write each answer into `.env`, using the setting named. At the end, show the human the resulting settings block.

1. **Where are the memes: a Telegram channel, or a folder of files?** → `CMS_SOURCE`:
   - `channel` (default): the bot indexes an export of the channel, forwards posts from it, picks up new posts by itself, and only channel subscribers may use it.
   - `folder`: the memes are files on disk (pictures, GIFs, videos, audio, in any subfolders). The bot indexes the folder, sends the files themselves, and picks up added, changed and removed files every night. No channel, no channel admin rights, no Telegram Desktop export. File names become searchable text, so `cat_on_keyboard.jpg` is found by «cat on keyboard». The folder goes to `data/folder` (setting `CMS_FOLDER`, default `folder`; it must be inside `data/`).

2. **Only for a folder: who may use the bot?** → `CMS_ACCESS`:
   - `allowlist` (default for a folder): the owner plus the numeric Telegram ids in `CMS_ALLOWED_USERS`, comma-separated (e.g. `CMS_ALLOWED_USERS=123456789,987654321`). A person who is not on the list and writes to the bot is told their id, so they can send it to the owner.
   - `anyone`: everybody who finds the bot. Each search spends a tiny amount on query embeddings.

   The owner may always use the bot. (In channel mode the default `subscribers` checks channel membership; `allowlist` and `anyone` work there too.)

   In the same answer: **who may add memes by forwarding them to the bot?** → `CMS_CONTRIBUTORS`: `owner` (default), `users` (everyone who may use the bot) or numeric ids besides the owner. A forwarded picture, GIF, video or audio up to 20 MB is saved into `data/folder/added/` (`CMS_ADD_DIR`), named by the date and its caption, and indexed the next night. A photo sent directly, not forwarded, stays a search by picture.

3. **What do you post to the channel (or keep in the folder)?** Memes only, or also art, videos, voice messages and audio, text posts? → `CMS_GROUPS`, comma-separated:

   | They post | Group |
   |---|---|
   | memes, reaction pictures, screenshots | `meme` |
   | art, illustrations, photos for their own sake | `art` |
   | videos and GIFs | `video` |
   | voice messages and audio files | `audio` |
   | text posts and documents | `text` |

   Example: `CMS_GROUPS=meme,art,video`. Pictures are split between `meme` and `art` by the describing model, from what each picture is, so the human does not sort anything. Round video messages (circles) are skipped: they are neither described, transcribed nor shown. In the same answer, get one English phrase about the channel for the describer's prompt → `CMS_CHANNEL_ABOUT` (default `a Telegram channel of saved memes`; e.g. `a Telegram channel of memes and digital art`, or `a folder of saved memes`). In a folder, text posts do not exist and every audio file counts as `audio`.

4. **Only if more than one group: should each kind be searched on its own, or all together?** For example, art and memes apart or together. → `CMS_SEARCH_MODE`:
   - `separate` (default): a row of group buttons under the input field. A query searches only the group of the pressed button, and groups never mix. A picture sent to the bot is matched against memes or art, whichever button is pressed. Then ask **which group should open first** → `CMS_DEFAULT_GROUP`, and **which one `@bot words` should search in other chats** → `CMS_INLINE_GROUP` (default `meme`). Inline queries can switch group with a prefix such as `art cat` or `🎨 cat`.
   - `combined`: no buttons, and every query searches all enabled groups at once. `CMS_DEFAULT_GROUP` and `CMS_INLINE_GROUP` are then ignored.

5. **Only if `audio` is enabled: should voice messages and audio be searchable by what is said in them?** That needs a speech-to-text HTTP service compatible with agent-commons `packages/stt-server`. The contract is `POST` of the raw audio bytes, answered by JSON with a `"text"` string, and `"ok": false` or a non-2xx status on error. → `CMS_STT_URL`, e.g. `http://host.docker.internal:8765/transcribe` for a service on the same server (see step 12). If the answer is no, leave it empty: voice and audio posts are then found by their captions only.

6. **Do you want to find posts by sending the bot a picture?** → `CMS_VISUAL_MODEL`. Yes (recommended): keep the default `voyageai/voyage-multimodal-3.5`. The same model also checks that each description belongs to its picture (`verify`), for about $0.0001 per picture. No: set `CMS_VISUAL_MODEL=` (empty). This turns off picture search and the description check.

7. **Which language should the bot speak?** → `CMS_LOCALE`: `en` (default) or `ru`. For any other language, the bot's texts can be overridden in `data/strings.json` (format in `cms/strings.py`).

8. **Which language will you type search queries in?** → `CMS_DESCRIBE_LANGUAGE`: the English name of the language, e.g. `Russian` or `English`. If unset it follows `CMS_LOCALE` (`ru` → Russian, anything else → English). Descriptions and tags are written in it, plus a few English tags. Word matching stems Russian and English only; other languages still work through semantic search, but less forgivingly. Settle this before the full `describe`, because changing it later means describing everything again.

9. **What is your budget, and how much do you care about description quality?** → `CMS_DESCRIBE_MODEL`:
   - `anthropic/claude-haiku-5.5` (default): about $0.0006 per picture, $0.60 per 1000 memes. Chosen on 15 real memes as Sonnet-level descriptions at about a twelfth of the price.
   - `anthropic/claude-sonnet-5`: best quality, about $0.0071 per picture, $7.10 per 1000.

   A video costs about three pictures (three frames are sent). The exact price for their archive comes from `estimate` in step 7, before anything is spent.

10. *(Optional)* **Your time zone, and when the nightly update should run** → `TZ` (e.g. `Europe/Moscow`, default `UTC`) and `CMS_NIGHTLY_AT` (`HH:MM`, default `03:10`).

## Step by step

For a folder (`CMS_SOURCE=folder`), follow the same steps with these changes: skip steps 3 and 4 (no channel admin, no export), do step 5 as **5F** below, and use the folder variants given in steps 7, 8, 9, 14, 15 and 16.

### 1. Server and repository

The server needs Docker with the compose plugin (`docker compose version` must work). No GPU is needed; 1 GB of RAM and enough disk for the export are enough.

```sh
git clone https://github.com/Hamyrappy/channel-meme-search channel-meme-search
cd channel-meme-search
mkdir -p data/archive
id -u; id -g
```

Then copy the settings template right away, before any `docker compose` command (compose reads `.env` even to build; you fill it in step 6, after the interview):

```sh
cp .env.example .env
chmod 600 .env
```

Create `data/` yourself, as the user who will own it, before the first `docker compose` command. Otherwise Docker creates it as root and the container cannot write to it. The container runs as uid:gid 1000:1000. If `id -u` / `id -g` print something else, put `APP_UID=<uid>` and `APP_GID=<gid>` into `.env` in step 6, before building.

### 2. Bot token and owner id

1. The human opens [@BotFather](https://t.me/BotFather), sends `/newbot`, and picks a name and a username. BotFather replies with a token → `CMS_BOT_TOKEN`.
2. The human opens the new bot and presses **Start** (or sends `/start`). This is required: the bot can only write to people who started it, and `cms.fileids` and error reports go to the owner.
3. Read the owner's numeric id while nothing else polls the bot:

   ```sh
   curl -s "https://api.telegram.org/bot<TOKEN>/getUpdates"
   ```

   Take `result[].message.from.id` → `CMS_OWNER_ID`. If `result` is empty, have the human send the bot another message and repeat. If the human already knows their numeric Telegram id, use it and skip the `curl`; they still must press **Start**.

### 3. Make the bot a channel admin

In the channel: **Channel info → Administrators → Add Admin → (the bot's username) → Save**. Default rights are enough. Being an admin lets the bot see new posts, check whether a user is a subscriber, and forward posts. If the channel has **Restrict saving content** (protected content) turned on, the bot cannot forward posts; the human must turn it off.

### 4. Export the channel (the human does this)

This has to be **Telegram Desktop** on a computer; the mobile apps cannot export. Open the channel, then **⋮ → Export chat history**:

- tick the media for the enabled groups: **Photos** (meme, art), **Stickers** if they post stickers, **Videos** and **GIFs** (video), **Voice messages** and **Files** (audio; audio files are exported as files), **Files** for documents (text). Text is always exported. Round **Video messages** are not needed;
- **Size limit**: move the slider to the maximum, otherwise large files are left out;
- **Format: Machine-readable JSON**;
- export, and wait until it finishes. The result is a folder like `ChatExport_2026-12-08/` holding `result.json` and media subfolders.

### 5. Copy the export to the server

The export must sit **inside** `data/`, because the database stores file paths relative to it. Keep the folder structure as it is:

```sh
# from the human's computer
rsync -a --info=progress2 ChatExport_2026-12-08/ user@server:channel-meme-search/data/archive/export/
```

If the human gives you an archive instead (for example `ChatExport_2026-12-08.tgz` or `.zip`), unpack it so that `result.json` lands directly in `data/archive/export/`:

```sh
mkdir -p data/archive/export
tar xzf ChatExport_2026-12-08.tgz -C data/archive/export --strip-components=1   # .zip: unzip, then move the folder contents
```

On the server, `data/archive/export/result.json` must exist. Inside the container this is `/data/archive/export`.

### 5F. Folder mode: copy the folder to the server

Copy the human's meme folder to `data/folder` (subfolders are fine; hidden files and unsupported types are skipped):

```sh
# from the human's computer
rsync -a --info=progress2 Memes/ user@server:channel-meme-search/data/folder/
```

Supported: `jpg jpeg png webp` (pictures), `gif` (animations), `mp4 webm mov mkv` (videos), `mp3 m4a ogg oga opus wav flac` (audio). Inside the container the folder is `/data/folder`. Files over 50 MB are indexed but cannot be sent by the bot (Telegram's upload limit); pictures over 10 MB are sent as documents.

### 6. Fill `.env`

`.env` already exists from step 1. Fill in `CMS_BOT_TOKEN`, `CMS_OWNER_ID`, `CMS_OPENROUTER_API_KEY` and the interview answers. Help the human create the OpenRouter key at https://openrouter.ai/settings/keys with a **credit limit** a little above the estimate. Keep comments on their own lines: `.env` has no inline comments. Delete a line to get the built-in default; an empty value means "off" for `CMS_VISUAL_MODEL`, `CMS_EMBED_MODEL` and `CMS_STT_URL`.

Build the image (the first build downloads Python and ffmpeg and takes 2–5 minutes; give the command enough time and do not interrupt it):

```sh
docker compose build
```

### 7. Estimate the price and get a yes

```sh
docker compose run --rm bot python -m cms estimate /data/archive/export
```

For a folder, give the folder instead: `python -m cms estimate /data/folder`.

Show the human the whole output: posts to describe by kind, the price of describing, verifying and text vectors, and the assumptions. Add 5-10 % for re-descriptions. **Wait for an explicit yes** to that number. If `Posts to describe` is far below the number of pictures in the channel, the export lacks media; go back to step 4.

### 8. Load the export

```sh
docker compose run --rm bot python -m cms ingest /data/archive/export
```

For a folder: `docker compose run --rm bot python -m cms ingest-folder` (it reads `CMS_FOLDER`, so `CMS_SOURCE=folder` must already be in `.env`). It prints `Folder …: N files; added …, unsupported files skipped …`. Re-running it is safe: new files are added, changed ones are described again, removed ones are forgotten.

Check the log. `Channel bound: <title> -100…` means the bot now knows its channel. `media without a file: N` should be small; if it is large, the export lacks media or hit the size limit (see Troubleshooting). Re-running `ingest` is safe.

### 9. Try ten descriptions and show them

Recommended for big archives, where a wrong language or model is expensive to redo; for a few dozen pictures the human may skip it.

```sh
docker compose run --rm bot python -m cms describe --limit 10 --sample
docker compose run --rm bot python -m cms show --limit 10
```

Each line is: post number | description | text on the picture | tags. The field is called `ru` for historical reasons; it holds text in `CMS_DESCRIBE_LANGUAGE`. Show the human a few lines with links to the posts: `https://t.me/c/<channel id without -100>/<post number>` (the channel id is in `data/state/state.json`); for a folder, the file names (each file's `text` is its name). If they want another language or model, change `.env`, delete the sample descriptions (do this only now, before the full run) and repeat this step:

```sh
docker compose run --rm bot python -m cms forget --yes
```

### 10. Describe everything

```sh
docker compose run --rm bot python -m cms describe
```

This takes a while: five posts in parallel (`--workers 5`), each a few seconds. Run it in `tmux` or `screen` so an SSH drop does not stop it. It is resumable: only posts without a description are sent, so if it stops, run it again. The progress lines show the running API cost. The exit code is 1 while some posts are left undescribed. If it ends with `STOPPED by a key, credit or rate limit`, see Troubleshooting.

### 11. Verify, redo the rejected, verify again

```sh
docker compose run --rm bot python -m cms verify
docker compose run --rm bot python -m cms describe
docker compose run --rm bot python -m cms verify
```

`verify` prints `Result: correct N, moved M, to redo K`. The second `describe` describes the `K` deleted ones again. With `CMS_VISUAL_MODEL` empty, `verify` is skipped. `verify --dry-run` only reports.

### 12. Transcribe (only if `CMS_STT_URL` is set)

The STT service must be reachable from the container. `127.0.0.1` inside the container is the container itself. For a service on the same server, use `http://host.docker.internal:8765/transcribe` (compose maps that name to the host). The service must also listen on an address the containers can reach, for example the `docker0` address (`ip -4 addr show docker0`, usually `172.17.0.1`). For stt-server that means `STT_HOST=172.17.0.1`. stt-server has no authentication, so never bind it to a public address. Check:

```sh
docker compose run --rm bot python -c "import urllib.request; print(urllib.request.urlopen('http://host.docker.internal:8765/health', timeout=10).read().decode())"
docker compose run --rm bot python -m cms transcribe
```

It is resumable too; exit code 1 means some files failed, so run it again.

### 13. Build the index and try a search

```sh
docker compose run --rm bot python -m cms build
docker compose run --rm bot python -m cms search cat on a keyboard
```

Ask the human for a query that should certainly find something, in their query language, and run it. `search` prints the time, the number of results and up to 12 lines of `post number, group, start of the description`. `--group art` restricts it to one group; `--group all` searches every enabled group.

### 14. Start the services

```sh
docker compose up -d
docker compose logs bot
```

The bot log must show `started as @<bot>`, `channel: <title> -100… max_id: …` (for a folder: `source: folder /data/folder access: …`) and `search: index loaded in N s, M posts`. If it says `search unavailable`, the index was missing at start: run step 13, then `docker compose restart bot`.

### 15. Inline mode

1. In @BotFather: `/setinline`, choose the bot, and send a placeholder such as `search memes…`.
2. Inline answers can only show files the bot already has on Telegram's servers. Teach it every post once:

   ```sh
   docker compose run --rm bot python -m cms.fileids
   ```

   It forwards each indexed post silently to the owner's private chat with the bot, records the file, and deletes the forwards in batches. It runs at about one post per second (it prints the expected minutes), so for big archives use `tmux`. It is resumable. Warn the human that messages will flash in their chat with the bot. New posts are learned automatically from then on.

   For a folder the same command uploads each indexed file once, silently, to the owner's private chat, records the file and deletes the message. Without it inline shows only files the bot has already sent to someone.

### 16. Acceptance checks

Do these with the human, and tick each one only when it actually happened:

- [ ] In a private chat with the bot, a query word brings back matching pictures from the channel (or the folder, captioned with their file paths) (with **More ▶** / **List** buttons when there are many).
- [ ] Sending the bot a picture from the channel returns it or similar ones (skip if `CMS_VISUAL_MODEL` is empty).
- [ ] In any other chat, `@<bot> <query>` shows pictures above the input field, and choosing one sends it.
- [ ] The nightly service is scheduled: `docker compose ps` shows `bot` and `nightly` running, and `docker compose logs nightly` shows `next nightly run: <date> <CMS_NIGHTLY_AT>`.
- [ ] The bot sees new posts: after the human posts something to the channel, a file `data/state/new/<post number>.json` appears. The next night it is described and becomes searchable. To check right away, run `docker compose run --rm bot python -m cms nightly`; this spends a few cents, only on the new posts. For a folder: forward a meme to the bot; it reacts with 👌 and the file appears in `data/folder/added/`; the next night (or `nightly` now) indexes it.
- [ ] Folder mode with `allowlist`: someone not on the list gets "This bot is private…" with their id.

## Living with it

- Logs: `docker compose logs -f bot`, `docker compose logs -f nightly`.
- Changed `.env`: `docker compose up -d --force-recreate`.
- New code: `git pull && docker compose up -d --build`.
- Backup: the whole `data/` directory (export, database, index, state) plus `.env`.
- Folder mode: forward memes to the bot, or add, replace or delete files in `data/folder` at any time; the nightly run rescans it (`ingest-folder`) and describes what is new or changed. To add a user, put their id into `CMS_ALLOWED_USERS` and recreate the containers.
- Owner commands in the bot: `/stats` (what the bot knows about the channel, or the folder), `/max <link or number>` (set the last post number), `/random` or `/r`, `/help`.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `describe` logs `Description failed: <post> HTTPError 401` and ends with `STOPPED by a key, credit or rate limit`; `verify`/`build` fail with `HTTP Error 401` | Wrong or revoked OpenRouter key. Fix `CMS_OPENROUTER_API_KEY` and re-run; finished work is kept. |
| The same with `402` | Out of credits, or the key's credit limit is reached. Top up or raise the limit (after telling the human the new total), then re-run `describe`. |
| The same with `429` | Rate limit. Re-run with fewer workers: `describe --workers 2`. |
| `RuntimeError: CMS_OPENROUTER_API_KEY is not set` | The key is missing from `.env`. |
| Search works but feels word-only | Query embeddings time out or the key fails; live search then falls back to words. Check the key and the bot log. `CMS_QUERY_TIMEOUT` (default 5 s) can be raised. |
| Subscribers get "This bot is for subscribers of the channel…"; the bot log shows `getChatMember … chat not found` or similar | The bot is not a channel admin. Do step 3; the answer is cached for 10 minutes. |
| The owner gets `Failed: Bad Request: chat not found` (or a message about forwarding) when searching | The bot is not an admin, or the channel restricts saving content. Do step 3. |
| `data/state/new/` stays empty after posting | The bot is not an admin, or the bot service is not running (`docker compose ps`). |
| `ingest` reports many `media without a file`; `estimate` shows few posts to describe | The export was made without media, or files exceeded the size limit (the export writes `(File exceeds maximum size…)` instead of a path). Export again with the media ticked and the slider at maximum, copy it to the same place, and re-run `ingest`, then `describe`, `verify`, `build`. |
| `ValueError: The export must be inside the instance directory /data` | The export was given from outside `data/`. Move it to `data/archive/export/`. |
| New posts over 20 MB are found only by their caption | The Bot API serves files up to 20 MB, so the nightly job cannot download larger ones. To describe them, export the channel again from Telegram Desktop, then `ingest`, `describe`, `verify`, `build`. Pictures sent to the bot as queries are limited to 10 MB. |
| Bot log: `CMS_BOT_TOKEN or CMS_OWNER_ID is not set, exiting (78)`, container restarting | Fill both in `.env`, then `docker compose up -d --force-recreate`. |
| Bot log: `409: another instance polls with this token` | Another copy of the bot runs with the same token (another server, or a stray `python -m cms.bot`). Stop it. |
| `PermissionError` under `/data` | `data/` is owned by another uid than the container user. `sudo chown -R 1000:1000 data`, or set `APP_UID`/`APP_GID` in `.env` and `docker compose build`. |
| `Another process is already describing posts; exiting` | The nightly job or another `describe` is running. Wait for it. |
| `nightly` logs `CMS_NIGHTLY_AT must look like 03:10` and restarts | Fix the value (`HH:MM`, 24-hour). |
| Transcription fails with connection refused | The STT service is down, still loading its model, or listening on `127.0.0.1` only. See step 12. |
| Inline shows nothing | `/setinline` was not done, `cms.fileids` has not run yet, or the user is not a subscriber. |
| `ingest-folder needs CMS_SOURCE=folder` | Set `CMS_SOURCE=folder` in `.env`. It refuses on a channel instance (and when `state/state.json` is bound to a channel) so a channel's index is never mixed with a folder. |
| `The folder must be inside the instance directory /data` | Put the files under `data/` (default `data/folder`) and point `CMS_FOLDER` there. |
| `No supported files in … but N are indexed. Refusing to forget them all` | The folder is empty or not mounted. Put the files back; the index is untouched. |
| Folder mode: a file is not sent, the bot says it is larger than 50 MB | Telegram does not let bots upload files over 50 MB. Shrink or split the file. |
| A picture query answers "Could not find similar pictures" | `CMS_VISUAL_MODEL` is empty, or `verify` never ran, so there are no picture vectors. |
