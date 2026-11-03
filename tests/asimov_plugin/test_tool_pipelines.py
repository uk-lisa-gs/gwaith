"""The asimov pipelines for gwaith's tools (gwaith.asimov.pipelines).

These make real asimov analyses in a throwaway project, as asimov's own tests of
its command pipeline do, and are skipped where asimov is not installed.
"""
import configparser
import os
import subprocess
import sys
from unittest.mock import patch

import pytest
import yaml

pytest.importorskip("asimov.pipelines.command")

import h5py  # noqa: E402
from asimov.cli.application import apply_page  # noqa: E402
from asimov.cli.project import make_project  # noqa: E402
from asimov.ledger import YAMLLedger  # noqa: E402
from asimov.pipelines import command as command_module  # noqa: E402
from asimov.pipelines import known_pipelines  # noqa: E402
from asimov.pipelines.command import CommandError, CommandNotAllowed  # noqa: E402
from asimov.scheduler import JobDescription, Slurm  # noqa: E402

from gwaith.asimov.pipelines import (  # noqa: E402
    PIPELINES,
    TOOL_PIPELINES,
    Copy,
    FitSine,
    FitSineGaussian,
    readable,
)
from gwaith.asimov.strategy import scheduler_request  # noqa: E402

EVENT = "kind: event\nname: EvA\ninterferometers: [H1]\n"
FIT = {
    "signal": {"path": "signal.hdf", "kind": "signal"},
    "likelihood": {"path": "params.yaml", "kind": "likelihood"},
}


def gate(**options):
    """A project configuration with the command pipeline's section."""
    parser = configparser.ConfigParser()
    parser.add_section("pipelines.command")
    for key, value in options.items():
        parser.set("pipelines.command", key, value)
    return patch.object(command_module, "config", parser)


def tool(name, pipeline, arguments=(), outputs=None, needs=(), **extra):
    document = {
        "kind": "analysis",
        "name": name,
        "pipeline": pipeline,
        "arguments": list(arguments),
        "outputs": outputs or {},
        **extra,
    }
    if needs:
        document["needs"] = list(needs)
    return document


class Project:
    """An asimov project with one subject, ``EvA``."""

    def __init__(self):
        self.ledger = YAMLLedger(".asimov/ledger.yml")
        self.apply(EVENT, subject=None)

    def apply(self, *documents, subject="EvA"):
        text = "---\n".join(d if isinstance(d, str) else yaml.safe_dump(d) for d in documents)
        with open("blueprint.yaml", "w") as handle:
            handle.write(text)
        return apply_page("blueprint.yaml", event=subject, ledger=self.ledger)

    def pipeline(self, name, make_directory=True):
        analyses = {a.name: a for a in YAMLLedger(".asimov/ledger.yml").get_event("EvA")[0].productions}
        pipeline = analyses[name].pipeline
        if make_directory:
            os.makedirs(pipeline.production.rundir, exist_ok=True)
        return pipeline


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    make_project(name="Test project", root=str(tmp_path), engine="yamlfile")
    return Project()


def write_hdf5(path, datasets=True):
    with h5py.File(path, "w") as handle:
        if datasets:
            handle.create_dataset("timeseries", data=[1.0, 2.0, 3.0])
        else:
            handle.create_group("empty")


def write_outputs(pipeline):
    write_hdf5(pipeline.output_path("signal"))
    with open(pipeline.output_path("likelihood"), "w") as handle:
        yaml.safe_dump({"offset": 1.0}, handle)


class TestRegistration:
    def test_asimov_finds_each_pipeline_by_its_name(self):
        for cls in PIPELINES.values():
            assert known_pipelines[cls.name] is cls

    def test_each_tool_has_one_pipeline_with_a_lower_case_name(self):
        names = [cls.name for cls in PIPELINES.values()]
        assert len(set(names)) == len(names)
        assert all(name == name.lower() and name.startswith("gwaith-") for name in names)
        assert TOOL_PIPELINES == {cls.executable: cls.name for cls in PIPELINES.values()}

    def test_none_of_them_runs_an_arbitrary_command(self):
        assert all(cls.arbitrary_command is False for cls in PIPELINES.values())

    def test_they_are_known_even_if_this_module_is_imported_before_asimovs(self):
        """
        asimov finds them through its entry points, but cannot when this module is imported
        first (it would find it half imported). They register themselves as well. The order
        is the point, so this is a fresh process.
        """
        script = (
            "import gwaith.asimov.pipelines\n"
            "from asimov.pipelines import known_pipelines\n"
            "missing = [n for n in ('gwaith-fit-sine', 'gwaith-copy', 'gwaith-consolidate-params') "
            "if n not in known_pipelines]\n"
            "assert not missing, missing\n"
        )
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, result.stderr[-800:]


