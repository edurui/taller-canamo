"""Solo datos sintéticos. El origen y el MDB deben sobrevivir byte a byte."""

from pathlib import Path
import sys
import pytest
from test_check_access_update import (
    SECRET,
    imported_baseline,  # noqa: F401 - registra la fixture baseline en este módulo
    extract,
    original,
    save,
    snapshot,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import stage_access_visit as visit  # noqa: E402


@pytest.fixture
def rehearsal(baseline, monkeypatch):
    monkeypatch.setattr(visit.audit, "extract_access", extract)
    return baseline[:2]


def extra_invoice(data, owner, number):
    data["Facturas"].append({"COD_CLI": owner, "FACTURA": number})
    data["DETALLE"].append(dict(data["DETALLE"][0], COD_CLI=owner, FACTURA=number))


def test_new_rows_are_consultation_only_and_no_changes_to_original(rehearsal):
    mdb, directory = rehearsal
    value = original()
    value["Clientes"].append(
        dict(value["Clientes"][0], Cod_cli=4, Cliente="Cuatro", Matricula="0004XYZ")
    )
    extra_invoice(value, 4, 4)
    extra_invoice(value, 1, 5)
    save(mdb, value)
    before = snapshot(mdb.parent)
    report = visit.trial(directory, mdb)
    assert report["ensayo"]["altas"] == {"customers": 1, "vehicles": 1, "invoices": 2}
    assert report["ensayo"]["repeticion_sin_altas"]
    assert report["copia"]["counts"]["documents"] == 4
    assert report["copia"]["source_unchanged"] and not report["copia"]["saved"]
    assert SECRET not in str(report)
    assert snapshot(mdb.parent) == before


def test_changed_identity_shared_plate_and_repeated_invoice_remain_pending(rehearsal):
    mdb, directory = rehearsal
    value = original()
    value["Clientes"][1]["Cliente"] = "Cambio"
    value["Clientes"].append(
        dict(value["Clientes"][0], Cod_cli=4, Cliente="Cuatro", Matricula="0000-XYZ")
    )
    extra_invoice(value, 1, 4)
    extra_invoice(value, 0, 5)
    extra_invoice(value, 4, 5)
    extra_invoice(value, 0, 6)
    save(mdb, value)
    before = snapshot(mdb.parent)
    report = visit.trial(directory, mdb)
    assert report["ensayo"]["altas"] == {"customers": 1, "vehicles": 0, "invoices": 1}
    assert report["revision"]["facturas_candidatas_cliente_cambiado"] == 1
    assert report["ensayo"]["conciliado_solo_incluidos"] and report["requiere_revision"]
    assert snapshot(mdb.parent) == before


def test_refuse_missing_historical_rows_or_schema_change(rehearsal):
    mdb, directory = rehearsal
    value = original()
    value["DETALLE"].pop()
    value["Facturas"].pop()
    save(mdb, value)
    with pytest.raises(visit.VisitError, match="ausentes"):
        visit.trial(directory, mdb)
    value[SECRET][0]["otra"] = 1
    save(mdb, value)
    with pytest.raises(visit.VisitError, match="estructura"):
        visit.trial(directory, mdb)


def test_same_input_rehearses_no_new_records(rehearsal):
    mdb, directory = rehearsal
    report = visit.trial(directory, mdb)
    assert sum(report["ensayo"]["altas"].values()) == 0
    assert not report["copia"]["fiscal_activated"]
    assert report["copia"]["recovery"] == "transfer_required"


def test_rehearsal_needs_explicit_review_for_persistent_file(rehearsal, monkeypatch, tmp_path):
    mdb, directory = rehearsal
    output = tmp_path / "copia.canamo"
    monkeypatch.setattr(visit.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda label: "Cancelar")
    with pytest.raises(visit.VisitError, match="Cancelado"):
        visit.trial(directory, mdb, save=output)
    assert not output.exists()


def test_reassigned_pending_references_are_not_safe_new_rows(app, rehearsal):
    from test_access_imports import load_file

    mdb, directory = rehearsal
    value = original()
    value["Clientes"].append(
        dict(value["Clientes"][0], Cod_cli=4, Cliente="Cuatro", Matricula="0044ABC")
    )
    extra_invoice(value, 1, 900)
    load_file(app, save(mdb, value), app.imports.sources()[0]["id"])
    value["Clientes"][-1].update(Cod_cli=5, Cliente="Cinco", Matricula="0044-ABC")
    value["Facturas"][-1]["COD_CLI"] = 0
    value["DETALLE"][-1]["COD_CLI"] = 0
    report = visit.trial(directory, save(mdb, value))
    assert report["ensayo"]["altas"] == {"customers": 1, "vehicles": 0, "invoices": 0}
    assert sum(report["ensayo"]["exclusiones"].values()) == 2


@pytest.mark.parametrize("entity", ["header", "detail", "vehicle"])
@pytest.mark.parametrize("when", ["previous", "current"])
def test_missing_owner_reserves_raw_references(app, rehearsal, entity, when):
    from test_access_imports import load_file

    mdb, directory = rehearsal
    value = original()
    if entity == "header":
        value["Facturas"].append({"COD_CLI": None, "FACTURA": 900})
    elif entity == "detail":
        value["DETALLE"].append(dict(value["DETALLE"][0], COD_CLI=None, FACTURA=900))
    else:
        value["Clientes"].append(dict(value["Clientes"][0], Cod_cli=None, Matricula="0044-ABC"))
    if when == "previous":
        load_file(app, save(mdb, value), app.imports.sources()[0]["id"])
        value = original()
    value["Clientes"].append(
        dict(value["Clientes"][0], Cod_cli=4, Cliente="Cuatro", Matricula="0044ABC")
    )
    extra_invoice(value, 4, 900)
    extra_invoice(value, 1, 901)
    save(mdb, value)
    before = snapshot(mdb.parent)
    report = visit.trial(directory, mdb)
    assert report["ensayo"]["altas"] == {
        "customers": 1,
        "vehicles": 0 if entity == "vehicle" else 1,
        "invoices": 2 if entity == "vehicle" else 1,
    }
    assert report["requiere_revision"] and report["ensayo"]["repeticion_sin_altas"]
    assert report["ensayo"]["conciliado_solo_incluidos"]
    assert sum(report["ensayo"]["exclusiones"].values()) == 1
    assert snapshot(mdb.parent) == before


@pytest.mark.parametrize("concurrent", [True, False])
def test_export_checks_real_inputs_after_trial(rehearsal, monkeypatch, tmp_path, concurrent):
    import rehearse_visit

    mdb, directory = rehearsal
    output = tmp_path / "consulta.canamo"
    monkeypatch.setattr(visit.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda label: "SOLO CONSULTA")
    monkeypatch.setattr(visit, "getpass", lambda label: "Solo clave de pruebas")
    original_receive = rehearse_visit.receive

    def change_file(*args):
        counts = original_receive(*args)
        if concurrent:
            mdb.write_bytes(b"MDB actualizado durante el ensayo")
        return counts

    monkeypatch.setattr(rehearse_visit, "receive", change_file)
    if concurrent:
        with pytest.raises(visit.VisitError, match="origen cambió"):
            visit.trial(directory, mdb, save=output)
        assert not output.exists()
    else:
        report = visit.trial(directory, mdb, save=output)
        assert report["copia"]["saved"] and output.read_bytes().startswith(rehearse_visit.MAGIC)
