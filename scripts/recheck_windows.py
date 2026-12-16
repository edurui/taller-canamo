"""Revisa un candidato existente y, solo con --launch, repite una comprobación corta.

No ejecuta builds ni sube archivos. Requiere gh autenticado y una rama publicada.
La comprobación definitiva de informes y huellas la hace el workflow de Windows.
"""

import argparse
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import quote

from verify_windows_artifact import RUNTIME_PATHS

ROOT = Path(__file__).resolve().parents[1]
REPO = "edurui/taller-canamo"
WORKFLOW = "windows-build.yml"
BUILD = "Test and build selected installer"
STORE = "Store installer and verification evidence for review"
INSTALL = "Install under a user path and verify bundled service"
DESKTOP = "Tauri UI with WebView2 and packaged service in the disposable runner account"


def read(*command):
    return subprocess.check_output(command, cwd=ROOT, encoding="utf-8").strip()


def api(path):
    return json.loads(read("gh", "api", f"repos/{REPO}/{path}"))


def recheck(run_id, phase):
    if not re.fullmatch(r"[1-9][0-9]*", run_id) or phase not in ("ventana", "datos"):
        raise ValueError("Indica el número del build original y la prueba que quieres repetir.")
    path = f"actions/runs/{run_id}"
    run = api(path)
    sha = run["head_sha"]
    if (
        run["status"] != "completed"
        or run["conclusion"] not in ("success", "failure")
        or run["path"] != f".github/workflows/{WORKFLOW}"
        or not re.fullmatch(r"[a-f0-9]{40}", sha)
    ):
        raise ValueError("Se necesita una construcción Windows terminada en este repositorio.")
    jobs = [
        job
        for job in api(path + "/jobs")["jobs"]
        if job["conclusion"] != "skipped"
        and not (job["name"] == "plan" and job["conclusion"] == "success")
        and not (job["name"] == "publish" and job["conclusion"] in ("success", "failure"))
    ]
    if len(jobs) != 1 or jobs[0]["name"] != "build":
        raise ValueError("Usa el número de la construcción completa, no el de una repetición.")
    steps = {step["name"]: step["conclusion"] for step in jobs[0]["steps"]}
    failures = {name for name, result in steps.items() if result == "failure"}
    if (
        steps.get(BUILD) != "success"
        or steps.get(STORE) != "success"
        or failures - {INSTALL, DESKTOP}
    ):
        raise ValueError("Falta un build válido. Aísla primero el fallo. No se recompilará.")
    if not any(
        item["name"] == "taller-canamo-windows-candidate" and not item["expired"]
        for item in api(path + "/artifacts")["artifacts"]
    ):
        raise ValueError("No queda un candidato disponible en Actions para ese build.")
    branch = read("git", "branch", "--show-current")
    if not branch or api("branches/" + quote(branch, safe=""))["commit"]["sha"] != read(
        "git", "rev-parse", "HEAD"
    ):
        raise ValueError("La rama local no coincide con la publicada. Revisa antes de seguir.")
    if read("git", "diff", "--name-only", sha, "--", *RUNTIME_PATHS) or read(
        "git", "ls-files", "--others", "--exclude-standard", "--", *RUNTIME_PATHS
    ):
        raise ValueError("Han cambiado las entradas de la aplicación. El EXE anterior no sirve.")
    return [
        "gh",
        "workflow",
        "run",
        WORKFLOW,
        "--repo",
        REPO,
        "--ref",
        branch,
        "-f",
        "release_candidate=true",
        "-f",
        "build_run_id=" + run_id,
        "-f",
        "build_source_sha=" + sha,
        "-f",
        "initial_data=" + ("true" if phase == "datos" else "false"),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", help="ID de la construcción completa en GitHub")
    parser.add_argument(
        "phase",
        choices=("ventana", "datos"),
        help="Instalación y ventana, o carga y reinstalación con datos ficticios",
    )
    parser.add_argument("--launch", action="store_true", help="Lanzar solo la comprobación elegida")
    args = parser.parse_args()
    try:
        command = recheck(args.build, args.phase)
        print(
            f"Rama publicada {command[command.index('--ref') + 1]} · Build {args.build} · Prueba {args.phase}",
            flush=True,
        )
        if args.launch:
            subprocess.run(command, cwd=ROOT, check=True)
            print(
                f"Prueba solicitada sin recompilar. Sigue el resultado en https://github.com/{REPO}/actions"
            )
        else:
            print("Comprobación previa correcta. Añade --launch para ejecutar la prueba.")
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
