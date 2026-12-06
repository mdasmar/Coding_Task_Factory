"""Cooperative deadlines shared by graph calls and existing execution services."""

import time
from contextvars import ContextVar

DEADLINE: ContextVar[tuple[float, str] | None] = ContextVar(
    "factory_deadline", default=None
)


class RunStop(RuntimeError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def bounded_timeout(default: float) -> float:
    limit = DEADLINE.get()
    if limit is None:
        return default
    deadline, reason = limit
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RunStop(reason)
    return min(default, remaining)
