"""The round-robin strategy which gwaith provides to asimov (gwaith.asimov).

These need asimov, and are skipped where it is not installed; the rest of
gwaith does not.
"""
import argparse
import re
from graphlib import TopologicalSorter
from pathlib import Path

import pytest

pytest.importorskip("asimov.strategies")

from asimov.strategies import StrategyError, expand_plugin_strategy  # noqa: E402

from gwaith.asimov.pipelines import PIPELINES, TOOL_PIPELINES  # noqa: E402
from gwaith.asimov.strategy import analysis_name, graph_documents, scheduler_request  # noqa: E402
from gwaith.config import GwaithConfigParser  # noqa: E402
from gwaith.workflow import GwaithNode, build_workflow  # noqa: E402

PIPELINES_BY_NAME = {cls.name: cls for cls in PIPELINES.values()}

CONFIGS = Path(__file__).resolve().parents[2] / "examples" / "workflow" / "config_files"
FILES = ["workflow", "central", "noise", "offset", "sine_low", "sine_high", "sine_gaussian"]
GROUP = "globalfit"
INPUT = re.compile(r"\{inputs\.([^{}.]+)(?:\.[^{}.]+)?\}")
OUTPUT = re.compile(r"\{outputs\.([^{}.]+)\}")


def config_files():
    return [str(CONFIGS / f"{name}.yaml") for name in FILES]


def blueprint(**options):
    return {
        "kind": "analysis",
        "name": GROUP,
        "strategy": {"type": "round-robin", "config-files": config_files(), **options},
    }


def analyses(documents):
    """The analyses by ``subject/name``."""
    return {f"{d['event']}/{d['name']}": d for d in documents if d["kind"] == "analysis"}


@pytest.fixture(scope="module")
def workflow():
    parser = GwaithConfigParser(argparse.Namespace(config_files=config_files()))
    return build_workflow(parser, workflow_name=GROUP, workflow_dir="unused")


def words(document):
    """What a step runs: its command, or the arguments of the tool its pipeline runs."""
    return document["command"] if "command" in document else document["arguments"]


def output_path(spec):
    """Where an output is written, relative to the run directory."""
    return spec["path"] if isinstance(spec, dict) else spec


@pytest.fixture(scope="module")
def documents():
    return expand_plugin_strategy(blueprint())


@pytest.fixture(scope="module", params=["typed", "generic"])
def shaped(request):
    """The documents with a pipeline for each of gwaith's tools, and with only commands."""
    return expand_plugin_strategy(blueprint(typed=request.param == "typed"))


class TestTheGraph:
    def test_there_is_a_subject_for_each_stream(self, workflow, documents):
        subjects = {d["name"] for d in documents if d["kind"] == "event"}
        assert subjects == {f"{GROUP}-{stream.uid}" for stream in workflow.streams}

    def test_there_is_an_analysis_for_each_step_and_the_two_last_steps(self, workflow, documents):
        assert len(analyses(documents)) == len(workflow.nodes) + 2
        # (26 fits, 12 combinations, 12 noise estimates and 44 preparations, and 2 final steps)
        assert len(analyses(documents)) == 96

    def test_every_analysis_is_in_the_subject_of_its_stream(self, workflow, documents):
        found = analyses(documents)
        for node in workflow.nodes:
            assert f"{GROUP}-{node.stream}/{analysis_name(node)}" in found

    def test_an_analysis_needs_the_steps_which_make_what_it_uses(self, workflow, documents):
        found = analyses(documents)
        nodes = {node.uid: node for node in workflow.nodes}
        files = {file.uid: file for file in workflow.files}
        for node in workflow.nodes:
            expected = {
                f"{GROUP}-{nodes[files[uid].produced_by].stream}/{analysis_name(nodes[files[uid].produced_by])}"
                for uid in node.uses
                if files[uid].produced_by
            }
            key = f"{GROUP}-{node.stream}/{analysis_name(node)}"
            assert set(found[key]["needs"]) == expected, key

    def test_what_is_needed_exists_and_there_is_no_cycle(self, documents):
        found = analyses(documents)
        graph = {key: set(document["needs"]) for key, document in found.items()}
        for key, needs in graph.items():
            assert needs <= set(found), key
        list(TopologicalSorter(graph).static_order())  # (raises CycleError)

    def test_the_first_round_needs_nothing_but_the_data(self, documents):
        first = analyses(documents)[f"{GROUP}-sine_gaussian/fit-r000"]
        assert first["needs"] == []

    def test_the_last_steps_wait_for_the_last_round(self, documents):
        found = analyses(documents)
        consolidate = found[f"{GROUP}-central/consolidate-params-r011"]
        assert f"{GROUP}-sine_low_band/fit-r011" in consolidate["needs"]
        noise = found[f"{GROUP}-noise/final-noise-r011"]
        assert noise["needs"] == [f"{GROUP}-central/combined-residual-r011"]


