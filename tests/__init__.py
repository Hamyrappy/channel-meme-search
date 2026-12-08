"""Offline test suite. It needs the runtime dependencies (numpy, pillow,
snowballstemmer) and Python 3.11+; without them the whole suite is skipped."""
import sys
import unittest

try:
    import numpy  # noqa: F401
    import PIL  # noqa: F401
    import snowballstemmer  # noqa: F401
except ImportError as error:  # pragma: no cover - depends on the environment
    raise unittest.SkipTest(f"runtime dependency missing: {error.name}; pip install -r requirements.txt")
if sys.version_info < (3, 11):  # pragma: no cover
    raise unittest.SkipTest("the test suite needs Python 3.11+")
