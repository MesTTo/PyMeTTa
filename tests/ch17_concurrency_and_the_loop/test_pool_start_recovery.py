"""Purpose: a pool whose start stops partway leaves no worker running.

Guarantees:
  - a worker thread that cannot start fails the constructor only after the
    workers already started have released their engines and been joined, and
    the next pool starts and runs work [tested:
    test_a_worker_thread_that_cannot_start_leaves_no_worker_running]
  - a constructor interrupted at its barrier joins the workers it started
    before the interrupt reaches the caller [tested:
    test_an_interrupted_start_leaves_no_worker_running]
"""

import threading

import pytest

from metta.parallel import EnginePool, pool


@pytest.fixture
def built(monkeypatch):
    """Every EnginePool the test builds, whose workers are released at the end.

    A constructor that raised hands back no pool, so this keeps one. When the
    start leaked workers, which is the red control, breaking their barrier
    lets them release their engines now rather than 60 s later.
    """
    pools: list[EnginePool] = []
    original = EnginePool._start

    def start(self):
        pools.append(self)
        original(self)

    monkeypatch.setattr(EnginePool, "_start", start)
    yield pools
    for engine_pool in pools:
        engine_pool._ready.abort()
        for worker in engine_pool._started:
            worker.join(10)


# am[verifies a-integrate-pool-partial-start-cleanup-1018@ffccc8]
@pytest.mark.usefixtures("built")
def test_a_worker_thread_that_cannot_start_leaves_no_worker_running(monkeypatch):
    """The third worker's thread refuses to start, as a process at its thread limit does."""
    original_start = threading.Thread.start
    launched: list[threading.Thread] = []

    def start(thread):
        if thread.name.startswith("metta-pool-") and len(launched) == 2:
            msg = "can't start new thread"
            raise RuntimeError(msg)
        original_start(thread)
        if thread.name.startswith("metta-pool-"):
            launched.append(thread)

    monkeypatch.setattr(threading.Thread, "start", start)
    with pytest.raises(RuntimeError, match="can't start new thread"):
        EnginePool(3)
    monkeypatch.setattr(threading.Thread, "start", original_start)
    assert len(launched) == 2
    assert [worker.is_alive() for worker in launched] == [False, False], (
        "a worker started before the failure must be joined before the constructor raises"
    )
    with pool(workers=2) as retry:
        assert list(retry.map(lambda n: n + 1, range(4))) == [1, 2, 3, 4]


# am[verifies a-integrate-pool-partial-start-cleanup-1018@ffccc8]
def test_an_interrupted_start_leaves_no_worker_running(monkeypatch, built):
    """The constructor is interrupted while it waits for its workers to attach."""
    constructor = threading.current_thread()
    original_wait = threading.Barrier.wait

    def wait(barrier, timeout=None):
        if threading.current_thread() is constructor:
            raise KeyboardInterrupt
        return original_wait(barrier, timeout)

    monkeypatch.setattr(threading.Barrier, "wait", wait)
    with pytest.raises(KeyboardInterrupt):
        EnginePool(2)
    workers = list(built[0]._started)
    assert len(workers) == 2
    assert [worker.is_alive() for worker in workers] == [False, False], (
        "a worker started before the interrupt must be joined before it reaches the caller"
    )
