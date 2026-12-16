"""Upgrade actual NSIS installations and synthetic workshop data on a fresh Windows runner."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from private_installer_smoke import files, install, rows, service
from verify_sidecar import digest

# Pre-updater bootstrap. Only the exact public CI binary that passed the Windows checks.
BOOTSTRAP_HASH = "141c0b0bf581c8bc1cfe0fd83544671e32f977bf5fe78c41d067d842932633d1"


def create_draft(api):
    customer = api.call("customers.save", {"data": {"name": "Cliente de ensayo de actualización"}})
    draft = api.call(
        "documents.save",
        {
            "data": {
                "customer_id": customer["id"],
                "lines": [{"description": "Revisión sintética", "unit_price": "10"}],
            }
        },
    )
    assert draft["status"] == "draft"
    return draft["id"]


def verify_draft(api, identifier):
    draft = api.call("documents.get", {"identifier": identifier})
    assert draft["status"] == "draft"
    assert draft["payload"]["lines"][0]["description"] == "Revisión sintética"


def main():
    if sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true" or not __debug__:
        raise SystemExit("Solo para cuentas desechables de Windows en Actions.")
    folder = Path("checked-installers").resolve()
    versions = json.loads((folder / "versions.json").read_text(encoding="utf-8"))
    data = Path(os.environ["LOCALAPPDATA"]) / "es.tallereselcanamo.desktop.dev"
    assert not data.exists()
    if versions["previous"] == "0.9.1":
        (previous,) = Path("bootstrap").resolve().rglob("*-setup.exe")
        assert digest(previous) == BOOTSTRAP_HASH
    else:
        previous = folder / "previous.exe"
    with tempfile.TemporaryDirectory(prefix="canamo-version-") as directory:
        installation = Path(directory) / "Taller con espacios á"
        install(previous, installation)
        binary = installation / "canamo-service.exe"
        with service(binary, data) as api:
            original = api.call("bootstrap")
            assert (
                original["version"] == versions["previous"] and not original["production_released"]
            )
            identifier = create_draft(api)
            verify_draft(api, identifier)
            if versions["previous"] != "0.9.1":
                assert api.call("app.prepare_update") == {"ready": True}
        initial = rows(data)
        before = files(data)
        # Match the Tauri passive upgrade flags. Omit /R so we control the reopen check.
        subprocess.run([str(folder / "next.exe"), "/P", "/UPDATE"], check=True, timeout=240)
        assert before == files(data), "El asistente de instalación modificó datos del usuario."
        with service(binary, data) as api:
            current = api.call("bootstrap")
            assert current["version"] == versions["next"] and not current["production_released"]
            verify_draft(api, identifier)
            assert api.call("app.prepare_update") == {"ready": True}
        assert rows(data) == initial
        assert list((data / "backups").glob("pre-update-*.canamo"))
        with service(binary, data) as api:
            verify_draft(api, identifier)
        assert rows(data) == initial
        print(
            "Actualización NSIS correcta. Cliente, borrador, series y copia comprobados.", versions
        )
        subprocess.run(
            [str(installation / "uninstall.exe"), "/S", "_?=" + str(installation)],
            check=True,
            timeout=120,
        )


if __name__ == "__main__":
    main()
