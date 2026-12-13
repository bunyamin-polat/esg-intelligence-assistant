"""What every document stage shares: each report runs on its own, and one run at a time.

- `each_document()` runs a stage's work report by report. A report that fails (a broken PDF, a
  scanned one without text, an answer the model never gives) is reported and skipped; the
  others go on, and the stage exits with 1 at the end so the failure is not silent. With one
  report there is nothing else to go on with, so its error is raised as it is: an upload's
  screen then says what went wrong.
- `only_run()` holds a lock per stage while it writes its outputs, so two runs of the same
  stage (`make pipeline` and an Airflow run, or a run and an upload) cannot write the same
  files at once; the second one stops and says why.
"""

from __future__ import annotations

import fcntl
import sys
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from pathlib import Path

from esg import paths

LOCKS = paths.PROCESSED / ".locks"


def each_document(docs: Iterable[str], work: Callable[[str], None]) -> int:
    """`work(doc_id)` for every report; 0 when all succeed, else 1 after all were tried."""
    docs = list(docs)
    if len(docs) == 1:
        work(docs[0])
        return 0
    failed = []
    for doc_id in docs:
        try:
            work(doc_id)
        except Exception as e:  # one bad report must not stop the others
            failed.append(doc_id)
            print(f"{doc_id}: failed, {type(e).__name__}: {e}", file=sys.stderr)
    if failed:
        print(f"{len(failed)} of {len(docs)} reports failed: {', '.join(failed)}", file=sys.stderr)
    return 1 if failed else 0


class StageBusy(RuntimeError):
    """Another run of the stage is writing its outputs."""


@contextmanager
def only_run(stage: str, locks: Path | None = None) -> Generator[None]:
    """Hold the stage's lock while the block runs; raises StageBusy if another run holds it.
    The lock goes with the process, so a run that crashes never leaves it behind."""
    locks = locks or LOCKS
    locks.mkdir(parents=True, exist_ok=True)
    with (locks / f"{stage}.lock").open("w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StageBusy(
                f"another run of the {stage} stage is writing its outputs; try again when it ends"
            ) from None
        yield
