"""Estimate what describing and indexing a channel export will cost, before spending anything.

Counts the posts of a Telegram Desktop export (``result.json``), or the files of a
plain folder (folder mode, see ``cms.folder``), that ``describe``
would send (respecting the enabled groups), reads the public OpenRouter price list
(``GET {OPENROUTER_URL}/models``, no key needed) and prints an estimate with its
assumptions. The pricing math (``estimate_cost``) is a pure function.
"""
import json
import urllib.request
from collections import Counter
from pathlib import Path

from cms import config
from cms.describe import VISUAL, describable_kinds, system_prompt
from cms.ingest import channel_messages, exported_file, kind_of

CHARS_PER_TOKEN = 4          # English prompt text
CAPTION_TOKENS = 40          # typical caption / forward context per post
OUTPUT_TOKENS = 400          # typical JSON description
# Telegram photos are at most 1280 px on the long side; vision models bill roughly
# width*height/750 tokens, which is about 1000 tokens for a typical channel picture.
TYPICAL_IMAGE_TOKENS = 1000
DOC_TOKENS = 300             # one search document (description, text, tags, caption)
VERIFY_TEXT_TOKENS = 150     # description text embedded by verify
FRAMES_PER_POST = {"video_file": 3, "animation": 3, "video_message": 3}   # others: 1 image
# Multimodal embedding models are often missing from the public price list; a 448 px
# picture plus its description costs about this much to embed.
VERIFY_FALLBACK_USD = 0.0001
# An "image" price above this is a price per image; below it, a price per token.
PER_IMAGE_THRESHOLD = 1e-4
FETCH_TIMEOUT = 30


# ---------------------------------------------------------------- counting

def count_posts(export_dir) -> tuple:
    """(all posts by kind, posts with an exported file by kind) of an export directory,
    or of a plain folder of files (no ``result.json``), where every file has its file."""
    base = Path(export_dir).resolve()
    if not (base / "result.json").exists() and base.is_dir():
        from cms import folder
        found = Counter(kind for _, _, kind in folder.scan(base)[0])
        return found, Counter(found)
    data = json.loads((base / "result.json").read_text(encoding="utf-8"))
    every, with_file = Counter(), Counter()
    for message in channel_messages(data):
        kind = kind_of(message)
        every[kind] += 1
        if exported_file(message, base):
            with_file[kind] += 1
    return every, with_file


# ---------------------------------------------------------------- pricing (pure)

def unit_price(pricing: dict, field: str):
    """USD price of a pricing field, or None when absent, unparsable or variable (negative)."""
    try:
        value = float((pricing or {}).get(field))
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def image_price(pricing: dict, tokens: int = TYPICAL_IMAGE_TOKENS) -> tuple:
    """(USD per image, image tokens assumed, how it was derived) from a model's pricing.

    OpenRouter lists ``image`` either per image (a large value, e.g. 0.0048) or per
    token (the same order as ``prompt``). Per image: the token count is that price
    divided by the prompt price. Otherwise ``tokens`` at the image or prompt rate.
    """
    prompt = unit_price(pricing, "prompt")
    image = unit_price(pricing, "image")
    if image is not None and image > PER_IMAGE_THRESHOLD:
        derived = round(image / prompt) if prompt else None
        return image, derived, "per-image price from the price list"
    rate = image if image else prompt
    if rate is None:
        return None, tokens, "no price"
    return tokens * rate, tokens, f"{tokens} tokens at the {'image' if image else 'prompt'} token rate"


def describe_cost(pricing: dict, posts: int, images: int, prompt_tokens: int,
                  output_tokens: int = OUTPUT_TOKENS) -> dict:
    """Cost of describing ``posts`` posts carrying ``images`` images in total."""
    prompt = unit_price(pricing, "prompt")
    completion = unit_price(pricing, "completion")
    per_image, image_tokens, how = image_price(pricing)
    if pricing is None or prompt is None or completion is None or per_image is None:
        return {"usd": None, "image_tokens": image_tokens, "image_basis": how}
    text_usd = posts * (prompt_tokens * prompt + output_tokens * completion)
    usd = text_usd + images * per_image
    return {"usd": usd, "per_post": usd / posts if posts else 0.0, "per_image": per_image,
            "image_tokens": image_tokens, "image_basis": how}