class TestBuilding:
    def test_the_executable_is_the_pipelines_and_the_arguments_are_the_blueprints(self, project):
        project.apply(tool("fit", "gwaith-fit-sine", ["--verbose", "--f-low", "1e-5"], FIT))
        pipeline = project.pipeline("fit")
        assert isinstance(pipeline, FitSine)
        assert pipeline.build_dag(dryrun=True) == ["gwaith_fit_sine", "--verbose", "--f-low", "1e-5"]

    def test_a_blueprint_cannot_change_what_is_run(self, project):
        document = tool("fit", "gwaith-fit-sine", ["--verbose"], FIT)
        document["command"] = ["rm", "-rf", "/"]
        project.apply(document)
        assert project.pipeline("fit").build_dag(dryrun=True) == ["gwaith_fit_sine", "--verbose"]

    def test_arguments_may_be_a_string(self, project):
        project.apply(tool("fit", "gwaith-fit-sine", outputs=FIT) | {"arguments": "--verbose --f-low 1e-5"})
        assert project.pipeline("fit").build_dag(dryrun=True)[1:] == ["--verbose", "--f-low", "1e-5"]

    def test_arguments_which_are_not_words_are_refused(self, project):
        project.apply(tool("fit", "gwaith-fit-sine", outputs=FIT) | {"arguments": {"a": 1}})
        with pytest.raises(CommandError, match="arguments"):
            project.pipeline("fit").build_dag(dryrun=True)

    def test_it_needs_no_permission_to_run_commands_but_a_command_does(self, project):
        project.apply(
            tool("fit", "gwaith-fit-sine", ["--verbose"], FIT),
            {"kind": "analysis", "name": "free", "command": ["echo", "hi"]},
        )
        typed, generic = project.pipeline("fit"), project.pipeline("free")
        with gate(enabled="false"):
            assert typed.build_dag(dryrun=True)[0] == "gwaith_fit_sine"
            with pytest.raises(CommandNotAllowed):
                generic.build_dag(dryrun=True)

    def test_inputs_come_from_the_assets_of_the_analyses_it_needs(self, project):
        project.apply(
            tool("offset", "gwaith-fit-offset", [], {
                "sig": {"path": "s.hdf", "kind": "signal"},
                "lik": {"path": "p.yaml", "kind": "likelihood"},
            }),
            tool("sine", "gwaith-fit-sine", ["--priors", "{inputs.lik}"], FIT, needs=["offset"]),
        )
        offset = project.pipeline("offset")
        with open(offset.output_path("lik"), "w") as handle:
            handle.write("a: 1\n")
        sine = project.pipeline("sine")
        assert sine.build_dag(dryrun=True) == ["gwaith_fit_sine", "--priors", offset.output_path("lik")]

    def test_an_input_which_nothing_it_needs_makes_stops_the_build(self, project):
        project.apply(tool("sine", "gwaith-fit-sine", ["--priors", "{inputs.lik}"], FIT))
        with pytest.raises(CommandError, match="lik"):
            project.pipeline("sine").build_dag(dryrun=True)

    def test_a_copy_is_a_copy(self, project):
        project.apply(
            tool("copy", "gwaith-copy", ["/data/in.hdf", "{outputs.data}"], {"data": {"path": "out.hdf", "kind": "input_data"}})
        )
        pipeline = project.pipeline("copy")
        assert isinstance(pipeline, Copy)
        assert pipeline.build_dag(dryrun=True) == ["cp", "/data/in.hdf", pipeline.output_path("data")]


class TestWhatItMakes:
    def test_a_step_which_leaves_out_a_kind_its_tool_makes_is_refused(self, project):
        project.apply(tool("fit", "gwaith-fit-sine", [], {"signal": FIT["signal"]}))
        with pytest.raises(CommandError, match="likelihood"):
            project.pipeline("fit").build_dag(dryrun=True)

    def test_a_step_which_declares_a_kind_its_tool_does_not_make_is_refused(self, project):
        project.apply(tool("fit", "gwaith-fit-sine", [], {**FIT, "extra": {"path": "x.hdf", "kind": "psd"}}))
        with pytest.raises(CommandError, match="psd"):
            project.pipeline("fit").build_dag(dryrun=True)

    def test_an_output_with_no_kind_is_refused(self, project):
        project.apply(tool("fit", "gwaith-fit-sine", [], {"signal": "signal.hdf", "likelihood": "params.yaml"}))
        with pytest.raises(CommandError, match="signal"):
            project.pipeline("fit").build_dag(dryrun=True)

    def test_a_dry_run_is_refused_too_so_a_mistake_is_found_before_anything_runs(self, project):
        project.apply(tool("psd", "gwaith-estimate-psd", [], FIT))
        with pytest.raises(CommandError):
            project.pipeline("psd").build_dag(dryrun=True)


