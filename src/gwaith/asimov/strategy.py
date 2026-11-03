"""A strategy which expands a gwaith global fit into a graph of asimov analyses.

gwaith already knows the shape of a round-robin (blocked Gibbs) fit: which
components run in which round, which files each step reads and writes, and so
which step has to wait for which. This module turns that graph into documents
which asimov applies, so asimov, and not gwaith, schedules, monitors and
retries the steps.

Importing this module imports asimov. Nothing else in gwaith imports it; asimov
loads it through the ``asimov.strategies`` entry point.

A blueprint selects it with::

    kind: analysis
    name: globalfit
    strategy:
      type: round-robin
      config-files:            # gwaith's existing configuration files
        - config_files/workflow.yaml
        - config_files/central.yaml
        - ...
      rounds: 12               # optional: overrides workflow.rounds
      subject-prefix: fit-     # optional: default is "<name>-"
      typed: true              # optional: see below

One subject is made for each stream of the fit (``central``, ``noise`` and each
component), and one analysis for each step: ``fit-r003`` in a component's
subject, ``combined-residual-r003`` and ``prep-<component>-r003`` in
``central``, and so on. Each analysis runs the step's command with the paths of
the files which other steps make replaced by ``{inputs.<file>}`` and
``{outputs.<file>}``, so each step writes in its own run directory and reads
what the steps it needs have written. Files which are not made by a step (the
input data, and the initial priors) are used where they are.

A step which runs one of gwaith's own tools uses the asimov pipeline for that tool
(``pipeline: gwaith-fit-sine`` with ``arguments``; see :mod:`gwaith.asimov.pipelines`),
which fixes the executable, so the project does not have to allow arbitrary commands.
A step which runs anything else (a fitter of the user's own, named in the
configuration) is a ``command``, which the project must allow. ``typed: false`` makes
every step a command.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

from asimov.strategies import Strategy, StrategyContext, StrategyError

from gwaith.config import GwaithConfigParser
from gwaith.workflow import GwaithFile, GwaithNode, GwaithWorkflow, build_workflow
from gwaith.workflow.generator import _DEFAULT_DATASET, _DEFAULT_PSD_DATASET

from .pipelines import TOOL_PIPELINES

#: The options of the ``strategy:`` block.
OPTIONS = frozenset({"type", "config-files", "rounds", "subject-prefix", "typed"})

_MEMORY = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGT]?)i?B?\s*$", re.IGNORECASE)
_MEGABYTES = {"": 1.0, "K": 1 / 1024, "M": 1.0, "G": 1024.0, "T": 1024.0 * 1024.0}


def _placeholder(kind: str, uid: str) -> str:
    if any(character in uid for character in "{}."):
        raise StrategyError(f"The file '{uid}' cannot be named in a command: it has a '.', '{{' or '}}'.")
    return "{" + f"{kind}.{uid}" + "}"


def _memory_megabytes(resources: dict[str, Any]) -> int | None:
    """The memory a step asks for, in megabytes, from ``memory_mb`` or ``memory`` ("2G")."""
    if resources.get("memory_mb") is not None:
        return int(resources["memory_mb"])
    found = _MEMORY.match(str(resources["memory"])) if resources.get("memory") is not None else None
    if not found:
        return None
    return int(float(found.group(1)) * _MEGABYTES[found.group(2).upper()])


def scheduler_request(resources: dict[str, Any]) -> dict[str, Any]:
    """
    What a step asks of the scheduler, in the terms of asimov's ``scheduler:`` block.

    Only cpus and memory carry over; asimov's command pipeline has no walltime. Memory
    is given with its unit (``"2048MB"``): asimov's Slurm scheduler refuses a bare number.
    """
    asked: dict[str, Any] = {}
    if resources.get("cpus") is not None:
        asked["request cpus"] = int(resources["cpus"])
    memory = _memory_megabytes(resources)
    if memory is not None:
        asked["request memory"] = f"{memory}MB"
    return asked


def analysis_name(node: GwaithNode) -> str:
    """
    A readable name for a step, which is the same every time and is different
    from every other step of its subject: ``fit-r003``, ``prep-sine-low-band-r003``.

    gwaith names a step ``node_<stream>_<round>_<kind>``; the stream is the
    subject, so what is left is ``<round>_<kind>``, written ``<kind>-<round>``.
    """
    from gwaith.workflow.helpers import _safe_token

    prefix = f"node_{_safe_token(node.stream)}_"
    rest = node.uid[len(prefix):] if node.uid.startswith(prefix) else ""
    round_token, _, kind = rest.partition("_")
    if not kind:
        return node.uid.replace("_", "-")
    return f"{kind.replace('_', '-')}-{round_token}"


class _Graph:
    """What the documents are made from: the workflow's nodes and files, by uid."""

    def __init__(self, workflow: GwaithWorkflow, group: str, prefix: str, typed: bool = True):
        self.workflow = workflow
        self.group = group
        self.prefix = prefix
        self.typed = typed
        self.files: dict[str, GwaithFile] = {f.uid: f for f in workflow.files}
        self.nodes: dict[str, GwaithNode] = {n.uid: n for n in workflow.nodes}
        self.names = {uid: analysis_name(node) for uid, node in self.nodes.items()}

        seen: dict[tuple[str, str], str] = {}
        for uid, node in self.nodes.items():
            key = (node.stream, self.names[uid])
            if key in seen:
                raise StrategyError(
                    f"The steps '{seen[key]}' and '{uid}' would both be called "
                    f"'{key[1]}' in the subject '{self.subject(node.stream)}'."
                )
            seen[key] = uid

    def subject(self, stream: str) -> str:
        return f"{self.prefix}{stream}"

    def producer(self, file_uid: str) -> str | None:
        """The ``subject/name`` of the analysis which makes a file, or None if no step does."""
        node = self.nodes.get(self.files[file_uid].produced_by or "")
        if node is None:
            return None
        return f"{self.subject(node.stream)}/{self.names[node.uid]}"

    def needs(self, file_uids: list[str]) -> list[str]:
        return sorted({p for uid in file_uids if (p := self.producer(uid)) is not None})

    def reference(self, file_uid: str) -> str:
        """
        How a command names a file it reads: ``{inputs.<file>}`` if a step makes it, or its
        path if none does.

        A component which never runs (it skips the rounds there are, or runs only every few
        rounds) has only its initial prior to give as its last parameters.
        """
        file = self.files[file_uid]
        return _placeholder("inputs", file_uid) if file.produced_by else file.local_path


