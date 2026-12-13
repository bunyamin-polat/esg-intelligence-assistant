"""What every document stage shares: each report runs on its own, and one run at a time.

- `each_document()` runs a stage's work report by report. A report that fails (a broken PDF, a
  scanned one without text, an answer the model never gives) is reported and skipped; the
  others go on, and the stage exits with 1 at the end so the failure is not silent. With one
  report there is nothing else to go on with, so its error is raised as it is: an upload's
  screen then says what went wrong.
- `only_run()` holds a lock per stage while it writes its outputs, so two runs of the same
  stage (`make pipeline` and an Airflow run, or a run and an upload) cannot write the same
  files at once; the second one stops and says why.
- `code_fingerprint()` is the part of a report's fingerprint that stands for the stage's code.
  It covers what the code does, not how it is written or run: a new comment, a reformatted
  line or a change to `main()` does not redo reports whose model calls cost money.
"""

from __future__ import annotations

import ast
import fcntl
import hashlib
import sys
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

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


def without_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    first = body[0] if body else None
    is_doc = (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    )
    return body[1:] if is_doc else body


def is_entry_point(node: ast.stmt) -> bool:
    """`def main(...)` or `if __name__ == "__main__":`, which only pick the reports and run them."""
    if isinstance(node, ast.FunctionDef) and node.name == "main":
        return True
    return isinstance(node, ast.If) and "__name__" in ast.unparse(node.test)


def code_fingerprint(*modules: ModuleType) -> str:
    """A hash of what the modules' code does: their syntax trees without docstrings, comments,
    layout and the entry point (`main`, `if __name__ == "__main__"`). The entry point only
    selects reports and runs the stage's functions on them, so it never changes an output; a
    stage keeps whatever shapes its outputs out of `main`. The tree's form follows the Python
    version, which the project pins (3.12)."""
    digest = hashlib.sha256()
    for module in modules:
        tree = ast.parse(Path(module.__file__ or "").read_text(encoding="utf-8"))
        tree.body = [n for n in without_docstring(tree.body) if not is_entry_point(n)]
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                node.body = without_docstring(node.body) or [ast.Pass()]
        digest.update(ast.dump(tree, annotate_fields=False).encode())
    return digest.hexdigest()
