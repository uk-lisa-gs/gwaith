"""asimov pipelines for gwaith's tools.

asimov's command pipeline runs whatever command a blueprint gives it, so a
project has to allow that (``[pipelines.command] enabled``), and it knows nothing
about what the command makes. These pipelines are for the tools which gwaith
provides. Each one fixes the executable, so a project which has not allowed
arbitrary commands can still run them; says which kinds of file it makes, so
that a step wired up wrongly is refused when it is built and not when it has
failed; and counts a step as complete when what it wrote can be read, not only
when it exists.

The arguments still come from the blueprint, as they do for any analysis, and
the tools write where they are told: fixing the executable limits what can be
run, not what a tool can be asked to do. A project which cannot trust whoever
writes its blueprints should not run them.

An analysis uses one of these with ``pipeline`` and ``arguments``::

    kind: analysis
    name: fit-r003
    pipeline: gwaith-fit-sine
    arguments: [--data-file, "{inputs.file_x_input_data}", --output-signal, "{outputs.file_x_signal}", ...]
    outputs:
      file_x_signal: {path: round_003_x_signal.hdf, kind: signal}
      file_x_likelihood: {path: round_003_x_likelihood.yaml, kind: likelihood}

Importing this module imports asimov; asimov loads it through the
``asimov.pipelines`` entry points (see ``pyproject.toml``).
"""
from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any

import h5py
import yaml
from asimov.pipelines.command import CommandError, CommandPipeline

_HDF5 = (".hdf", ".hdf5", ".h5")
_YAML = (".yaml", ".yml")


