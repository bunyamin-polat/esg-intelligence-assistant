"""Reports being built in the background of the app: a queue, one build at a time.

An upload, or a catalogue report added from the Reports page, waits in line, then runs the build
stages for its one report from the queue's thread (`esg.pipeline.run_document`): each stage in
its own process, and those that need only finished stages at the same time. One build at a time,
because parsing a long report takes 9-12 GB of memory (T164). A catalogue report whose PDF is not
on disk is downloaded, registered and checked first (`gates`). The screen asks for the jobs'
state every few seconds: each stage pending, running, done or failed, with its seconds.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

OnStage = Callable[[str, str], None]
Run = Callable[[str, bool, OnStage], None]  # (doc_id, gates, on_stage)
WAITING = ("queued", "running")


class Busy(Exception):
    """A report is being built, or waits to be."""


@dataclass
class Job:
    doc_id: str
    stages: list[dict[str, Any]]
    gates: bool = False
    state: str = "queued"  # queued, running, done, failed or cancelled
    error: str = ""
    added: float = field(default_factory=time.time)
    started: float | None = None
    seconds: float = 0.0
    order: int = 0  # the order jobs were added in

    def json(self) -> dict[str, Any]:
        running = self.state == "running" and self.started is not None
        seconds = time.time() - self.started if running else self.seconds  # type: ignore[operator]
        return {"doc_id": self.doc_id, "state": self.state, "error": self.error,
                "seconds": round(seconds, 1), "stages": self.stages}  # fmt: skip


class Jobs:
    def __init__(self, run: Run, stage_names: Callable[[bool], list[str]]) -> None:
        self._run = run
        self._stage_names = stage_names
        self._jobs: dict[str, Job] = {}
        self._line: deque[str] = deque()
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._worker: threading.Thread | None = None
        self._added = itertools.count()

    def busy(self) -> str | None:
        """The report being built, else the first one waiting, if any."""
        with self._lock:
            running = [j.doc_id for j in self._jobs.values() if j.state == "running"]
            return (running or list(self._line) or [None])[0]

    def get(self, doc_id: str) -> Job | None:
        return self._jobs.get(doc_id)

    def all(self) -> list[Job]:
        """The build running, the line in its order, then the builds that ended, newest first."""
        with self._lock:
            jobs = list(self._jobs.values())
            line = list(self._line)
        running = [j for j in jobs if j.state == "running"]
        ended = sorted((j for j in jobs if j.state not in WAITING), key=lambda j: -j.order)
        return running + [self._jobs[d] for d in line] + ended

    def add(self, doc_id: str, gates: bool = False) -> Job:
        """Put a report in line; the same job while it waits or is being built."""
        with self._lock:
            job = self._jobs.get(doc_id)
            if job is not None and job.state in WAITING:
                return job
            stages = [{"name": n, "state": "pending", "seconds": None}
                      for n in self._stage_names(gates)]  # fmt: skip
            job = self._jobs[doc_id] = Job(doc_id, stages, gates, order=next(self._added))
            self._line.append(doc_id)
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._loop, daemon=True, name="builds")
                self._worker.start()
            self._wake.notify()
        return job

    def cancel(self, doc_id: str) -> Job:
        """Take a waiting report out of line. Raises Busy while it is being built and KeyError
        when it is not in line."""
        with self._lock:
            job = self._jobs.get(doc_id)
            if job is None or job.state not in WAITING:
                raise KeyError(doc_id)
            if job.state == "running":
                raise Busy(f"{doc_id} is being built; it can be removed once it is done")
            self._line.remove(doc_id)
            job.state = "cancelled"
        return job

    def _loop(self) -> None:
        while True:
            with self._lock:
                while not self._line:
                    self._wake.wait()
                job = self._jobs[self._line.popleft()]
                job.state, job.started = "running", time.time()
            self._work(job)

    def _work(self, job: Job) -> None:
        began: dict[str, float] = {}

        def on_stage(name: str, state: str) -> None:
            stage = next((s for s in job.stages if s["name"] == name), None)
            if stage is None:
                return
            if state == "running":
                began[name] = time.time()
            else:
                stage["seconds"] = round(time.time() - began.get(name, time.time()), 1)
            stage["state"] = state

        try:
            self._run(job.doc_id, job.gates, on_stage)
        except Exception as e:  # a failed build fails its job; the line goes on
            job.error = str(e)
            job.state = "failed"
        else:
            job.state = "done"
        finally:
            job.seconds = time.time() - (job.started or job.added)
