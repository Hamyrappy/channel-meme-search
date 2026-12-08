"""Shared test setup: a throwaway instance directory and offline HTTP fakes.

``cms.config`` reads the environment when first imported, so this module must be
imported before any ``cms`` module. It points ``CMS_HOME`` at a fresh temporary
directory and clears other ``CMS_*`` settings so the developer's environment
cannot leak in.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

if "cms.config" not in sys.modules:
    for _name in [n for n in os.environ if n.startswith("CMS_")]:
        del os.environ[_name]
    os.environ["CMS_HOME"] = tempfile.mkdtemp(prefix="cms-test-")
# Read at call time by config.api_key(); a dummy value, every request is mocked.
os.environ.setdefault("CMS_OPENROUTER_API_KEY", "test-key")

from cms import config  # noqa: E402

if not str(config.ROOT).startswith(str(Path(tempfile.gettempdir()).resolve())):
    raise RuntimeError(f"Refusing to run tests against a non-temporary instance: {config.ROOT}")


def reset_instance() -> None:
    """Remove everything the pipeline writes into the instance directory."""
    for child in config.ROOT.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


class FakeResponse:
    """Minimal stand-in for the object ``urllib.request.urlopen`` returns."""

    def __init__(self, payload):
        self.body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self, *_):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def write_export(messages: list, files=(), name: str = "export") -> Path:
    """Write a Telegram Desktop style export inside the instance; ``files`` are created empty."""
    base = config.ROOT / "archive" / name
    base.mkdir(parents=True, exist_ok=True)
    for rel in files:
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x00")
    data = {"name": "Test channel", "type": "public_channel", "id": 12345, "messages": messages}
    (base / "result.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return base


def message(pid: int, ts: int, **fields) -> dict:
    out = {"id": pid, "type": "message", "date": f"2026-01-01T00:00:{pid:02d}",
           "date_unixtime": str(ts), "text": ""}
    out.update(fields)
    return out
