"""El publicador se prueba solo con Git, Node y GitHub simulados."""

import io
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest


TAG, MAIN, PRE, HEAD, PATCH = (letter * 40 for letter in "abcde")
URL = "git@github.com:edurui/taller-canamo.git"


@pytest.fixture
def cli(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import publicar

    def blocked(*args, **kwargs):
        pytest.fail("No debe usarse la red ni ejecutar procesos en estas pruebas.")

    monkeypatch.setattr(publicar, "subprocess", SimpleNamespace(run=blocked))
    monkeypatch.setattr(publicar, "urlopen", blocked)
    monkeypatch.setattr(publicar, "time", SimpleNamespace(sleep=lambda _: None))
    return publicar


@pytest.fixture
def repo(cli, monkeypatch):
    state = SimpleNamespace(
        branch="pre",
        url=URL,
        push_url=URL,
        head=HEAD,
        pre=PRE,
        main=MAIN,
        tag=TAG,
        changes="",
        edited=True,
        version="1.0.9",
        main_version="1.0.9",
        release="1.0.9",
        additional_tag="",
        main_check="success",
        pre_check="success",
        wrong_sha=False,
        extra_file="",
        missing_asset=False,
        writes=[],
        checks=[],
        race=False,
    )

    def run(*cmd):
        match cmd:
            case ("git", "branch", "--show-current"):
                return state.branch
            case ("git", "rev-parse", "--verify", "HEAD"):
                return state.head
            case ("git", "--no-optional-locks", "status", *_):
                return state.changes
            case ("git", "remote", "get-url", *opts):
                return state.push_url if "--push" in opts else state.url
            case ("git", "ls-remote", "origin", *_):
                return (
                    f"{state.pre}\trefs/heads/pre\n{state.main}\trefs/heads/main\n"
                    f"{state.tag}\trefs/tags/v{state.release}\n" + state.additional_tag
                )
            case ("git", "show", path):
                assert path == state.main + ":package.json"
                return json.dumps({"version": state.main_version})
            case ("git", "merge-base", "--is-ancestor", base, target):
                if base > target:
                    raise cli.Stop("Historial divergente.")
            case ("git", "diff", "--name-only", "-z", stable, head, "--", *paths):
                assert (stable, head, tuple(paths)) == (TAG, state.head, cli.RUNTIME_PATHS)
                return "frontend/app.tsx\0" if state.edited else ""
            case ("node", "scripts/windows-release.mjs", "version"):
                return state.version
            case ("npm", "run", "version:patch", "--ignore-scripts"):
                state.writes.append("patch")
                state.version = "1.0.10"
                state.changes = "".join(f" M {f}\0" for f in cli.VERSION_FILES) + state.extra_file
            case ("git", "commit", "--only", "-m", _, "--", *files):
                assert len(files) == 8 and tuple(files) == cli.VERSION_FILES
                state.writes.append("commit")
                state.changes = ""
                state.head = PATCH
            case ("git", "rev-parse", "HEAD^"):
                return HEAD
            case ("git", "diff", "--name-only", "--no-renames", "-z", _, _):
                return "\0".join(cli.VERSION_FILES) + "\0"
            case ("git", "push", "--no-follow-tags", "origin", ref):
                sha, branch = ref.split(":refs/heads/")
                assert sha == state.head and branch in ("pre", "main")
                if branch == "main":
                    assert ("pre", sha, "success") in state.checks
                state.writes.append(branch)
                setattr(state, branch, sha)
            case _:
                pytest.fail(f"Comando inesperado {cmd}")
        return ""

    def github(path):
        if path == "releases/latest":
            exe = f"Taller-Canamo-{state.release}-Windows-x64.exe"
            files = [exe, exe + ".sig", "latest.json", "SHA256SUMS.txt"]
            return {
                "draft": False,
                "prerelease": False,
                "published_at": "2026-10-01",
                "tag_name": "v" + state.release,
                "assets": []
                if state.missing_asset
                else [{"name": file, "state": "uploaded"} for file in files],
            }
        parsed = urlsplit(path)
        assert parsed.path == "actions/workflows/windows-build.yml/runs"
        query = parse_qs(parsed.query)
        branch = query["branch"][0]
        sha = query["head_sha"][0]
        assert query["event"] == ["push"]
        result = getattr(state, branch + "_check")
        state.checks.append((branch, sha, result))
        if branch == "pre" and state.race:
            state.pre = PRE
        if result == "absent":
            return {"workflow_runs": []}
        return {
            "workflow_runs": [
                {
                    "head_branch": branch,
                    "head_sha": "f" * 40 if state.wrong_sha else sha,
                    "event": "push",
                    "path": ".github/workflows/windows-build.yml",
                    "id": 123,
                    "status": "in_progress" if result == "pending" else "completed",
                    "conclusion": result,
                }
            ]
        }

    monkeypatch.setattr(cli, "run", run)
    monkeypatch.setattr(cli, "github", github)
    return state


def test_diagnostic_by_default(cli, repo, capsys):
    cli.main([])
    assert "v1.0.10" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["--pub"])
    assert repo.writes == []