def estimate_cost(every: dict, with_file: dict, prices: dict, *, kinds, describe_model: str,
                  embed_model: str, visual_model: str, prompt_chars: int) -> dict:
    """The whole estimate as data.

    ``every``/``with_file``: post counts by kind; ``prices``: {model id: pricing dict}
    as in OpenRouter's price list; ``kinds``: visual kinds describe would send.
    Costs are None when a model is missing from the price list.
    """
    to_describe = {k: with_file.get(k, 0) for k in kinds if with_file.get(k, 0)}
    posts = sum(to_describe.values())
    images = sum(n * FRAMES_PER_POST.get(k, 1) for k, n in to_describe.items())
    prompt_tokens = round(prompt_chars / CHARS_PER_TOKEN) + CAPTION_TOKENS
    describe = describe_cost(prices.get(describe_model), posts, images, prompt_tokens)

    docs = sum(every.values())
    embed_price = unit_price(prices.get(embed_model), "prompt") if embed_model else None
    embed_usd = docs * DOC_TOKENS * embed_price if embed_price is not None else None

    verify_usd, verify_assumed = None, False
    if visual_model:
        per_image, _, _ = image_price(prices.get(visual_model))
        text_rate = unit_price(prices.get(visual_model), "prompt")
        if per_image is not None and text_rate is not None:
            verify_usd = posts * (per_image + VERIFY_TEXT_TOKENS * text_rate)
        else:
            verify_usd, verify_assumed = posts * VERIFY_FALLBACK_USD, True
    return {"to_describe": to_describe, "posts": posts, "images": images, "docs": docs,
            "prompt_tokens": prompt_tokens, "describe": describe, "embed_usd": embed_usd,
            "verify_usd": verify_usd, "verify_assumed": verify_assumed, "describe_model": describe_model,
            "embed_model": embed_model, "visual_model": visual_model}


def money(usd) -> str:
    if usd is None:
        return "unknown (model not in the price list)"
    return f"${usd:,.2f}" if usd >= 1 else f"${usd:.4f}"


def format_report(result: dict, skipped_kinds=()) -> str:
    d = result["describe"]
    kinds = ", ".join(f"{k} {n}" for k, n in sorted(result["to_describe"].items())) or "none"
    lines = [
        f"Posts to describe: {result['posts']} ({kinds}), images sent: {result['images']}",
        f"Describing with {result['describe_model']}: {money(d['usd'])}"
        + (f" (about ${d['per_post']:.4f} per post)" if d["usd"] is not None and result["posts"] else ""),
    ]
    if result["visual_model"]:
        lines.append(f"Verifying with {result['visual_model']}: {money(result['verify_usd'])}"
                     + (f" (not in the price list; assumed ${VERIFY_FALLBACK_USD} per post)"
                        if result["verify_assumed"] else ""))
    else:
        lines.append("Verifying: disabled (CMS_VISUAL_MODEL is empty)")
    if result["embed_model"]:
        lines.append(f"Text vectors for {result['docs']} documents with {result['embed_model']}: "
                     f"{money(result['embed_usd'])}")
    else:
        lines.append("Text vectors: disabled (CMS_EMBED_MODEL is empty)")
    lines += [
        "",
        "Assumptions:",
        f"- prompt: {result['prompt_tokens']} text tokens per post (system prompt at "
        f"{CHARS_PER_TOKEN} characters per token plus {CAPTION_TOKENS} for the caption);",
        f"- images: one per picture or sticker, {FRAMES_PER_POST['video_file']} frames per video; "
        f"image cost basis: {d['image_basis']}"
        + (f" (~{d['image_tokens']} tokens per image)" if d.get("image_tokens") else "") + ";",
        f"- output: ~{OUTPUT_TOKENS} tokens per description; no retries and no re-descriptions "
        "after verify (budget 5-10% extra);",
        f"- search documents: ~{DOC_TOKENS} tokens each, one per post.",
        "- posts whose files were not exported are not described.",
    ]
    if skipped_kinds:
        lines.append(f"- not described (group disabled or hidden): {', '.join(skipped_kinds)}.")
    return "\n".join(lines)


# ---------------------------------------------------------------- price list

def fetch_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT) as response:
        return json.loads(response.read().decode())


def fetch_prices(base_url: str = None) -> dict:
    """{model id: pricing} from OpenRouter's public lists (chat models and embedding models)."""
    base = (base_url or config.OPENROUTER_URL).rstrip("/")
    prices = {m["id"]: m.get("pricing", {}) for m in fetch_json(base + "/models").get("data", [])}
    try:  # embedding models are listed separately; optional
        for m in fetch_json(base + "/embeddings/models").get("data", []):
            prices.setdefault(m["id"], m.get("pricing", {}))
    except Exception:
        pass
    return prices


def run(export_dir: str) -> int:
    every, with_file = count_posts(export_dir)
    kinds = describable_kinds()
    result = estimate_cost(every, with_file, fetch_prices(), kinds=kinds,
                           describe_model=config.DESCRIBE_MODEL, embed_model=config.EMBED_MODEL,
                           visual_model=config.VISUAL_MODEL, prompt_chars=len(system_prompt()))
    skipped = [k for k in VISUAL if k not in kinds and with_file.get(k)]
    print(format_report(result, skipped))
    return 0
