"""Diagnosticar o promover a main cambios revisados y confirmados en pre."""

import argparse
from http.client import HTTPException
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if __package__:
    from .verify_windows_artifact import RUNTIME_PATHS
else:
    from verify_windows_artifact import RUNTIME_PATHS


ROOT = Path(__file__).resolve().parents[1]
REPO = "edurui/taller-canamo"
WEB = f"https://github.com/{REPO}"
WORKFLOW = "windows-build.yml"
RUNS = f"actions/workflows/{WORKFLOW}/runs"
MAIN_URL = f"{WEB}/actions/workflows/{WORKFLOW}?query=branch%3Amain+event%3Apush"
SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
VERSION_FILES = (
    "package.json",
    "package-lock.json",
    "src-tauri/tauri.conf.json",
    "src-tauri/Cargo.toml",
    "src-tauri/Cargo.lock",
    "pyproject.toml",
    "backend/taller/__init__.py",
    "backend/taller/release-policy.json",
)


class Stop(Exception):
    """Interrumpir sin exponer URLs de Git, credenciales ni salidas de herramientas."""


def require(condition, message):
    if not condition:
        raise Stop(message)


def run(*args):
    executable = args[0]
    if executable == "npm":
        executable = shutil.which("npm.cmd") or "npm"
    try:
        result = subprocess.run(
            [executable, *args[1:]],
            cwd=ROOT,
            check=True,
            capture_output=True,
            encoding="utf-8",
            timeout=90,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise Stop(f"Falló {args[0]} {args[1]}. Revisa la operación antes de continuar.") from error
    return result.stdout.rstrip("\r\n")


def github(path):
    request = Request(
        f"https://api.github.com/repos/{REPO}/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Taller-Canamo"},
    )
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code == 404 and path == "releases/latest":
            raise Stop(f"Aún no consta una publicación estable. Revisa {MAIN_URL}") from error
        raise Stop(f"GitHub respondió con HTTP {error.code}. Reintenta más tarde.") from error
    except (OSError, HTTPException) as error:
        raise Stop("No se pudo consultar GitHub. Comprueba la conexión.") from error


def parts(version):
    require(SEMVER.fullmatch(version), "Se necesita una versión estable X.Y.Z.")
    return tuple(map(int, version.split(".")))


def local(expected=None, *, patch=False):
    require(run("git", "branch", "--show-current") == "pre", "Ejecuta el comando desde pre.")
    head = run("git", "rev-parse", "--verify", "HEAD")
    require(not expected or expected == head, "Ha cambiado el commit local. Repite el diagnóstico.")
    changes = run(
        "git",
        "--no-optional-locks",
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
        "--ignore-submodules=none",
    )
    if patch:
        require(
            set(changes.removesuffix("\0").split("\0")) == {" M " + f for f in VERSION_FILES},
            "El parche debe cambiar solo los ocho archivos de versión. Revisa git status.",
        )
    else:
        require(not changes, "Hay cambios sin confirmar. Revisa y confirma el trabajo en pre.")
    return head


def published():
    release = github("releases/latest")
    tag = release["tag_name"]
    require(
        isinstance(tag, str)
        and tag.startswith("v")
        and not release["draft"]
        and not release["prerelease"]
        and release["published_at"],
        "Falta una versión estable publicada.",
    )
    version = tag[1:]
    parts(version)
    exe = f"Taller-Canamo-{version}-Windows-x64.exe"
    uploaded = {a["name"] for a in release["assets"] if a["state"] == "uploaded"}
    require(
        {exe, exe + ".sig", "latest.json", "SHA256SUMS.txt"} <= uploaded,
        f"Faltan archivos de la última publicación. Revisa {WEB}/releases/latest",
    )
    return version


def remote(version):
    urls = {
        f"{prefix}{REPO}{suffix}"
        for prefix in ("git@github.com:", "ssh://git@github.com/")
        for suffix in ("", ".git")
    }
    for opts in ((), ("--push",)):
        require(
            run("git", "remote", "get-url", *opts, "--all", "origin") in urls,
            f"origin debe apuntar únicamente a {REPO} por SSH.",
        )
    listing = run("git", "ls-remote", "origin", "refs/heads/pre", "refs/heads/main", "refs/tags/v*")
    refs = {ref: sha for sha, ref in (line.split() for line in listing.splitlines())}
    for ref in refs:
        tag = ref.removeprefix("refs/tags/v")
        if SEMVER.fullmatch(tag):
            require(parts(tag) <= parts(version), "Hay una etiqueta posterior sin publicar.")
    ref = f"refs/tags/v{version}"
    commits = (
        refs.get("refs/heads/pre"),
        refs.get("refs/heads/main"),
        refs.get(ref + "^{}", refs.get(ref)),
    )
    require(
        all(re.fullmatch("[0-9a-f]{40}", sha or "") for sha in commits),
        "Falta pre, main o la etiqueta publicada en origin.",
    )
    return commits