class TestCompletion:
    @pytest.fixture
    def fit(self, project):
        project.apply(tool("fit", "gwaith-fit-sine", [], FIT))
        return project.pipeline("fit")

    def test_it_is_complete_when_what_it_wrote_can_be_read(self, fit):
        assert not fit.detect_completion()
        write_outputs(fit)
        assert fit.detect_completion()

    def test_a_file_which_is_not_hdf5_is_not_complete(self, fit):
        write_outputs(fit)
        with open(fit.output_path("signal"), "wb") as handle:
            handle.write(b"not an hdf5 file")
        assert not fit.detect_completion()

    def test_an_hdf5_file_with_no_dataset_is_not_complete(self, fit):
        write_outputs(fit)
        write_hdf5(fit.output_path("signal"), datasets=False)
        assert not fit.detect_completion()

    @pytest.mark.parametrize("text", ["", "a: [unclosed\n"])
    def test_yaml_which_is_empty_or_broken_is_not_complete(self, fit, text):
        write_outputs(fit)
        with open(fit.output_path("likelihood"), "w") as handle:
            handle.write(text)
        assert not fit.detect_completion()

    def test_a_tool_which_failed_is_not_complete_whatever_it_left(self, fit):
        write_outputs(fit)
        with open(os.path.join(fit.production.rundir, ".asimov-exit-status"), "w") as handle:
            handle.write("3\n")
        assert not fit.detect_completion()

    def test_a_file_of_any_other_kind_is_as_good_as_it_exists(self, tmp_path):
        path = tmp_path / "notes.txt"
        path.write_text("")
        assert readable(path)


class TestReadable:
    def test_hdf5_needs_a_dataset(self, tmp_path):
        write_hdf5(tmp_path / "a.hdf")
        write_hdf5(tmp_path / "b.hdf5", datasets=False)
        assert readable(tmp_path / "a.hdf") and not readable(tmp_path / "b.hdf5")

    def test_yaml_needs_content(self, tmp_path):
        (tmp_path / "a.yaml").write_text("a: 1\n")
        (tmp_path / "b.yml").write_text("")
        assert readable(tmp_path / "a.yaml") and not readable(tmp_path / "b.yml")

    def test_a_file_which_is_missing_is_not_readable(self, tmp_path):
        assert not readable(tmp_path / "gone.hdf") and not readable(tmp_path / "gone.yaml")


class TestResources:
    def test_a_tool_asks_for_its_own_defaults(self, project):
        project.apply(tool("a", "gwaith-fit-sine", [], FIT), tool("b", "gwaith-fit-sine-gaussian", [], FIT))
        assert project.pipeline("a")._resources() == {"cpus": 1, "memory": "2048MB"}
        assert isinstance(project.pipeline("b"), FitSineGaussian)
        assert project.pipeline("b")._resources() == {"cpus": 1, "memory": "4096MB"}

    def test_what_the_analysis_asks_for_replaces_the_default(self, project):
        project.apply(
            tool("a", "gwaith-fit-sine", [], FIT, scheduler={"request memory": "8GB", "accounting group": "ligo.dev"})
        )
        assert project.pipeline("a")._resources() == {"cpus": 1, "memory": "8GB", "accounting_group": "ligo.dev"}

    def test_every_default_memory_has_a_unit(self):
        for cls in PIPELINES.values():
            assert str(cls.default_resources["memory"]).endswith(("MB", "GB")), cls.name


class TestSchedulers:
    """What these ask for must be something asimov's schedulers accept: the local one ignores it."""

    @staticmethod
    def job(**resources):
        return JobDescription(
            executable="/run/command.sh", output="o", error="e", log="l", batch_name="b", **resources
        )

    @pytest.mark.parametrize("cls", list(PIPELINES.values()), ids=lambda cls: cls.name)
    def test_the_defaults_make_a_slurm_script_and_an_htcondor_description(self, cls):
        job = self.job(**cls.default_resources)
        assert "#SBATCH --mem=" in Slurm()._create_batch_script(job.to_slurm())
        assert job.to_htcondor()["request_memory"].endswith("MB")

    def test_what_the_strategy_asks_for_does_too(self):
        asked = scheduler_request({"cpus": 1, "memory": "2G", "memory_mb": 2048, "walltime": "00:10:00"})
        job = self.job(cpus=asked["request cpus"], memory=asked["request memory"])
        assert "#SBATCH --mem=2048" in Slurm()._create_batch_script(job.to_slurm())

    def test_a_bare_number_is_what_slurm_refuses(self):
        # (This is why memory is given with a unit.)
        with pytest.raises(ValueError, match="memory unit"):
            Slurm()._create_batch_script(self.job(memory="2048").to_slurm())