def _outputs(produced: list[GwaithFile], who: str, typed: bool = False) -> dict[str, Any]:
    """
    ``{file uid: file name}``, the file name being relative to the run directory.

    For a typed pipeline each is ``{path: file name, kind: the kind of file}``, which is
    what lets the pipeline check that a step makes what its tool makes.
    """
    outputs: dict[str, Any] = {}
    seen: dict[str, str] = {}
    for file in produced:
        name = Path(file.local_path).name
        if name in seen:
            raise StrategyError(f"{who} would write '{name}' for both '{seen[name]}' and '{file.uid}'.")
        seen[name] = file.uid
        outputs[file.uid] = {"path": name, "kind": file.kind} if typed else name
    return outputs


def _tool_fields(command: list[str], graph: _Graph) -> dict[str, Any]:
    """
    How an analysis says what to run: for one of gwaith's tools, its pipeline and the
    arguments; for anything else (a tool of the user's own), the command.
    """
    pipeline = TOOL_PIPELINES.get(command[0]) if graph.typed else None
    if pipeline is None:
        return {"command": command}
    return {"pipeline": pipeline, "arguments": command[1:]}


def _node_command(node: GwaithNode, graph: _Graph) -> list[str]:
    """
    The command of a step, with the paths of the files which steps make
    replaced by placeholders.

    A path is replaced when it is a word of its own, which is how gwaith writes
    every one of them. If one is left inside a longer word the command could
    not be run in a run directory of its own, so that is refused, not guessed at.
    """
    produced = {graph.files[uid].local_path: graph.files[uid] for uid in node.produces}
    consumed = {
        graph.files[uid].local_path: graph.files[uid]
        for uid in node.uses
        if graph.files[uid].produced_by
    }
    command = []
    for word in (str(part) for part in node.command):
        if word in produced:
            command.append(_placeholder("outputs", produced[word].uid))
        elif word in consumed:
            command.append(_placeholder("inputs", consumed[word].uid))
        else:
            command.append(word)

    paths = list(produced) + list(consumed)
    for word in command:
        if any(path in word for path in paths):
            raise StrategyError(
                f"The command of '{node.uid}' has a word which holds the path of a file which a step "
                f"makes, but is not only that path: '{word}'."
            )
    return command


def _node_document(node: GwaithNode, graph: _Graph) -> dict[str, Any]:
    fields = _tool_fields(_node_command(node, graph), graph)
    document: dict[str, Any] = {
        "kind": "analysis",
        "name": graph.names[node.uid],
        "event": graph.subject(node.stream),
        **fields,
        "outputs": _outputs([graph.files[uid] for uid in node.produces], node.uid, "pipeline" in fields),
        "needs": graph.needs(list(node.uses)),
        "status": "ready",
        "round": node.round_index,
        "stream": node.stream,
    }
    scheduler = scheduler_request(node.resources or {})
    if scheduler:
        document["scheduler"] = scheduler
    return document


