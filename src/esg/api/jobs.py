"""Reports being built in the background of the app, one at a time.

An upload (or a catalogued report not processed yet) runs the build stages for its one report
from a thread of the app (`esg.pipeline.run_document`), each stage in its own process and those
that need only finished stages at the same time. The screen asks for the job's state every few
seconds: each stage pending, running, done or failed, with its seconds.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

Run = Callable[[str, Callable[[str, str], None]], None]


class Busy(Exception):
    """Another report is being built."""


@dataclass
class Job:
    doc_id: str
    stages: list[dict[str, Any]]
    state: str = "running"  # running, done or failed
    error: str = ""
    started: float = field(default_factory=time.time)
    seconds: float = 0.0

    def json(self) -> dict[str, Any]:
        seconds = time.time() - self.started if self.state == "running" else self.seconds
        return {"doc_id": self.doc_id, "state": self.state, "error": self.error,
                "seconds": round(seconds, 1), "stages": self.stages}  # fmt: skip


class Jobs:
    def __init__(self, run: Run, stage_names: Callable[[], list[str]]) -> None:
        self._run = run
        self._stage_names = stage_names
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def busy(self) -> str | None:
        """The report being built, if any."""
        with self._lock:
            return next((j.doc_id for j in self._jobs.values() if j.state == "running"), None)

    def get(self, doc_id: str) -> Job | None:
        return self._jobs.get(doc_id)

    def all(self) -> list[Job]:
        return sorted(self._jobs.values(), key=lambda j: -j.started)

    def start(self, doc_id: str) -> Job:
        """Build a report in a thread; raises Busy while another report is being built."""
        with self._lock:
            running = next((j for j in self._jobs.values() if j.state == "running"), None)
            if running:
                raise Busy(f"{running.doc_id} is being processed; try again when it is done")
            stages = [{"name": n, "state": "pending", "seconds": None} for n in self._stage_names()]
            job = self._jobs[doc_id] = Job(doc_id, stages)
        threading.Thread(target=self._work, args=(job,), daemon=True, name=f"job-{doc_id}").start()
        return job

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
            self._run(job.doc_id, on_stage)
        except Exception as e:
            job.error = str(e)
            job.state = "failed"
        else:
            job.state = "done"
        finally:
            job.seconds = time.time() - job.started
