# Channel meme search

A self-hosted Telegram bot that searches your own Telegram channel, or simply a folder of meme files if you have no channel. Out of the box it is for saved memes: type a few words and it finds the memes. It works from what a meme shows and what is written on it, so you do not need to remember the caption.

- **Search by words.** Write to the bot in a private chat, e.g. «cat on a keyboard» or a phrase written on the picture. It answers with the matching posts from your channel.
- **Search by picture.** Send the bot a picture and it finds similar ones in the channel.
- **Inline in any chat.** Type `@your_bot cat on a keyboard` in any chat and pick a meme straight from the results.
- **Optional groups.** Besides memes it can index art, videos, voice and audio, and text posts. Each group can be searched on its own, or everything at once.
- **Adding by forwarding (folder mode).** Forward a meme to the bot and it saves the file to the folder; the next night makes it searchable.
- **Optional voice transcription.** Voice messages and audio become searchable by what is said in them if you run a speech-to-text service.

Only subscribers of your channel can use the bot (in folder mode: you and the people you list). It keeps itself up to date: every night it picks up the new posts, or the files added to the folder.

## What you need

- **A Telegram bot** from [@BotFather](https://t.me/BotFather), added to your channel as an administrator.
- **An export of the channel** from Telegram Desktop, in JSON format with photos and other media you want searchable. Or, instead of a channel and its export, **a folder of memes** (pictures, GIFs, videos, audio) copied to the server.
- **A small server with Docker**: any cheap VPS works, and you do not need a GPU. Pictures are described by a model in the cloud, so the server only stores the archive and answers queries.
- **An [OpenRouter](https://openrouter.ai) API key** with a spending limit set on the key.

## What it costs

You pay once to index the archive, mostly for describing each picture with a vision model, and then a little every night for new posts. Measured on 15 real memes on 2026-12-08:

| Describing model | Per picture | Per 1000 memes |
|---|---|---|
| `anthropic/claude-haiku-5.5` (default) | about $0.0006 | about $0.60 |
| `anthropic/claude-sonnet-5` (best quality) | about $0.0071 | about $7.10 |

A video costs more than a picture because three frames are sent. Checking that each description matches its picture, which also enables search by picture, adds about $0.0001 per picture. Text vectors and the searches themselves cost a fraction of a cent per thousand.

You can see the price for your own archive before anything is spent:

```
docker compose run --rm bot python -m cms estimate /data/archive/export
```

It counts what would be described and reads current prices from OpenRouter's public price list. It needs no key and spends nothing.

## Quick start

Hand this repository to your coding agent (Claude Code, Codex or similar) and ask it to set up the bot. [AGENTS.md](AGENTS.md) has its instructions. It will first ask you a few questions (what you post, which languages you use, your budget), then walk you through creating the bot and exporting the channel. It will show you the price and some sample descriptions before the full run.

If you prefer to do it yourself, AGENTS.md also works as a step-by-step guide: every command in it is the real one.

## Privacy

Your archive, the descriptions and the search index stay on your server. To be described, pictures and video frames are sent through OpenRouter to the model providers you chose. Search queries, both words and pictures sent to the bot, go to the embedding models the same way. Voice transcription runs on whichever speech-to-text service you point the bot at; if that service is your own, the audio never leaves your machines.

## Licence

MIT, see [LICENSE](LICENSE).