def test_patch_promotes_exact_checked_commit_only_once(cli, repo, capsys):
    cli.main(["--publicar"])
    assert repo.writes == ["patch", "commit", "pre", "main"]
    assert repo.main == repo.pre == repo.head == PATCH
    assert cli.MAIN_URL in capsys.readouterr().out
    repo.main_version = repo.version
    with pytest.raises(cli.Stop, match="pendiente"):
        cli.publish(True)
    repo.release, repo.tag = repo.version, repo.main
    cli.publish(True)
    assert repo.writes == ["patch", "commit", "pre", "main"]


@pytest.mark.parametrize("already_pushed", [True, False])
def test_prepared_version(cli, repo, already_pushed):
    repo.version = "1.1.0"
    if already_pushed:
        repo.pre = HEAD
    cli.publish(True)
    assert repo.writes == (["main"] if already_pushed else ["pre", "main"])
    assert repo.main == HEAD


def test_docs_only(cli, repo):
    repo.edited = False
    cli.publish(True)
    assert not repo.writes


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("branch", "main"),
        ("changes", "?? datos.tmp\0"),
        ("changes", "M  package.json\0"),
        ("url", "git@github.com:otro/repo"),
        ("push_url", URL + "\n" + URL),
        ("main", PATCH),
        ("pre", PATCH),
        ("tag", PATCH),
        ("version", "1.0.8"),
        ("main_version", "1.0.10"),
        ("main_check", "pending"),
        ("main_check", "failure"),
        ("main_check", "absent"),
        ("wrong_sha", True),
        ("missing_asset", True),
        ("additional_tag", PATCH + "\trefs/tags/v1.0.10"),
    ],
)
def test_refuse_before_writing(cli, repo, field, value):
    setattr(repo, field, value)
    with pytest.raises(cli.Stop):
        cli.publish(True)
    assert not repo.writes


@pytest.mark.parametrize("result", ["pending", "absent", "failure", "cancelled"])
def test_resume_after_pre_without_bumping_again(cli, repo, result):
    repo.pre_check = result
    with pytest.raises(cli.Stop, match="pre"):
        cli.publish(True)
    assert repo.writes == ["patch", "commit", "pre"]
    repo.pre_check = "success"
    cli.publish(True)
    assert repo.writes == ["patch", "commit", "pre", "main"]


def test_remote_moved_during_checks(cli, repo):
    repo.race = True
    with pytest.raises(cli.Stop, match="origin"):
        cli.publish(True)
    assert repo.writes == ["patch", "commit", "pre"]


def test_extraneous_changes_after_patch(cli, repo):
    repo.extra_file = "?? inesperado\0"
    with pytest.raises(cli.Stop, match="ocho"):
        cli.publish(True)
    assert repo.writes == ["patch"]


def test_public_api_read_only(cli, monkeypatch):
    def read(request, timeout):
        assert (
            request.full_url == "https://api.github.com/repos/edurui/taller-canamo/releases/latest"
        )
        assert request.get_method() == "GET" and not request.has_header("Authorization")
        return io.BytesIO(b'{"id": 42}')

    monkeypatch.setattr(cli, "urlopen", read)
    assert cli.github("releases/latest") == {"id": 42}