def readable(path: str | Path) -> bool:
    """
    Whether a file a tool wrote can be read: an HDF5 file which holds a dataset, a
    YAML file which holds something. Any other file is as good as it exists.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        if suffix in _HDF5:
            found: list[str] = []
            with h5py.File(path, "r") as handle:
                handle.visititems(
                    lambda name, item: found.append(name) if isinstance(item, h5py.Dataset) else None
                )
            return bool(found)
        if suffix in _YAML:
            with open(path, encoding="utf-8") as handle:
                return bool(yaml.safe_load(handle))
    except (OSError, ValueError, yaml.YAMLError):
        return False
    return True


class GwaithToolPipeline(CommandPipeline):
    """
    Run one of gwaith's tools. A subclass names the tool and what it makes.

    Attributes
    ----------
    executable : str
        What is run. The first word of the command, which a blueprint cannot change.
    required_output_kinds : frozenset of str
        The kinds of output (``kind`` in an ``outputs`` entry) which every analysis
        of this pipeline must declare.
    allowed_output_kinds : frozenset of str, optional
        The kinds it may declare. None allows any.
    default_resources : dict
        What it asks the scheduler for, unless the analysis's ``scheduler`` block
        says otherwise, in asimov's generic terms (``cpus``, and ``memory`` with its
        unit, as ``"2048MB"``: asimov's Slurm scheduler refuses a bare number).
    """

    # The executable is fixed by the class, not given by the ledger, so the
    # project's [pipelines.command] section is not consulted.
    arbitrary_command = False

    executable: str = ""
    required_output_kinds: frozenset[str] = frozenset()
    allowed_output_kinds: frozenset[str] | None = None
    default_resources: dict[str, Any] = {"cpus": 1, "memory": "2048MB"}

    def command_template(self) -> list[str]:
        arguments = self.production.meta.get("arguments", [])
        if isinstance(arguments, str):
            arguments = shlex.split(arguments)
        if not isinstance(arguments, (list, tuple)):
            raise CommandError(
                f"{self.production.name}: 'arguments' must be a list of words, not "
                f"{type(arguments).__name__}."
            )
        return [self.executable, *(str(word) for word in arguments)]

    def check_outputs(self) -> dict[str, dict[str, Any]]:
        """
        Check that the outputs the analysis declares are what this tool makes.

        Returns
        -------
        dict
            The output declarations.

        Raises
        ------
        CommandError
            If a kind this tool makes is not declared, or one it does not make is.
        """
        specs = self.output_specs()
        kinds = {spec.get("kind") for spec in specs.values()}
        who = f"{self.production.name} ({self.name})"
        missing = sorted(self.required_output_kinds - kinds)
        if missing:
            raise CommandError(
                f"{who} must declare outputs of kind {', '.join(missing)}, "
                f"as {{path: ..., kind: ...}}; it declares {sorted(map(str, kinds)) or 'none'}."
            )
        if self.allowed_output_kinds is not None:
            unexpected = sorted(str(kind) for kind in kinds - self.allowed_output_kinds)
            if unexpected:
                raise CommandError(
                    f"{who} makes outputs of kind {', '.join(sorted(self.allowed_output_kinds))}, "
                    f"not {', '.join(unexpected)}."
                )
        return specs

    def build_dag(self, user=None, dryrun=False):
        self.check_outputs()
        return super().build_dag(user=user, dryrun=dryrun)

    def command_succeeded(self) -> bool:
        """What the tool wrote can be read, and not only exists."""
        for name, path in self.output_paths().items():
            if not readable(path):
                self.logger.warning(
                    f"{self.production.name}: the output '{name}' ({path}) exists but cannot be read."
                )
                return False
        return True

    def _resources(self) -> dict[str, Any]:
        resources = dict(self.default_resources)
        resources.update(super()._resources())
        return resources


class FitSine(GwaithToolPipeline):
    """Fit sine waves (``gwaith_fit_sine``): a signal and the parameters it was made from."""

    name = "gwaith-fit-sine"
    executable = "gwaith_fit_sine"
    required_output_kinds = frozenset({"signal", "likelihood"})
    allowed_output_kinds = frozenset({"signal", "likelihood"})


class FitOffset(GwaithToolPipeline):
    """Fit a constant offset (``gwaith_fit_offset``)."""

    name = "gwaith-fit-offset"
    executable = "gwaith_fit_offset"
    required_output_kinds = frozenset({"signal", "likelihood"})
    allowed_output_kinds = frozenset({"signal", "likelihood"})


class FitSineGaussian(GwaithToolPipeline):
    """Fit sine-Gaussian components (``gwaith_fit_sine_gaussian``)."""

    name = "gwaith-fit-sine-gaussian"
    executable = "gwaith_fit_sine_gaussian"
    required_output_kinds = frozenset({"signal", "likelihood"})
    allowed_output_kinds = frozenset({"signal", "likelihood"})
    default_resources = {"cpus": 1, "memory": "4096MB"}


class EstimatePsd(GwaithToolPipeline):
    """Estimate the noise spectrum of a residual (``gwaith_estimate_psd``)."""

    name = "gwaith-estimate-psd"
    executable = "gwaith_estimate_psd"
    required_output_kinds = frozenset({"psd"})
    allowed_output_kinds = frozenset({"psd"})


class SubtractSignals(GwaithToolPipeline):
    """
    Subtract signals from the data (``gwaith_subtract_signals``): the data a
    component is fitted to next, or the residual of everything fitted.
    """

    name = "gwaith-subtract-signals"
    executable = "gwaith_subtract_signals"
    allowed_output_kinds = frozenset({"input_data", "combined_residual"})


class ConsolidateParams(GwaithToolPipeline):
    """Gather the last parameters of every component (``gwaith_consolidate_params``)."""

    name = "gwaith-consolidate-params"
    executable = "gwaith_consolidate_params"
    required_output_kinds = frozenset({"consolidated_params"})
    allowed_output_kinds = frozenset({"consolidated_params"})


class Copy(GwaithToolPipeline):
    """
    Copy a file (``cp``). The first preparation of each component's data has no
    other signals to subtract yet, and gwaith copies the data.
    """

    name = "gwaith-copy"
    executable = "cp"
    required_output_kinds = frozenset({"input_data"})
    allowed_output_kinds = frozenset({"input_data"})


#: The pipelines, by the executable of the command they replace.
PIPELINES: dict[str, type[GwaithToolPipeline]] = {
    cls.executable: cls
    for cls in (
        FitSine,
        FitOffset,
        FitSineGaussian,
        EstimatePsd,
        SubtractSignals,
        ConsolidateParams,
        Copy,
    )
}

#: The name of the pipeline which replaces each executable's command.
TOOL_PIPELINES: dict[str, str] = {executable: cls.name for executable, cls in PIPELINES.items()}


def register() -> None:
    """
    Make these pipelines known to asimov.

    asimov does this itself through the ``asimov.pipelines`` entry points. It cannot when
    this module is imported before ``asimov.pipelines`` is: importing the command pipeline
    (above) then starts asimov's loop over the entry points, which finds this module only
    half imported, and the pipelines would silently be missing from that process. Registering
    them here as well is harmless when asimov has done it (it is the same class).
    """
    from asimov.pipelines import known_pipelines

    for cls in PIPELINES.values():
        known_pipelines.setdefault(cls.name, cls)


register()
