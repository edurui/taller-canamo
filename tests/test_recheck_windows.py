"""Reanudación de pruebas de Windows, sin red ni ejecuciones de GitHub."""

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import recheck_windows as windows  # noqa: E402


@pytest.fixture
def windows_run(monkeypatch):
    sha = "a" * 40
    run = {
        "head_sha": sha,
        "status": "completed",
        "conclusion": "success",
        "path": ".github/workflows/windows-build.yml",
    }
    steps = [
        {"name": name, "conclusion": "success"}
        for name in (windows.BUILD, windows.STORE, windows.INSTALL, windows.DESKTOP)
    ]
    job = {"name": "build", "steps": steps, "conclusion": "success"}
    artifact = {"name": "taller-canamo-windows-candidate", "expired": False}
    root = "actions/runs/42"
    data = {
        root: run,
        root + "/jobs": {"jobs": [job, {"conclusion": "skipped"}]},
        root + "/artifacts": {"artifacts": [artifact]},
        "branches/codex%2Fprueba": {"commit": {"sha": "b" * 40}},
    }
    git = {"branch": "codex/prueba", "rev-parse": "b" * 40, "diff": "", "ls-files": ""}
    monkeypatch.setattr(windows, "api", data.__getitem__)
    monkeypatch.setattr(windows, "read", lambda *args: git[args[1]])
    calls = []
    monkeypatch.setattr(windows.subprocess, "run", lambda command, **kwargs: calls.append(command))
    return run, job, artifact, git, calls


@pytest.mark.parametrize("result", ["success", "failure", "cancelled"])
def test_only_successful_upgrade_allows_rechecking_published_installer(windows_run, result):
    jobs = windows.api("actions/runs/42/jobs")["jobs"]
    jobs.extend(
        [
            {"name": "plan", "conclusion": "success"},
            {"name": "upgrade", "conclusion": result},
            {"name": "publish", "conclusion": "success" if result == "success" else "skipped"},
        ]
    )
    if result == "success":
        assert "build_run_id=42" in windows.recheck("42", "ventana")
    else:
        with pytest.raises(ValueError):
            windows.recheck("42", "ventana")
    assert not windows_run[-1]


@pytest.mark.parametrize("phase,flag", [("datos", "true"), ("ventana", "false")])
def test_dry_run_and_explicit_reuse_only(monkeypatch, windows_run, phase, flag):
    run, job, _, _, calls = windows_run
    run["conclusion"] = job["conclusion"] = "failure"
    job["steps"][-1]["conclusion"] = "failure"
    monkeypatch.setattr(sys, "argv", ["recheck_windows.py", "42", phase])
    windows.main()
    assert not calls
    monkeypatch.setattr(sys, "argv", sys.argv + ["--launch"])
    windows.main()
    (command,) = calls
    assert command[:4] == ["gh", "workflow", "run", windows.WORKFLOW]
    assert command[command.index("--ref") + 1] == "codex/prueba"
    assert "build_run_id=42" in command
    assert "build_source_sha=" + run["head_sha"] in command
    assert "initial_data=" + flag in command


@pytest.mark.parametrize(
    "case", ["id", "running", "other", "early", "lost", "expired", "branch", "modified", "new"]
)
def test_invalid_candidate_never_schedules_a_build(monkeypatch, windows_run, case):
    run, job, artifact, git, calls = windows_run
    if case == "running":
        run["status"] = "in_progress"
    if case == "other":
        job["name"] = "verify-preserved / verify"
    if case in ("early", "lost"):
        job["steps"][int(case == "lost")]["conclusion"] = "failure"
    if case == "expired":
        artifact["expired"] = True
    if case == "branch":
        git["rev-parse"] = "c" * 40
    if case == "modified":
        git["diff"] = "frontend/app.tsx"
    if case == "new":
        git["ls-files"] = "web/new.css"
    identifier = "0" if case == "id" else "42"
    monkeypatch.setattr(sys, "argv", ["recheck_windows.py", identifier, "datos", "--launch"])
    with pytest.raises(SystemExit) as result:
        windows.main()
    assert result.value.code == 2 and not calls
