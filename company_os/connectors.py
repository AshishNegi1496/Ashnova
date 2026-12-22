"""Connections to the outside world. None exist yet, on purpose.

A connector is a function (target, payload, idempotency_key) -> str that returns a
short receipt. It raises NotSent only when it is certain nothing went out, which
makes a retry safe. Any other error is treated as "may have gone out".

Until a kind of action has a connector here, approving it is only a rehearsal. Such
an action never goes out later: once a connector exists, it must be approved again.
"""
from collections.abc import Callable


class NotSent(Exception):
    pass


registry: dict[str, Callable[[str, dict, str], str]] = {}
