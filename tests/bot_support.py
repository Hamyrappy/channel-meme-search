"""Shared fixtures for the bot-side tests: an isolated instance dir and fake Telegram/search.

Importing this module sets CMS_* variables before any cms module is imported (config
reads the environment at import time). If another test module imported cms first,
the tests still work: they patch the config attributes they depend on.
"""
import os
import tempfile
import urllib.request
from contextlib import ExitStack
from unittest import mock

HOME = tempfile.mkdtemp(prefix="cms-bot-test-")
os.environ.setdefault("CMS_HOME", HOME)
os.environ.setdefault("CMS_BOT_TOKEN", "000:test-token")
os.environ.setdefault("CMS_OWNER_ID", "1")
os.environ.setdefault("CMS_LOCALE", "en")

from cms import config  # noqa: E402

ALL = ["art", "meme", "video", "audio", "text"]


def groups(enabled=None, mode="separate", default=None):
    """Patch the group settings; use as a context manager."""
    enabled = list(enabled or ALL)
    stack = ExitStack()
    stack.enter_context(mock.patch.object(config, "GROUPS_ENABLED", enabled))
    stack.enter_context(mock.patch.object(config, "SEARCH_MODE", mode))
    stack.enter_context(mock.patch.object(config, "DEFAULT_GROUP", default or enabled[0]))
    stack.enter_context(mock.patch.object(config, "LOCALE", "en"))
    return stack


def no_network():
    """Fail loudly if anything tries to reach the network."""
    def refuse(*args, **kwargs):
        raise AssertionError("network access in an offline test")
    return mock.patch.object(urllib.request, "urlopen", refuse)


class ApiError(Exception):
    def __init__(self, code, description=""):
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description


class FakeIndex:
    """Stands in for cms.search.Index: posts are {id: group}."""

    def __init__(self, posts: dict, order=None):
        self.posts = posts
        self.ids = list(posts)
        self.order = order or sorted(posts)
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        return [(pid, self.posts[pid]) for pid in self.order]

    def search_image(self, data):
        return [(pid, self.posts[pid]) for pid in self.order]

    def in_group(self, group):
        return [pid for pid, g in self.posts.items() if g == group]

    def brief(self, pid):
        return f"post {pid}\nmore lines"


class FakeBot:
    """Stands in for the cms.bot module as seen by search_ui and inline."""

    ApiError = ApiError

    def __init__(self, mdb=None, members=None, protected=False, fail_album=None):
        self.MDB = mdb
        self.calls = []
        self.sent = []
        self.forwarded = []
        self.members = members
        self.protected = protected
        self.fail_album = fail_album

    def call(self, method, params=None, **kwargs):
        self.calls.append((method, params or {}))
        if method == "getChat":
            return {"id": -100, "has_protected_content": self.protected}
        if method == "sendMediaGroup" and self.fail_album:
            raise ApiError(self.fail_album, "rejected")
        return {"message_id": len(self.calls)}

    def methods(self, name):
        return [params for method, params in self.calls if method == name]

    def send(self, chat_id, text, keyboard=False):
        self.sent.append(text)

    def forward(self, st, chat_id, pid):
        if pid in st["gone"]:
            return None
        self.forwarded.append(pid)
        return {"message_id": 1000 + pid}

    def is_member(self, st, user_id):
        return self.members is None or user_id in self.members

    def log(self, *parts):
        pass


def state(**extra):
    st = {"channel_id": -1001234, "channel_title": "Test channel", "channel_username": "",
          "max_id": 100, "known": {}, "gone": []}
    st.update(extra)
    return st
