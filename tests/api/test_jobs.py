"""The queue of report builds: one at a time, in the order added."""

import threading
import time

import pytest

from esg.api.jobs import Busy, Jobs


class Builds:
    """Stands in for the pipeline: each build waits until the test lets it finish."""

    def __init__(self, failing: str = "") -> None:
        self.failing = failing
        self.started: list[tuple[str, bool]] = []
        self.release: dict[str, threading.Event] = {}
        self.running = 0
        self.most_at_once = 0
        self.lock = threading.Lock()

    def run(self, doc_id: str, gates: bool, on_stage) -> None:
        with self.lock:
            self.started.append((doc_id, gates))
            self.running += 1
            self.most_at_once = max(self.most_at_once, self.running)
        on_stage("parse", "running")
        self.release.setdefault(doc_id, threading.Event()).wait(5)
        with self.lock:
            self.running -= 1
        if doc_id == self.failing:
            raise RuntimeError("stage parse failed (exit 1)")
        on_stage("parse", "done")

    def finish(self, doc_id: str) -> None:
        self.release.setdefault(doc_id, threading.Event()).set()


def names(gates: bool) -> list[str]:
    return ["download", "parse"] if gates else ["parse"]


def wait_for(condition, seconds: float = 5) -> None:
    end = time.time() + seconds
    while not condition():
        assert time.time() < end, "timed out"
        time.sleep(0.01)


def test_builds_run_one_at_a_time_in_the_order_added() -> None:
    builds = Builds()
    jobs = Jobs(builds.run, names)
    a, b = jobs.add("a_fy2024_sr", gates=True), jobs.add("b_fy2024_upload")
    wait_for(lambda: a.state == "running")
    assert b.state == "queued" and jobs.busy() == "a_fy2024_sr"
    assert [s["name"] for s in a.stages] == ["download", "parse"]
    builds.finish("a_fy2024_sr")
    wait_for(lambda: b.state == "running")
    builds.finish("b_fy2024_upload")
    wait_for(lambda: b.state == "done")
    assert a.state == "done" and builds.most_at_once == 1
    assert builds.started == [("a_fy2024_sr", True), ("b_fy2024_upload", False)]
    assert jobs.busy() is None


def test_a_report_added_twice_is_one_job() -> None:
    builds = Builds()
    jobs = Jobs(builds.run, names)
    first = jobs.add("a_fy2024_sr")
    assert jobs.add("a_fy2024_sr") is first
    builds.finish("a_fy2024_sr")
    wait_for(lambda: first.state == "done")
    assert jobs.add("a_fy2024_sr") is not first  # built again once it is done
    builds.finish("a_fy2024_sr")


def test_a_failed_build_lets_the_next_one_run() -> None:
    builds = Builds(failing="a_fy2024_sr")
    jobs = Jobs(builds.run, names)
    a, b = jobs.add("a_fy2024_sr"), jobs.add("b_fy2024_sr")
    builds.finish("a_fy2024_sr")
    builds.finish("b_fy2024_sr")
    wait_for(lambda: b.state == "done")
    assert a.state == "failed" and "parse failed" in a.error


def test_a_queued_build_can_be_cancelled_but_not_a_running_one() -> None:
    builds = Builds()
    jobs = Jobs(builds.run, names)
    a, b = jobs.add("a_fy2024_sr"), jobs.add("b_fy2024_sr")
    wait_for(lambda: a.state == "running")
    assert jobs.cancel("b_fy2024_sr").state == "cancelled"
    with pytest.raises(Busy):
        jobs.cancel("a_fy2024_sr")
    with pytest.raises(KeyError):
        jobs.cancel("c_fy2024_sr")
    builds.finish("a_fy2024_sr")
    wait_for(lambda: a.state == "done")
    time.sleep(0.05)
    assert b.state == "cancelled" and [d for d, _ in builds.started] == ["a_fy2024_sr"]
    assert [j.doc_id for j in jobs.all()] == ["b_fy2024_sr", "a_fy2024_sr"]  # newest first