class TestTheCommands:
    """What each step runs. These hold for a step run by a pipeline and for one run as a command."""

    def test_what_a_command_reads_is_made_by_an_analysis_it_needs(self, shaped):
        found = analyses(shaped)
        for key, document in found.items():
            provided = {name for need in document["needs"] for name in found[need]["outputs"]}
            for word in words(document):
                for name in INPUT.findall(word):
                    assert name in provided, f"{key} reads {name}, which nothing it needs makes"

    def test_what_a_command_writes_is_declared(self, shaped):
        for key, document in analyses(shaped).items():
            for word in words(document):
                for name in OUTPUT.findall(word):
                    assert name in document["outputs"], f"{key} writes {name}, which it does not declare"

    def test_outputs_are_files_in_the_run_directory(self, shaped):
        for key, document in analyses(shaped).items():
            for name, spec in document["outputs"].items():
                assert "/" not in output_path(spec), f"{key}: {name} -> {spec}"

    def test_no_path_into_the_directory_the_graph_was_built_in_is_left(self, shaped):
        for document in analyses(shaped).values():
            assert not any(f".gwaith-{GROUP}" in word for word in words(document))

    def test_files_which_no_step_makes_stay_as_they_are(self, shaped):
        first = analyses(shaped)[f"{GROUP}-sine_gaussian/fit-r000"]
        assert any(word.endswith("example_data.hdf") for word in words(first))

    def test_each_step_asks_for_its_cpus_and_memory(self, shaped):
        fit = analyses(shaped)[f"{GROUP}-sine_gaussian/fit-r000"]
        assert fit["scheduler"] == {"request cpus": 1, "request memory": "4096MB"}

    @pytest.mark.parametrize("typed", [True, False])
    @pytest.mark.parametrize("rounds", [1, 2, 3, 5])
    def test_what_a_step_reads_is_made_whatever_the_number_of_rounds(self, rounds, typed):
        """
        A component which has not run by the last round (it skips some rounds, or runs every
        few) has only its initial prior to give as its last parameters. That is a file, not
        something a step makes, so it must not be asked of one.
        """
        found = analyses(expand_plugin_strategy(blueprint(rounds=rounds, typed=typed)))
        for key, document in found.items():
            provided = {name for need in document["needs"] for name in found[need]["outputs"]}
            for word in words(document):
                for name in INPUT.findall(word):
                    assert name in provided, f"{key} reads {name}, which nothing it needs makes"

    def test_a_component_which_never_ran_is_consolidated_from_its_initial_prior(self):
        found = analyses(expand_plugin_strategy(blueprint(rounds=2)))
        consolidate = found[f"{GROUP}-central/consolidate-params-r001"]
        offset = [word for word in consolidate["arguments"] if word.startswith("offset=")]
        assert len(offset) == 1 and offset[0].endswith("offset_priors.yaml")
        assert f"{GROUP}-offset/fit-r000" not in found


