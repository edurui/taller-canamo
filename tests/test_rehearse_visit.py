"""Ensayo cerrado y reversible. Todos los datos de estas pruebas son sintéticos."""

import importlib.util
from pathlib import Path
import pytest
from taller.app import App
from taller.errors import AppError


@pytest.fixture
def visit():
    spec = importlib.util.spec_from_file_location(
        "visit", Path(__file__).resolve().parents[1] / "scripts/rehearse_visit.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_rehearsal_offline_keeps_files_and_does_not_write_second_location(
    app, customer, tmp_path, visit
):
    external = tmp_path / "otra unidad"
    app.settings.internal_update("backup", "external_directory", str(external))
    root = app.db.root
    before = visit.inventory(root)
    report = visit.rehearse(root)
    assert report["ok"] and not report["saved"] and report["counts"]["customers"] == 1
    assert report["encrypted"] and report["recovery"] == "transfer_required"
    assert report["tables_verified"] and not report["fiscal_activated"]
    assert before == visit.inventory(root)
    assert not list(tmp_path.rglob("*.canamo"))
    assert not external.exists()
    assert customer["name"] not in str(report)


def test_save_private_only_then_cross_device_check(app, customer, tmp_path, visit):
    target = tmp_path / "histórico de ensayo.canamo"
    pw = "Contraseña de ensayo"
    report = visit.rehearse(app.db.root, save=target, password=pw)
    assert report["saved"]
    assert target.read_bytes().startswith(visit.MAGIC)
    other = App(tmp_path / "equipo 2")
    with pytest.raises(AppError):
        visit.receive(target, other.backups, "Contraseña incorrecta")
    assert not other.contacts.list_customers()["total"]
    visit.receive(target, other.backups, pw)
    assert other.contacts.list_customers()["total"] == 1
    with pytest.raises(AppError):
        other.backups.activate_transfer("ACTIVAR SOLO ESTE EQUIPO")
    with pytest.raises(visit.VisitError):
        visit.rehearse(app.db.root, save=target, password=pw)


@pytest.mark.parametrize("reason", ["weak", "inside", "extension", "existing", "link"])
def test_save_refuses_unsafe_exports(app, tmp_path, reason, visit):
    target = tmp_path / "copia.canamo"
    if reason == "inside":
        target = app.db.root / "otra.canamo"
    if reason == "extension":
        target = tmp_path / "copia.zip"
    if reason == "existing":
        target.write_bytes(b"previous")
    if reason == "link":
        target.symlink_to(tmp_path / "no-existe")
    with pytest.raises(visit.VisitError):
        visit.rehearse(
            app.db.root, save=target, password="123" if reason == "weak" else "una clave segura"
        )
    if reason == "existing":
        assert target.read_bytes() == b"previous"
    else:
        assert not target.exists()


@pytest.mark.parametrize("reason", ["pending", "wal", "transfer", "link"])
def test_refuse_dirty_or_linked_source(app, tmp_path, reason, visit):
    source = app.db.root
    if reason == "link":
        (source / "imports").mkdir(exist_ok=True)
        (source / "imports" / "link").symlink_to(tmp_path / "missing")
    else:
        (
            source
            / {"pending": visit.JOURNAL, "wal": "taller.sqlite3-wal", "transfer": visit.GUARD}[
                reason
            ]
        ).write_bytes(b"pending")
    with pytest.raises(visit.VisitError):
        visit.rehearse(source)


def test_refuse_nonhistorical_before_export(app, draft, tmp_path, visit):
    target = tmp_path / "consulta.canamo"
    with pytest.raises(visit.VisitError, match="históricos"):
        visit.rehearse(app.db.root, save=target, password="clave de ensayo")
    assert not target.exists()


def test_refuse_concurrent_source_change_after_snapshot(app, tmp_path, monkeypatch, visit):
    target = tmp_path / "consulta.canamo"
    original = visit.receive

    def changed(*args):
        counts = original(*args)
        app.contacts.save_customer({"name": "Alta simultánea"})
        return counts

    monkeypatch.setattr(visit, "receive", changed)
    with pytest.raises(visit.VisitError, match="origen cambió"):
        visit.rehearse(app.db.root, save=target, password="clave de ensayo")
    assert not target.exists()
