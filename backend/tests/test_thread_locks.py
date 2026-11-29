import threading

import pytest

from minemydinner.api.deps import ApiError
from minemydinner.api.thread_locks import acquire_thread, release_thread, thread_lock


def in_thread(target) -> None:
    worker = threading.Thread(target=target)
    worker.start()
    worker.join()


def test_second_holder_waits_then_busy():
    seen: list[BaseException | str] = []

    def contender() -> None:
        try:
            with thread_lock("t", wait=0.05):
                seen.append("entered")
        except ApiError as error:
            seen.append(error)

    def other_thread() -> None:
        with thread_lock("u", wait=0.05):
            seen.append("u")

    with thread_lock("t"):
        in_thread(contender)
        in_thread(other_thread)
    [busy, other] = seen
    assert isinstance(busy, ApiError)
    assert busy.status_code == 409 and busy.code == "thread_busy"
    assert other == "u"
    # Released on exit: the next holder gets it.
    with thread_lock("t", wait=0.05):
        pass


def test_release_from_other_thread():
    results: list[bool] = []
    in_thread(lambda: results.append(acquire_thread("t2", 0)))
    in_thread(lambda: release_thread("t2"))
    assert results == [True]
    assert acquire_thread("t2", 0) is True
    release_thread("t2")
    with pytest.raises(RuntimeError):
        release_thread("t2")