class TestTheTools:
    """Which pipeline runs a step."""

    def test_each_step_of_a_gwaith_tool_has_the_pipeline_for_that_tool(self, documents):
        for key, document in analyses(documents).items():
            assert "command" not in document, key
            assert document["pipeline"] in TOOL_PIPELINES.values(), key
            assert isinstance(document["arguments"], list), key

    def test_the_pipelines_are_the_ones_for_the_tools_the_steps_run(self, documents):
        found = analyses(documents)
        expected = {
            f"{GROUP}-sine_low_band/fit-r003": "gwaith-fit-sine",
            f"{GROUP}-offset/fit-r003": "gwaith-fit-offset",
            f"{GROUP}-sine_gaussian/fit-r003": "gwaith-fit-sine-gaussian",
            f"{GROUP}-central/combined-residual-r003": "gwaith-subtract-signals",
            f"{GROUP}-central/prep-offset-r003": "gwaith-subtract-signals",
            f"{GROUP}-noise/estimate-psd-r003": "gwaith-estimate-psd",
            f"{GROUP}-central/consolidate-params-r011": "gwaith-consolidate-params",
            f"{GROUP}-noise/final-noise-r011": "gwaith-estimate-psd",
        }
        for key, pipeline in expected.items():
            assert found[key]["pipeline"] == pipeline, key

    def test_a_copy_is_one_too(self, documents):
        copies = [d for d in analyses(documents).values() if d["pipeline"] == "gwaith-copy"]
        assert copies and all(d["arguments"][0] != "cp" for d in copies)

    def test_what_each_step_declares_is_what_its_tool_makes(self, documents):
        for key, document in analyses(documents).items():
            pipeline = PIPELINES_BY_NAME[document["pipeline"]]
            kinds = {spec["kind"] for spec in document["outputs"].values()}
            assert pipeline.required_output_kinds <= kinds, key
            assert pipeline.allowed_output_kinds is None or kinds <= pipeline.allowed_output_kinds, key

    def test_typed_false_makes_every_step_a_command(self):
        for key, document in analyses(expand_plugin_strategy(blueprint(typed=False))).items():
            assert "pipeline" not in document and document["command"], key

    def test_a_tool_of_the_users_own_is_still_a_command(self):
        parser = GwaithConfigParser(argparse.Namespace(config_files=config_files()))
        parser.data["executables"]["offset"] = "my_own_fitter"
        found = analyses(graph_documents(build_workflow(parser, workflow_name=GROUP, workflow_dir="unused"), GROUP))
        mine = found[f"{GROUP}-offset/fit-r003"]
        assert mine["command"][0] == "my_own_fitter" and "pipeline" not in mine
        assert found[f"{GROUP}-sine_low_band/fit-r003"]["pipeline"] == "gwaith-fit-sine"

    def test_typed_must_be_true_or_false(self):
        document = blueprint()
        document["strategy"]["typed"] = "yes"
        with pytest.raises(StrategyError):
            expand_plugin_strategy(document)


class TestWhatAsimovAdds:
    def test_analyses_are_marked_with_the_group_and_subjects_are_not(self, documents):
        for document in documents:
            if document["kind"] == "analysis":
                assert document["strategy"] == {"type": "round-robin", "id": GROUP}
            else:
                assert "strategy" not in document

    def test_the_same_blueprint_makes_the_same_documents(self, documents):
        assert expand_plugin_strategy(blueprint()) == documents

    def test_more_rounds_add_to_what_there_is_and_change_none_of_it(self):
        few = analyses(expand_plugin_strategy(blueprint(rounds=2)))
        more = analyses(expand_plugin_strategy(blueprint(rounds=3)))
        # applying again skips what exists, so what is shared must be the same
        for key in set(few) & set(more):
            assert few[key] == more[key], key
        # only the two last steps, which are for the last round, are not in the longer one
        assert set(few) - set(more) == {
            f"{GROUP}-central/consolidate-params-r001",
            f"{GROUP}-noise/final-noise-r001",
        }
        assert {f"{GROUP}-central/consolidate-params-r002", f"{GROUP}-noise/final-noise-r002"} <= set(more)
        assert f"{GROUP}-central/prep-offset-r001" in more and f"{GROUP}-central/prep-offset-r001" not in few

    def test_a_subject_prefix_replaces_the_default(self):
        documents = expand_plugin_strategy(blueprint(**{"subject-prefix": "fit-"}))
        assert {d["name"] for d in documents if d["kind"] == "event"} >= {"fit-central", "fit-noise"}


