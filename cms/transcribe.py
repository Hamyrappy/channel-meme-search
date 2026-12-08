"""Transcribe voice messages and audio files through a speech-to-text HTTP service.

Contract (agent-commons stt-server): POST the raw audio bytes to ``STT_URL``
(for example ``http://127.0.0.1:8765/transcribe``) and read a JSON reply with a
``"text"`` string; ``"ok": false`` or a non-2xx status is an error.

Resumable: only posts without a ``transcript`` row are sent. An empty transcript
(music, silence) is stored too, so the file is not sent again. The sound of regular
videos is not transcribed: it is almost always music. With ``STT_URL`` empty the
step does nothing.
"""
import json
import logging
import time
import urllib.request

from cms import config
from cms.ingest import connect

log = logging.getLogger(__name__)

KINDS = ("voice_message", "video_message", "audio_file")
TIMEOUT = 900


def transcribable_kinds() -> list:
    """Speech kinds whose group is enabled (round videos are hidden, so they are skipped)."""
    return [k for k in KINDS if config.group_of(k) in config.GROUPS_ENABLED]


def transcribe_bytes(data: bytes, url: str = None) -> str:
    """Send audio to the STT service and return the transcript text."""
    request = urllib.request.Request(url or config.STT_URL, data=data,
                                     headers={"Content-Type": "application/octet-stream"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        reply = json.loads(response.read().decode())
    if reply.get("ok") is False or not isinstance(reply.get("text"), str):
        raise ValueError("STT returned no valid transcript: " + str(reply.get("error", ""))[:200])
    return reply["text"].strip()


def pending(db) -> list:
    kinds = transcribable_kinds()
    if not kinds:
        return []
    return db.execute(f"""SELECT id, file FROM posts WHERE kind IN ({','.join('?' * len(kinds))})
        AND file IS NOT NULL AND id NOT IN (SELECT id FROM transcript) ORDER BY id""", kinds).fetchall()


def run() -> int:
    """Transcribe pending posts; exit code 1 if any failed."""
    if not config.STT_URL:
        log.info("Transcription is disabled: CMS_STT_URL is empty")
        return 0
    db = connect()
    rows = pending(db)
    log.info("To transcribe: %d", len(rows))
    failed = False
    for pid, rel in rows:
        try:
            text = transcribe_bytes((config.ROOT / rel).read_bytes())
        except Exception as error:
            failed = True
            log.warning("%s failed: %s", pid, error)
            continue
        db.execute("INSERT OR REPLACE INTO transcript VALUES (?,?,?)", (pid, text, int(time.time())))
        db.commit()
        log.info("%s %s %d chars: %s", pid, rel.rsplit("/", 1)[-1], len(text), text[:80])
    db.close()
    return int(failed)
