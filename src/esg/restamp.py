"""Accept a code change for a stage's stored outputs, without building them again.

A stage skips a report whose meta records the same inputs: the clean report, settings, prompts
and code. A change to the code that leaves the outputs as they are (moving a function, a
refactor, a new way to fingerprint the code) would still redo every report, and the model calls
of a full rebuild cost dollars. `restamp` writes the current code fingerprint into the stored
metas instead, as `dvc commit` does for DVC.

It is the user's statement that the change does not alter the outputs, so it is never run by
the pipeline. It only touches a report whose other inputs are all unchanged; one with a changed
clean report, setting or prompt is left to be built again. Each restamp is recorded in the meta.

    uv run python -m esg.restamp entities                 # every report the pipeline builds
    uv run python -m esg.restamp summarize --docs amd_fy2021_crr
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

from esg.parsing.parse import select_docs, write_atomic
from esg.pipeline import load_stages
from esg.stages import only_run


def stage_module(name: str) -> ModuleType:
    """The module of a pipeline stage that fingerprints its reports (`inputs`, `OUT_DIR`)."""
    stages = {s.name: s.module for s in load_stages()}
    if name not in stages:
        raise SystemExit(f"unknown stage {name!r}: one of {', '.join(stages)}")
    module = importlib.import_module(stages[name])
    if not hasattr(module, "inputs") or not hasattr(module, "OUT_DIR"):
        raise SystemExit(f"the {name} stage keeps no fingerprints to restamp")
    return module


def restamp(module: ModuleType, doc_id: str, out_dir: Path, clean_dir: Path) -> str:
    """Write the current code fingerprint into one report's meta; returns what was done."""
    path = out_dir / f"{doc_id}.meta.json"
    if not path.exists():
        return "no output, nothing to restamp"
    meta = json.loads(path.read_text(encoding="utf-8"))
    old, new = meta["inputs"], module.inputs(doc_id, clean_dir)
    if old == new:
        return "up to date"
    changed = sorted(k for k in old.keys() | new.keys() if k != "code" and old.get(k) != new.get(k))
    if changed:
        return f"not restamped: {', '.join(changed)} changed, so it is built again"
    meta["inputs"] = new
    meta.setdefault("restamped", []).append({"on": date.today().isoformat(), "code": old["code"]})
    write_atomic(path, json.dumps(meta, indent=2) + "\n")
    return "restamped"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("stage", help="a stage of configs/pipeline.yaml, such as entities")
    args, rest = parser.parse_known_args(argv)
    module = stage_module(args.stage)
    docs = select_docs(rest)
    with only_run(args.stage):
        for doc_id in docs:
            print(f"{doc_id}: {restamp(module, doc_id, module.OUT_DIR, module.CLEAN_DIR)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
