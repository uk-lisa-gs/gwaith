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

from gwaith.asimov.strategy import analysis_name, scheduler_request  # noqa: E402
from gwaith.config import GwaithConfigParser  # noqa: E402
from gwaith.workflow import GwaithNode, build_workflow  # noqa: E402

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


@pytest.fixture(scope="module")
def documents():
    return expand_plugin_strategy(blueprint())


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
    def test_what_a_command_reads_is_made_by_an_analysis_it_needs(self, documents):
        found = analyses(documents)
        for key, document in found.items():
            provided = {name for need in document["needs"] for name in found[need]["outputs"]}
            for word in document["command"]:
                for name in INPUT.findall(word):
                    assert name in provided, f"{key} reads {name}, which nothing it needs makes"

    def test_what_a_command_writes_is_declared(self, documents):
        for key, document in analyses(documents).items():
            for word in document["command"]:
                for name in OUTPUT.findall(word):
                    assert name in document["outputs"], f"{key} writes {name}, which it does not declare"

    def test_outputs_are_files_in_the_run_directory(self, documents):
        for key, document in analyses(documents).items():
            for name, path in document["outputs"].items():
                assert "/" not in path, f"{key}: {name} -> {path}"

    def test_no_path_into_the_directory_the_graph_was_built_in_is_left(self, documents):
        for document in analyses(documents).values():
            assert not any(f".gwaith-{GROUP}" in word for word in document["command"])

    def test_files_which_no_step_makes_stay_as_they_are(self, documents):
        first = analyses(documents)[f"{GROUP}-sine_gaussian/fit-r000"]
        assert any(word.endswith("example_data.hdf") for word in first["command"])

    def test_each_step_asks_for_its_cpus_and_memory(self, documents):
        fit = analyses(documents)[f"{GROUP}-sine_gaussian/fit-r000"]
        assert fit["scheduler"] == {"request cpus": 1, "request memory": 4096}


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
    def test_megabytes_are_used_as_they_are(self):
        assert scheduler_request({"cpus": 2, "memory_mb": 4096, "walltime": "00:10:00"}) == {
            "request cpus": 2,
            "request memory": 4096,
        }

    @pytest.mark.parametrize("memory, megabytes", [("2G", 2048), ("512M", 512), ("1.5G", 1536), ("1024K", 1)])
    def test_a_size_is_turned_into_megabytes(self, memory, megabytes):
        assert scheduler_request({"memory": memory}) == {"request memory": megabytes}

    def test_nothing_asked_is_nothing_requested(self):
        assert scheduler_request({}) == {}
