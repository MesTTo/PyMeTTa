"""Purpose: a pool whose start stops partway leaves no worker holding an engine.

Guarantees:
  - a worker thread that cannot start fails the constructor only after the
    workers already started have released their engines and been joined, and
    the next pool starts and runs work [tested:
    test_a_worker_thread_that_cannot_start_leaves_no_worker_running]
  - a constructor interrupted at its barrier joins the workers it started
    before the interrupt reaches the caller [tested:
    test_an_interrupted_start_leaves_no_worker_running]
  - a constructor interrupted after a worker's thread began, before
    Thread.start() returned to it, still joins that worker [tested:
    test_a_start_interrupted_after_a_launch_joins_that_worker]

Each test holds a worker's engine release until it has seen the constructor
still waiting, which tells a constructor that joins its workers from one whose
workers merely exited before the test looked.
"""

import threading

import janus_swi
import pytest

from metta.parallel import EnginePool, pool

WORKER_NAMES = [f"metta-pool-{index}" for index in range(8)]


class Teardown:
    """Each pool worker's engine attachment, observed, and its release held until the test opens it."""

    def __init__(self) -> None:
        """Make one event per worker name up front, so no two threads race to create one."""
        self.attached = {name: threading.Event() for name in WORKER_NAMES}
        self.detaching = {name: threading.Event() for name in WORKER_NAMES}
        self.held: set[str] = set()
        self.release = threading.Event()


@pytest.fixture
def teardown(monkeypatch):
    """Patch janus_swi so a worker reports its attachment and a held worker waits to detach."""
    state = Teardown()
    original_attach, original_detach = janus_swi.attach_engine, janus_swi.detach_engine

    def attach():
        original_attach()
        name = threading.current_thread().name
        if name in state.attached:
            state.attached[name].set()

    def detach():
        name = threading.current_thread().name
        if name in state.held:
            state.detaching[name].set()
            state.release.wait()
        original_detach()

    monkeypatch.setattr(janus_swi, "attach_engine", attach)
    monkeypatch.setattr(janus_swi, "detach_engine", detach)
    yield state
    state.release.set()


@pytest.fixture
def built(monkeypatch, teardown):
    """Every EnginePool the test builds, whose workers are released at the end.

    A constructor that raised hands back no pool, so this keeps one. When the
    start left workers waiting, which is the red control, breaking their
    barrier lets them release their engines now rather than 60 s later.
    """
    pools: list[EnginePool] = []
    original = EnginePool._start

    def start(self):
        pools.append(self)
        original(self)

    monkeypatch.setattr(EnginePool, "_start", start)
    yield pools
    teardown.release.set()
    for engine_pool in pools:
        engine_pool._ready.abort()
        for worker in engine_pool._started:
            worker.join(10)


def _construct(workers: int) -> tuple[threading.Thread, list[BaseException]]:
    """Build an EnginePool on a thread of its own, so the test can watch it wait."""
    errors: list[BaseException] = []

    def construct():
        try:
            EnginePool(workers)
        except BaseException as error:
            errors.append(error)

    constructor = threading.Thread(target=construct, name="constructor", daemon=True)
    constructor.start()
    return constructor, errors


def _waits_for_release(constructor: threading.Thread, teardown: Teardown, names: list[str]) -> None:
    """Assert the constructor is still waiting while the named workers' release is held, then open it."""
    for name in names:
        assert teardown.detaching[name].wait(10), f"{name} never began to release its engine"
    constructor.join(0.5)
    assert constructor.is_alive(), (
        f"the constructor must wait for {', '.join(names)} to release their engines before it raises"
    )
    teardown.release.set()
    constructor.join(10)
    assert not constructor.is_alive()


# am[verifies a-integrate-pool-partial-start-cleanup-1018@ffccc8]
# am[verifies a-integrate-pool-post-launch-interrupt-1018@333506]
def test_a_worker_thread_that_cannot_start_leaves_no_worker_running(monkeypatch, built, teardown):
    """The third worker's thread refuses to start, as a process at its thread limit does."""
    teardown.held |= {"metta-pool-0", "metta-pool-1"}
    original_start = threading.Thread.start

    def start(thread):
        if thread.name == "metta-pool-2":
            # The first two hold engines before the refusal, so their join is what is tested.
            assert teardown.attached["metta-pool-0"].wait(10)
            assert teardown.attached["metta-pool-1"].wait(10)
            msg = "can't start new thread"
            raise RuntimeError(msg)
        original_start(thread)

    monkeypatch.setattr(threading.Thread, "start", start)
    constructor, errors = _construct(3)
    _waits_for_release(constructor, teardown, ["metta-pool-0", "metta-pool-1"])
    monkeypatch.setattr(threading.Thread, "start", original_start)
    assert [type(error) for error in errors] == [RuntimeError]
    workers = built[0]._started
    assert sorted(worker.name for worker in workers) == ["metta-pool-0", "metta-pool-1"]
    assert not any(worker.is_alive() for worker in workers)
    with pool(workers=2) as retry:
        assert list(retry.map(lambda n: n + 1, range(4))) == [1, 2, 3, 4]


# am[verifies a-integrate-pool-partial-start-cleanup-1018@ffccc8]
# am[verifies a-integrate-pool-post-launch-interrupt-1018@333506]
def test_an_interrupted_start_leaves_no_worker_running(monkeypatch, built, teardown):
    """The constructor is interrupted while it waits for its workers at the barrier."""
    teardown.held |= {"metta-pool-0", "metta-pool-1"}
    original_wait = threading.Barrier.wait

    def wait(barrier, timeout=None):
        if threading.current_thread().name == "constructor":
            assert teardown.attached["metta-pool-0"].wait(10)
            assert teardown.attached["metta-pool-1"].wait(10)
            raise KeyboardInterrupt
        return original_wait(barrier, timeout)

    monkeypatch.setattr(threading.Barrier, "wait", wait)
    constructor, errors = _construct(2)
    _waits_for_release(constructor, teardown, ["metta-pool-0", "metta-pool-1"])
    assert [type(error) for error in errors] == [KeyboardInterrupt]
    workers = built[0]._started
    assert sorted(worker.name for worker in workers) == ["metta-pool-0", "metta-pool-1"]
    assert not any(worker.is_alive() for worker in workers)


# am[verifies a-integrate-pool-post-launch-interrupt-1018@333506]
def test_a_start_interrupted_after_a_launch_joins_that_worker(monkeypatch, built, teardown):
    """The interrupt lands after a launched worker holds an engine, before Thread.start() returns.

    That is where an interrupt arriving while start() waits for its started
    event lands: the second worker's thread runs, and the constructor has not
    been told so.
    """
    teardown.held.add("metta-pool-1")
    original_start = threading.Thread.start

    def start(thread):
        original_start(thread)
        if thread.name == "metta-pool-1":
            assert teardown.attached["metta-pool-1"].wait(10)
            raise KeyboardInterrupt

    monkeypatch.setattr(threading.Thread, "start", start)
    constructor, errors = _construct(3)
    _waits_for_release(constructor, teardown, ["metta-pool-1"])
    monkeypatch.setattr(threading.Thread, "start", original_start)
    assert [type(error) for error in errors] == [KeyboardInterrupt]
    workers = built[0]._started
    assert sorted(worker.name for worker in workers) == ["metta-pool-0", "metta-pool-1"]
    assert not any(worker.is_alive() for worker in workers)
