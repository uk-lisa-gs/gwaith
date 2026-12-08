"""Tests for the Slurm workflow status display."""

from pathlib import Path
from types import SimpleNamespace

from gwaith.workflow import status
from gwaith.workflow.exporters.bash_exporter import GwaithBashExporter
from gwaith.workflow.generator import build_workflow_graph
from gwaith.workflow.status import SlurmJob, node_statuses, render


def _export(tmp_path, rounds=2):
    config = SimpleNamespace(
        data={
            "workflow": {"rounds": rounds, "data": "/data/input.hdf"},
            "executables": {"mbhb": "fit_mbhb", "noise": "fit_noise"},
            "mbhb": {"options": {}},
            "noise": {},
        }
    )
    workflow = build_workflow_graph(config, workflow_dir=str(tmp_path))
    GwaithBashExporter().export(workflow, tmp_path)
    return {Path(p).stem: Path(p) for p in tmp_path.glob("*/scripts/*.sh")}


def _job(job_id, name, state, workdir, reason=""):
    return SlurmJob(job_id, name, state, "0:10", str(workdir), reason)


def test_states_from_done_markers_queue_and_history(tmp_path):
    scripts = _export(tmp_path)
    fit0, fit1 = "mbhb_fit_round_000", "mbhb_fit_round_001"
    residual0 = "combined_residual_round_000"
    noise0 = "noise_round_000"
    Path(f"{scripts[fit0]}.done").touch()
    queued = [
        _job("11", residual0, "RUNNING", tmp_path),
        _job("12", noise0, "PENDING", tmp_path, "Dependency"),
        # Same name in another workflow directory is ignored.
        _job("99", fit1, "RUNNING", tmp_path / "other"),
    ]
    history = [
        _job("5", fit1, "COMPLETED", tmp_path),
        _job("6", fit1, "FAILED", tmp_path),
    ]
    statuses, rounds = node_statuses(tmp_path, queued, history)
    by_name = {s.name: s for s in statuses}

    assert rounds == 2
    assert by_name[fit0].state == status.DONE
    assert by_name[residual0].state == status.RUNNING
    assert by_name[noise0].state == status.PENDING
    assert by_name[fit1].state == status.FAILED
    assert by_name[fit1].job.job_id == "6"
    assert by_name["finalize_consolidate_params"].state == status.UNSUBMITTED


def test_render_lists_active_jobs_and_round_summary(tmp_path):
    scripts = _export(tmp_path, rounds=3)
    for name, script in scripts.items():
        if name.endswith("round_000"):
            Path(f"{script}.done").touch()
    queued = [_job("21", "mbhb_fit_round_001", "RUNNING", tmp_path)]
    statuses, rounds = node_statuses(tmp_path, queued, [])
    text = render(statuses, rounds)
    lines = text.splitlines()

    assert lines[0].split()[:6] == ["JOBID", "NODE", "SLURM", "ELAPSED", "ROUND", "NAME"]
    assert any(line.startswith("21") and "mbhb_fit_round_001" in line for line in lines)
    assert not any("mbhb_fit_round_000" in line for line in lines)
    summary = {line.split()[0]: line.split() for line in lines if line[:3].isdigit()
               or line.startswith(("final", "TOTAL"))}
    assert summary["000"][-1] == "100.0"
    assert summary["001"][3] == "1"  # RUN column
    assert lines[-1].startswith("Round 2 of 3")
    assert "Workflow: Running" in lines[-1]


def test_render_long_lists_every_node_and_reports_success(tmp_path):
    scripts = _export(tmp_path)
    for script in scripts.values():
        Path(f"{script}.done").touch()
    statuses, rounds = node_statuses(tmp_path, [], [])
    text = render(statuses, rounds, long=True)
    assert all(name in text for name in scripts)
    assert text.splitlines()[-1].startswith("Round 2 of 2")
    assert "Workflow: Success" in text


def test_missing_slurm_commands_give_empty_records(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("squeue")

    monkeypatch.setattr(status.subprocess, "run", missing)
    assert status.query_squeue("me") == []
    assert status.query_sacct("me", "now-1days") == []


def test_sacct_parsing_keeps_state_word(monkeypatch):
    output = "7|noise_round_000|CANCELLED by 123|00:01:00|/work\n"
    monkeypatch.setattr(
        status.subprocess, "run",
        lambda *a, **k: SimpleNamespace(stdout=output),
    )
    (job,) = status.query_sacct("me", "now-1days")
    assert (job.job_id, job.state, job.workdir) == ("7", "CANCELLED", "/work")
