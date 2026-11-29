"""One lock per chat thread, shared by card actions and chat runs (plan 3c spec 5).

A card action reads the thread's state and writes it back; a run (a message or a resume)
writes it at every step. Either one in the middle of the other would lose a write, so each
holds the thread's lock for its whole work. A second holder waits a short while, then gets
`thread_busy`.

The lock is a plain `threading.Lock`, not an `RLock`: Starlette steps a stream generator on
different worker threads, and only a `Lock` may be released by a thread other than the one
that took it.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from minemydinner.api.deps import ApiError

# How long a second holder waits for the thread before it is told the thread is busy.
LOCK_WAIT_SECONDS = 5.0

_locks: dict[str, threading.Lock] = {}
_registry = threading.Lock()


def _lock_of(thread_id: str) -> threading.Lock:
    # Locks are never removed: one user, few threads.
    with _registry:
        return _locks.setdefault(thread_id, threading.Lock())


def acquire_thread(thread_id: str, wait: float) -> bool:
    """Take the thread's lock, waiting up to `wait` seconds; whether it was taken."""
    return _lock_of(thread_id).acquire(timeout=wait)


def release_thread(thread_id: str) -> None:
    _lock_of(thread_id).release()


@contextmanager
def thread_lock(thread_id: str, wait: float = LOCK_WAIT_SECONDS) -> Iterator[None]:
    if not acquire_thread(thread_id, wait):
        raise ApiError(409, "thread_busy")
    try:
        yield
    finally:
        release_thread(thread_id)
