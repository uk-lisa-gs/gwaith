"""Compare a fit run through asimov with the same fit run by gwaith's bash workflow.

``compare_workflow_results.py`` checks the recovered parameters against the truth. This checks
the two ways of running the fit against *each other*: for every step, the file which the asimov
analysis wrote must be the file which the bash workflow wrote for the same step.

The pairs are made from the strategy itself, so a step which asimov did not run, or whose
output is missing, is reported as such.

Example, after ``run_workflow.sh`` and ``run_with_asimov.sh``::

    python compare_asimov_run.py --bash-dir workflow_out --project asimov_project \\
        --config-files config_files/*.yaml
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import yaml

from gwaith import add_gwaith_common_options, init_logging
from gwaith.asimov.strategy import graph_documents
from gwaith.config import GwaithConfigParser
from gwaith.workflow import build_workflow

logger = logging.getLogger("gwaith.examples.compare_asimov_run")


def difference_yaml(first: Any, second: Any, rtol: float, atol: float, path: str = "") -> list[str]:
    """What differs between two parsed YAML documents; numbers are compared to a tolerance."""
    if isinstance(first, dict) and isinstance(second, dict):
        problems = []
        for key in sorted(set(first) | set(second), key=str):
            if key not in first or key not in second:
                problems.append(f"{path}/{key}: only in the {'bash' if key in first else 'asimov'} file")
            else:
                problems += difference_yaml(first[key], second[key], rtol, atol, f"{path}/{key}")
        return problems
    if isinstance(first, list) and isinstance(second, list):
        if len(first) != len(second):
            return [f"{path}: {len(first)} entries against {len(second)}"]
        return [
            problem
            for index, (a, b) in enumerate(zip(first, second, strict=True))
            for problem in difference_yaml(a, b, rtol, atol, f"{path}[{index}]")
        ]
    numbers = (int, float)
    if isinstance(first, numbers) and isinstance(second, numbers) and not isinstance(first, bool):
        if not np.isclose(first, second, rtol=rtol, atol=atol):
            return [f"{path}: {first!r} against {second!r}"]
        return []
    return [] if first == second else [f"{path}: {first!r} against {second!r}"]


def difference_hdf5(first: Path, second: Path, rtol: float, atol: float) -> list[str]:
    """What differs between two HDF5 files: their datasets, compared to a tolerance."""
    problems: list[str] = []

    def datasets(handle):
        found = {}
        handle.visititems(lambda name, item: found.__setitem__(name, item) if isinstance(item, h5py.Dataset) else None)
        return found

    with h5py.File(first, "r") as a, h5py.File(second, "r") as b:
        left, right = datasets(a), datasets(b)
        for name in sorted(set(left) | set(right)):
            if name not in left or name not in right:
                problems.append(f"{name}: only in the {'bash' if name in left else 'asimov'} file")
                continue
            x, y = left[name][()], right[name][()]
            if getattr(x, "shape", None) != getattr(y, "shape", None):
                problems.append(f"{name}: shape {getattr(x, 'shape', None)} against {getattr(y, 'shape', None)}")
            elif not np.allclose(x, y, rtol=rtol, atol=atol, equal_nan=True):
                worst = float(np.max(np.abs(np.asarray(x, dtype=float) - np.asarray(y, dtype=float))))
                problems.append(f"{name}: largest difference {worst:.3e}")
    return problems


def difference(first: Path, second: Path, rtol: float, atol: float) -> list[str]:
    if first.suffix in (".yaml", ".yml"):
        return difference_yaml(yaml.safe_load(first.read_text()), yaml.safe_load(second.read_text()), rtol, atol)
    if first.suffix in (".hdf", ".hdf5", ".h5"):
        return difference_hdf5(first, second, rtol, atol)
    return [] if first.read_bytes() == second.read_bytes() else ["the files differ"]


def pairs(workflow, group: str, bash_dir: Path, working: Path):
    """``(label, bash file, asimov file)`` for each output of each analysis the strategy makes."""
    files = {file.uid: file for file in workflow.files}
    for document in graph_documents(workflow, group):
        if document["kind"] != "analysis":
            continue
        label = f"{document['event']}/{document['name']}"
        rundir = working / document["event"] / document["name"]
        for name, spec in document["outputs"].items():
            # (An output is a file name, or {path, kind} for a step run by a gwaith pipeline.)
            relative = spec["path"] if isinstance(spec, dict) else spec
            # (A step's outputs are files of the graph; the last steps' are in "final".)
            bash = Path(files[name].local_path) if name in files else bash_dir / "final" / relative
            yield f"{label}:{relative}", bash, rundir / relative


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_gwaith_common_options(parser)
    parser.add_argument("--bash-dir", required=True, help="The --workflow-dir of the bash workflow.")
    parser.add_argument("--project", required=True, help="The asimov project directory.")
    parser.add_argument("--working", help="Where asimov runs analyses (default: <project>/working).")
    parser.add_argument("--group", default="globalfit", help="The name of the blueprint (default: globalfit).")
    parser.add_argument("--config-files", nargs="+", required=True, help="The gwaith configuration files.")
    parser.add_argument("--rounds", type=int, help="The number of rounds, if the asimov run used --rounds.")
    parser.add_argument("--rtol", type=float, default=1e-9)
    parser.add_argument("--atol", type=float, default=1e-12)
    args = parser.parse_args(argv)
    init_logging(args.verbose)

    bash_dir = Path(args.bash_dir).resolve()
    working = Path(args.working) if args.working else Path(args.project) / "working"

    config = GwaithConfigParser(argparse.Namespace(config_files=args.config_files))
    if args.rounds is not None:
        config.data.setdefault("workflow", {})["rounds"] = args.rounds
    # (The directory gives the graph's files the paths which the bash workflow wrote them at.)
    workflow = build_workflow(config, workflow_name=args.group, workflow_dir=str(bash_dir))

    compared = 0
    missing: list[str] = []
    different: list[tuple[str, list[str]]] = []
    for label, bash, asimov in pairs(workflow, args.group, bash_dir, working):
        if not bash.exists() or not asimov.exists():
            missing.append(f"{label}: {'bash' if not bash.exists() else 'asimov'} file missing ({bash if not bash.exists() else asimov})")
            continue
        compared += 1
        problems = difference(bash, asimov, args.rtol, args.atol)
        if problems:
            different.append((label, problems))

    print(f"Compared {compared} files; {len(missing)} missing; {len(different)} differ.")
    for line in missing[:20]:
        print("  missing:", line)
    for label, problems in different[:20]:
        print(f"  differs: {label}")
        for problem in problems[:3]:
            print("     ", problem)
    return 0 if compared and not missing and not different else 1


if __name__ == "__main__":
    sys.exit(main())