def advance(base, target, label):
    try:
        run("git", "merge-base", "--is-ancestor", base, target)
    except Stop as error:
        raise Stop(
            f"No se puede confirmar el avance rápido de {label}. "
            "Actualiza las referencias con git fetch origin y revisa el historial."
        ) from error


def green(branch, sha, *, wait=False):
    path = f"{RUNS}?branch={branch}&event=push&head_sha={sha}&per_page=1"
    link = f"{WEB}/actions/workflows/{WORKFLOW}?query=branch%3A{branch}+event%3Apush"
    for attempt in range(20 if wait else 1):
        if attempt:
            time.sleep(12)
        runs = github(path)["workflow_runs"]
        if not runs:
            continue
        job = runs[0]
        require(
            job["head_branch"] == branch
            and job["head_sha"] == sha
            and job["event"] == "push"
            and job["path"] == f".github/workflows/{WORKFLOW}",
            f"La comprobación de {branch} no corresponde al commit.",
        )
        link = f"{WEB}/actions/runs/{int(job['id'])}"
        if job["status"] == "completed":
            require(job["conclusion"] == "success", f"Revisa el fallo de {branch} en {link}")
            return
    raise Stop(f"Comprobación de {branch} pendiente. Repite el comando cuando termine. {link}")


def checked_version():
    version = run("node", "scripts/windows-release.mjs", "version")
    parts(version)
    return version


def bump(head, target):
    local(head)
    run("npm", "run", "version:patch", "--ignore-scripts")
    require(checked_version() == target, "El parche no ha generado la versión prevista.")
    local(head, patch=True)
    run("git", "commit", "--only", "-m", f"Preparar versión {target}", "--", *VERSION_FILES)
    updated = local()
    files = run("git", "diff", "--name-only", "--no-renames", "-z", head, updated)
    require(
        run("git", "rev-parse", "HEAD^") == head
        and set(files.removesuffix("\0").split("\0")) == set(VERSION_FILES)
        and checked_version() == target,
        "Revisa el commit de versión antes de subirlo.",
    )
    return updated


def push(branch, head, version, expected):
    local(head)
    require(remote(version) == expected, "origin ha cambiado. Repite el diagnóstico.")
    run("git", "push", "--no-follow-tags", "origin", f"{head}:refs/heads/{branch}")


def publish(apply):
    head = local()
    version = published()
    pre, main, stable = remote(version)
    green("main", main)
    advance(stable, main, "la etiqueta publicada a main")
    advance(main, head, "main")
    advance(pre, head, "pre")
    require(
        json.loads(run("git", "show", f"{main}:package.json"))["version"] == version,
        f"main tiene una versión pendiente de publicar. Revisa {MAIN_URL}",
    )
    if head == main:
        print(f"Este commit ya está en main. {WEB}/releases/latest")
        return
    if not run("git", "diff", "--name-only", "-z", stable, head, "--", *RUNTIME_PATHS):
        print(f"Sin cambios de aplicación desde v{version}. No hay nada que publicar.")
        return
    current = checked_version()
    require(parts(current) >= parts(version), "La versión local es anterior a la publicada.")
    if current == version:
        major, minor, patch = parts(version)
        target = f"{major}.{minor}.{patch + 1}"
        print(f"Se preparará el parche v{target} a partir de v{version}.")
    else:
        target = current
        print(f"Se reutilizará la versión preparada v{target}.")
    if not apply:
        print(
            "Diagnóstico sin cambios. Para publicar ejecuta python3 scripts/publicar.py --publicar"
        )
        return
    if current == version:
        head = bump(head, target)
    if head != pre:
        push("pre", head, version, (pre, main, stable))
    print(f"Esperando solo la comprobación rápida de pre para {head[:12]}…", flush=True)
    green("pre", head, wait=True)
    require(published() == version, "Ha cambiado la última publicación. Repite el diagnóstico.")
    green("main", main)
    push("main", head, version, (head, main, stable))
    print(f"v{target} enviada a main. Sigue la compilación y publicación en {MAIN_URL}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--publicar", action="store_true", help="Preparar, verificar y promover a main"
    )
    args = parser.parse_args(argv)
    try:
        publish(args.publicar)
    except Stop as error:
        parser.exit(1, f"Operación detenida. {error}\n")
    except (KeyError, TypeError, ValueError):
        parser.exit(
            1, "Respuesta de Git o GitHub inesperada. Revisa el estado antes de continuar.\n"
        )


if __name__ == "__main__":
    main()
