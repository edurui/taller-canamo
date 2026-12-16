"""Synthetic, local-only checks of the native updater handoff."""

import base64
import json
import os
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from taller import backups
from taller.app import App
from taller.errors import AppError


@pytest.fixture
def protected_user(monkeypatch):
    # Exercise actual DPAPI on Windows. The in-memory key on other platforms
    # models only persistence for a single user, never Windows acceptance.
    if os.name == "nt":
        return
    cipher = AESGCM(os.urandom(32))

    def protect(data, *, decrypt=False):
        if decrypt:
            return cipher.decrypt(data[:12], data[12:], b"synthetic")
        nonce = os.urandom(12)
        return nonce + cipher.encrypt(nonce, data, b"synthetic")

    monkeypatch.setattr(backups, "dpapi", protect)


def saved_update(app):
    paths = list((app.db.root / "backups").glob("pre-update-*.canamo"))
    assert len(paths) == 1
    assert paths[0].read_bytes().startswith(backups.MAGIC)
    return paths[0]


@pytest.mark.parametrize("configured", [True, False])
def test_update_verifies_local_only_and_restores_after_restart(
    app, draft, tmp_path, monkeypatch, protected_user, configured
):
    external = tmp_path / "otra unidad"
    password = "Clave sintética de ejemplo" if configured else ""
    app.backups.password(password)
    app.settings.save("backup", {"external_directory": str(external)})
    before = app.settings.get()["backup"]
    old = app.db.root / "backups" / "auto-19990101-000001.canamo"
    old.write_bytes(b"previous")
    (app.db.root / "pdfs" / "demo.pdf").write_bytes(b"original")
    monkeypatch.setattr(app.backups, "_download_result", lambda *a: pytest.fail("No exportar"))
    monkeypatch.setattr(app.fiscal, "send_next", lambda: pytest.fail("Sin red"))
    assert app.dispatch("app.prepare_update", {}) == {"ready": True}
    assert app.tick() == {"notifications": []}
    assert app.dispatch("app.shutdown") == {"ok": True}
    assert app.settings.get()["backup"] == before
    assert not external.exists() and old.read_bytes() == b"previous"
    assert len(app.backups.list()) == 2
    path = saved_update(app)
    assert not app.backups.downloads and not app.backups.previews
    assert not list(app.db.root.glob(".backup-work-*"))
    assert not list(app.db.root.glob(".backup-check-*"))
    assert not list(app.db.root.glob(".restore-preview-*"))
    assert (app.db.root / "secure" / "pre-update-password.dpapi").exists() != configured
    reopened = App(app.db.root)
    reopened.settings.save("backup", {"external_directory": ""})
    reopened.documents.delete_draft(draft["id"])
    (app.db.root / "pdfs" / "demo.pdf").unlink()
    encoded = base64.b64encode(path.read_bytes()).decode()
    with pytest.raises(AppError):
        reopened.dispatch("backup.preview", {"content": encoded, "password": "contraseña errónea"})
    preview = reopened.dispatch("backup.preview", {"content": encoded, "password": password})
    assert preview["counts"]["documents"] == 1
    restored = reopened.dispatch(
        "backup.restore", {"token": preview["token"], "confirmation": "RESTAURAR"}
    )
    assert restored["restored"] and reopened.documents.get(draft["id"])["status"] == "draft"
    assert (app.db.root / "pdfs" / "demo.pdf").read_bytes() == b"original"
    assert reopened.db.check_audit()["ok"]
    safety = app.db.root / "backups" / restored["safety_copy"]
    assert reopened.backups._preview_path(safety, password)["counts"]["documents"] == 0


def test_ordinary_import_stays_blocked_after_update_and_restore(
    app, customer, tmp_path, protected_user
):
    backup = app.backups.create("Copia sintética externa")
    target = App(tmp_path / "otro equipo")
    loaded = target.backups.preview(backup["content"], "Copia sintética externa")
    target.backups.restore(loaded["token"], "RESTAURAR")
    assert target.backups.recovery_status()["reason"] == "transfer_required"
    assert target.dispatch("app.prepare_update") == {"ready": True}
    reopened = App(target.db.root)
    preview = reopened.backups._preview_path(saved_update(reopened))
    result = reopened.backups.restore(preview["token"], "RESTAURAR")
    assert result["recovery"]["reason"] == "transfer_required"
    assert result["recovery"]["blocked"] is True
    with pytest.raises(AppError):
        reopened.backups.activate_transfer("ACTIVAR SOLO ESTE EQUIPO")
    previous = reopened.backups._preview_path(reopened.db.root / "backups" / result["safety_copy"])
    rollback = reopened.backups.restore(previous["token"], "RESTAURAR")
    assert rollback["recovery"]["reason"] == "transfer_required"


