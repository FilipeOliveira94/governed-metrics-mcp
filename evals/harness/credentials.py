"""The API key: read once from its own variable, then kept out of everything the harness writes."""

from __future__ import annotations

import logging
import re
from collections.abc import MutableMapping

from harness.record import RunError, keep_out

# Not ANTHROPIC_API_KEY: Claude Code would pick that one up and bill its sessions to this key.
KEY_VARIABLE = "GOVERNED_METRICS_EVAL_API_KEY"
_SDK_LOGGERS = ("anthropic", "httpx2", "httpcore2")


def take_key(environ: MutableMapping[str, str]) -> str:
    """The key, removed from the environment, so that no tool or child process finds it there.

    Every `ANTHROPIC_*` variable goes too, before the SDK is imported: they can set another
    address, more headers, another credential or debug logs. There is no other source for the key.
    """
    key = environ.pop(KEY_VARIABLE, "").strip()
    for name in [name for name in environ if name.startswith("ANTHROPIC_")]:
        del environ[name]
    if not key:
        raise RunError(f"set {KEY_VARIABLE} to an API key; no other credential is used")
    # The HTTP client quotes a header that it cannot send.
    if not re.fullmatch(r"[!-~]{20,}", key):
        raise RunError(f"{KEY_VARIABLE} does not hold an API key")
    keep_out(key)
    for name in _SDK_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    return key