def _final_documents(graph: _Graph) -> list[dict[str, Any]]:
    """
    The steps after the last round. gwaith writes these as scripts and not as
    nodes: consolidate the last parameters of each component, and estimate the
    noise once more from the last residual.
    """
    workflow = graph.workflow
    documents: list[dict[str, Any]] = []

    # What these steps read depends on which round is the last, so they are named for it:
    # with more rounds, applying again adds new ones for the new last round, and leaves the
    # old ones (which asimov would skip as existing) to be what they were.
    last = max(workflow.rounds - 1, 0)
    params = {stream: uid for stream, uid in workflow.final_params.items() if uid is not None}
    command = ["gwaith_consolidate_params", "--round", str(last)]
    for stream, uid in params.items():
        command += ["--module-param", f"{stream}={graph.reference(uid)}"]
    command += ["--output", "{outputs.consolidated_params}"]
    fields = _tool_fields(command, graph)
    documents.append(
        {
            "kind": "analysis",
            "name": f"consolidate-params-r{last:03d}",
            "event": graph.subject("central"),
            **fields,
            "outputs": {
                "consolidated_params": (
                    {"path": "final_consolidated_params.yaml", "kind": "consolidated_params"}
                    if "pipeline" in fields
                    else "final_consolidated_params.yaml"
                )
            },
            "needs": graph.needs(list(params.values())),
            "status": "ready",
            "stream": "central",
        }
    )

    if workflow.final_noise_file is not None:
        residual = graph.files[workflow.final_residual_file]
        noise = graph.files[workflow.final_noise_file]
        fields = _tool_fields(
            [
                "gwaith_estimate_psd",
                "--data", graph.reference(residual.uid),
                "--data-dataset", residual.dataset or _DEFAULT_DATASET,
                "--output", "{outputs.final_noise}",
                "--output-dataset", noise.dataset or _DEFAULT_PSD_DATASET,
            ],
            graph,
        )
        name = Path(noise.local_path).name
        documents.append(
            {
                "kind": "analysis",
                "name": f"final-noise-r{last:03d}",
                "event": graph.subject("noise"),
                **fields,
                "outputs": {"final_noise": {"path": name, "kind": "psd"} if "pipeline" in fields else name},
                "needs": graph.needs([residual.uid]),
                "status": "ready",
                "stream": "noise",
            }
        )
    return documents


def graph_documents(
    workflow: GwaithWorkflow, group: str, prefix: str | None = None, typed: bool = True
) -> list[dict[str, Any]]:
    """
    The documents which make a built workflow in asimov: a subject for each
    stream, then an analysis for each step and for each of the last steps.

    Parameters
    ----------
    workflow : GwaithWorkflow
        The workflow, as ``gwaith.workflow.build_workflow`` makes it.
    group : str
        The name of the blueprint, which names the group.
    prefix : str, optional
        What each subject's name starts with. Default ``"<group>-"``.
    typed : bool, optional
        Run the steps of gwaith's own tools with the pipelines for them (default), or as
        commands, which the project must then allow. A tool of the user's own is always a command.
    """
    graph = _Graph(workflow, group, f"{group}-" if prefix is None else prefix, typed)
    documents: list[dict[str, Any]] = [
        {"kind": "event", "name": graph.subject(stream.uid)} for stream in workflow.streams
    ]
    documents += [_node_document(node, graph) for node in workflow.nodes]
    documents += _final_documents(graph)
    return documents


class RoundRobinStrategy(Strategy):
    """Expand a gwaith round-robin global fit into subjects and analyses. See the module."""

    name = "round-robin"

    def validate(self, spec: dict[str, Any]) -> None:
        unknown = set(spec) - OPTIONS
        if unknown:
            raise StrategyError(
                f"Unknown option(s) for round-robin: {', '.join(sorted(unknown))}. "
                f"The options are: {', '.join(sorted(OPTIONS - {'type'}))}."
            )
        files = spec.get("config-files")
        if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
            raise StrategyError("'config-files' must be a list of gwaith configuration files.")
        missing = [f for f in files if not Path(f).expanduser().is_file()]
        if missing:
            raise StrategyError(
                f"These configuration files were not found (paths are taken from the directory "
                f"asimov is run in): {', '.join(missing)}."
            )
        rounds = spec.get("rounds")
        if rounds is not None and (isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 1):
            raise StrategyError(f"'rounds' must be a whole number of at least 1, not {rounds!r}.")
        prefix = spec.get("subject-prefix")
        if prefix is not None and not isinstance(prefix, str):
            raise StrategyError("'subject-prefix' must be a string.")
        if "typed" in spec and not isinstance(spec["typed"], bool):
            raise StrategyError("'typed' must be true or false.")

    def workflow(self, spec: dict[str, Any], group: str) -> GwaithWorkflow:
        """Build the workflow which a ``strategy:`` block describes."""
        arguments = argparse.Namespace(config_files=[str(Path(f).expanduser()) for f in spec["config-files"]])
        try:
            parser = GwaithConfigParser(arguments)
            if spec.get("rounds") is not None:
                parser.data.setdefault("workflow", {})["rounds"] = spec["rounds"]
            # (Nothing is written here: the directory only gives the files their paths,
            # which are then replaced. See _node_command.)
            return build_workflow(parser, workflow_name=group, workflow_dir=str(Path.cwd() / f".gwaith-{group}"))
        except StrategyError:
            raise
        except Exception as error:
            raise StrategyError(f"The gwaith workflow could not be built: {error}") from error

    def expand(self, blueprint: dict[str, Any], context: StrategyContext) -> list[dict[str, Any]]:
        spec = blueprint["strategy"]
        group = blueprint["name"]
        return graph_documents(
            self.workflow(spec, group), group, spec.get("subject-prefix"), spec.get("typed", True)
        )