@pytest.mark.parametrize(
    "reason",
    [
        "production",
        "aeat_test",
        "evidence",
        "production_history",
        "transfer_ready",
        "transfer_source",
        "older_history",
        "recovery",
        "upload",
        "preview",
        "import",
        "maintenance",
        "sender",
        "assistant",
        "params",
    ],
)
def test_no_update_during_operations_or_fiscal_review(app, draft, reason, monkeypatch):
    params = {}
    if reason in ("production", "aeat_test"):
        app.settings.internal_update("fiscal", "mode", reason)
    elif reason == "evidence":
        (app.db.root / "secure" / "release-evidence").mkdir()
    elif reason == "production_history":
        # A local record plus a synthetic production row must block even after a mode change.
        app.documents.publish(draft["id"])
        with app.db.transaction() as conn:
            conn.execute(
                "INSERT INTO fiscal_records(id, document_id, kind, environment, payload, xml, hash, "
                "previous_hash, idempotency_key, created_at) SELECT 'synthetic', document_id, kind, "
                "'production', payload, xml, 'test', previous_hash, 'synthetic', created_at "
                "FROM fiscal_records LIMIT 1"
            )
    elif reason in ("transfer_ready", "transfer_source", "older_history"):
        (app.db.root / backups.GUARD).write_text(
            json.dumps({"version": 1, "blocked": True, "reason": reason, "known": []})
        )
    elif reason == "recovery":
        (app.db.root / backups.JOURNAL).write_text("{}")
    elif reason == "upload":
        app.backups.upload_start("pendiente.canamo", 20)
    elif reason == "preview":
        app.backups.preview(app.backups.create()["content"])
    elif reason == "import":
        app.imports.preview("legacy_code,name\nSYN,Cliente de ejemplo\n")
        with app.db.transaction() as conn:
            conn.execute("UPDATE import_batches SET status='running'")
    elif reason == "maintenance":
        app._maintenance.acquire()
    elif reason == "sender":
        app.fiscal.send_lock.acquire()
    elif reason == "assistant":
        monkeypatch.setattr(app.assistance, "_active_job", "en curso")
    elif reason == "params":
        params = {"export": True}
    monkeypatch.setattr(app.backups, "_create", lambda *a, **k: pytest.fail("No iniciar copia"))
    with pytest.raises(AppError) as failure:
        app.dispatch("app.prepare_update", params)
    assert failure.value.code in {
        "update_blocked",
        "update_busy",
        "restore_recovery_pending",
        "validation",
    }
    assert not app._update_ready


@pytest.mark.parametrize("failure", ["key", "invalid_tag", "after_publish", "space"])
def test_damaged_or_unrecoverable_copy_never_reports_ready(
    app, draft, monkeypatch, protected_user, failure
):
    sentinel = "PRIVATE_SYNTHETIC_SECRET"
    if failure == "key":

        def broken_key(*args, **kwargs):
            raise OSError(sentinel)

        monkeypatch.setattr(backups, "dpapi", broken_key)
    elif failure == "invalid_tag":
        encrypt = backups._encrypt_file

        def damage(source, destination, password):
            encrypt(source, destination, password)
            with destination.open("ab") as stream:
                stream.write(b"damaged")

        monkeypatch.setattr(backups, "_encrypt_file", damage)
    elif failure == "after_publish":
        replace = os.replace

        def interrupt(source, destination):
            replace(source, destination)
            if Path(destination).name.startswith("pre-update-") and str(destination).endswith(
                ".canamo"
            ):
                Path(destination).write_bytes(b"damaged")

        monkeypatch.setattr(os, "replace", interrupt)
    else:
        monkeypatch.setattr(backups, "MAX_BYTES", 1)
    with pytest.raises(AppError) as error:
        app.dispatch("app.prepare_update")
    assert error.value.code == "update_backup_failed"
    assert sentinel not in str(error.value)
    assert app.documents.get(draft["id"])["status"] == "draft"
    assert not app._update_ready and not app.backups.previews
    assert not list(app.db.root.glob(".restore-preview-*"))
    assert not list(app.db.root.glob(".backup-work-*"))
    assert not list((app.db.root / "backups").glob("pre-update-*.canamo"))


def test_unreadable_key_is_never_replaced_on_retry(app, protected_user):
    app.dispatch("app.prepare_update")
    original = saved_update(app).read_bytes()
    key_path = app.db.root / "secure" / "pre-update-password.dpapi"
    key_path.write_bytes(b"synthetic unreadable key")
    with pytest.raises(AppError) as failure:
        app.dispatch("app.prepare_update")
    assert failure.value.code == "update_backup_failed"
    assert key_path.read_bytes() == b"synthetic unreadable key"
    assert saved_update(app).read_bytes() == original


def test_reject_redirected_backup_folder_without_writing_outside(app, tmp_path, protected_user):
    external = tmp_path / "outside"
    external.mkdir()
    local = app.db.root / "backups"
    local.rmdir()
    local.symlink_to(external, target_is_directory=True)
    with pytest.raises(AppError) as failure:
        app.dispatch("app.prepare_update")
    assert failure.value.code == "update_blocked"
    assert not list(external.iterdir())


def test_intervening_work_reenables_normal_shutdown_backup(app, protected_user):
    app.dispatch("app.prepare_update")
    app.dispatch("customers.save", {"data": {"name": "Alta sintética tras cancelación"}})
    app.dispatch("app.shutdown")
    files = list((app.db.root / "backups").glob("auto-*.canamo"))
    assert len(files) == 1
    assert app.backups._preview_path(files[0])["counts"]["customers"] == 1