class TestBadOptions:
    @pytest.mark.parametrize(
        "options",
        [
            {"unknown": 1},
            {"config-files": []},
            {"config-files": "workflow.yaml"},
            {"config-files": ["no/such/file.yaml"]},
            {"rounds": 0},
            {"rounds": True},
            {"rounds": "12"},
            {"subject-prefix": 3},
        ],
    )
    def test_they_are_refused_before_anything_is_made(self, options):
        document = blueprint()
        document["strategy"].update(options)
        with pytest.raises(StrategyError):
            expand_plugin_strategy(document)


class TestNames:
    @pytest.mark.parametrize(
        "uid, stream, name",
        [
            ("node_sine_low_band_r003_fit", "sine_low_band", "fit-r003"),
            ("node_central_r003_combined_residual", "central", "combined-residual-r003"),
            ("node_central_r003_prep_sine_low_band", "central", "prep-sine-low-band-r003"),
            ("node_noise_r011_estimate_psd", "noise", "estimate-psd-r011"),
        ],
    )
    def test_a_step_is_named_for_what_it_does_and_when(self, uid, stream, name):
        assert analysis_name(GwaithNode(uid=uid, stream_uid=stream)) == name

    def test_a_name_it_does_not_know_is_kept_whole(self):
        assert analysis_name(GwaithNode(uid="other_thing", stream_uid="central")) == "other-thing"


class TestScheduler:
    def test_megabytes_are_given_with_their_unit(self):
        # (asimov's Slurm scheduler refuses a bare number)
        assert scheduler_request({"cpus": 2, "memory_mb": 4096, "walltime": "00:10:00"}) == {
            "request cpus": 2,
            "request memory": "4096MB",
        }

    @pytest.mark.parametrize("memory, megabytes", [("2G", 2048), ("512M", 512), ("1.5G", 1536), ("1024K", 1)])
    def test_a_size_is_turned_into_megabytes(self, memory, megabytes):
        assert scheduler_request({"memory": memory}) == {"request memory": f"{megabytes}MB"}

    def test_nothing_asked_is_nothing_requested(self):
        assert scheduler_request({}) == {}


def test_initial_noise_estimate_and_hand_off(tmp_path):
    """The optional noise estimate before round 0 (``noise.initial``) and the hand-off of the
    latest estimate to the signal fits (``noise.signal-arg``) are steps of the strategy too."""
    extra = tmp_path / "noise_handoff.yaml"
    extra.write_text("noise:\n  initial: true\n  signal-arg: --noise-file\n")
    spec = blueprint(rounds=3)
    spec["strategy"]["config-files"].append(str(extra))
    found = analyses(expand_plugin_strategy(spec))

    initial = found[f"{GROUP}-noise/initial-estimate-psd-r000"]
    assert initial["needs"] == []
    assert initial["pipeline"] == "gwaith-estimate-psd"

    def noise_file(name):
        command = words(found[name])
        return command[command.index("--noise-file") + 1]

    # Round 0 fits use the initial estimate, and every later round the previous round's.
    first = f"{GROUP}-sine_gaussian/fit-r000"
    assert f"{GROUP}-noise/initial-estimate-psd-r000" in found[first]["needs"]
    assert noise_file(first) == "{inputs.file_noise_r000_initial_psd}"
    later = f"{GROUP}-sine_gaussian/fit-r001"
    assert f"{GROUP}-noise/estimate-psd-r000" in found[later]["needs"]
    assert noise_file(later) == "{inputs.file_noise_r000_psd}"

    graph = {
        name: {n for n in doc["needs"]} for name, doc in found.items()
    }
    assert all(need in graph for needs in graph.values() for need in needs)
    list(TopologicalSorter(graph).static_order())  # raises CycleError if there is a cycle
