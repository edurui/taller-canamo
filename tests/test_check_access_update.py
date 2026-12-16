"""Aggregate-only preflight against a real temporary import ledger, with fake extraction."""

import importlib.util
import json
from pathlib import Path

import pytest

from taller import access_imports
from taller.access import digest_file
from test_access_imports import finish, load_file

SPEC = importlib.util.spec_from_file_location(
    "check_access_update", Path(__file__).resolve().parents[1] / "scripts/check_access_update.py"
)
update = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(update)
SECRET = "PRIVATE_SENTINEL_XYZZY"


def original():
    return {
        "Clientes": [
            {"Cod_cli": 0, "Cliente": SECRET, "Matricula": "0000XYZ", "Cif o Nif": ""},
            {"Cod_cli": 1, "Cliente": "Dos", "Matricula": "0001XYZ", "Cif o Nif": ""},
        ],
        "Facturas": [{"COD_CLI": 0, "FACTURA": 0}, {"COD_CLI": 1, "FACTURA": 0}],
        "DETALLE": [
            {
                "COD_CLI": key,
                "FACTURA": 0,
                "CANTIDAD": 1,
                "CONCEPTO": SECRET,
                "PRECIO": 3,
                "TOTAL": 3,
                "FECHAFACTURA": "2026-03-01",
            }
            for key in (0, 1)
        ],
        SECRET: [{SECRET: SECRET}],
    }


def extract(path, destination):
    destination.mkdir(parents=True)
    data = json.loads(path.read_text(encoding="utf-8"))
    manifest = {
        "format": "canamo-access-raw-v1",
        "read_only": True,
        "links_followed": 0,
        "expressions": False,
        "tables": [],
    }
    for i, (name, rows) in enumerate(data.items()):
        filename = f"table-{i}.jsonl"
        table = {
            "name": name,
            "rows": len(rows),
            "linked": False,
            "file": filename,
            "columns": [{"name": col, "type": "TEXT"} for col in rows[0]],
            "primary_key": [],
        }
        manifest["tables"].append(table)
        (destination / filename).write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
        )
    return manifest


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture(name="baseline")
def imported_baseline(app, monkeypatch, tmp_path):
    monkeypatch.setattr(access_imports, "extract_access", extract)
    monkeypatch.setattr(update, "extract_access", extract)
    monkeypatch.setattr(update.tempfile, "tempdir", str(tmp_path))
    path = save(tmp_path / f"{SECRET}.mdb", original())
    batch = load_file(app, path)
    app.imports.map(batch["batch_id"], batch["profile"])
    assert finish(app, batch["batch_id"])["balanced"]
    return path, app.db.root, batch


def snapshot(directory):
    return {f.relative_to(directory): digest_file(f) for f in directory.rglob("*") if f.is_file()}


def run(baseline, capsys, code):
    source, data, _ = baseline
    before = snapshot(source.parent)
    assert update.main([str(source), "--data", str(data)]) == code
    result = capsys.readouterr()
    assert snapshot(source.parent) == before
    for private in (SECRET, str(source.parent), "0001XYZ", "0000XYZ", digest_file(source)):
        assert private not in result.out + result.err
    if code == 2:
        assert not result.out and result.err
        return None
    return json.loads(result.out)


def test_same_data_with_reordered_rows_does_not_change_any_file(baseline, capsys):
    data = original()
    for rows in data.values():
        rows.reverse()
    save(baseline[0], data)
    report = run(baseline, capsys, 0)
    assert not report["requiere_revision"]
    for entry in report["frente_a_importacion"].values():
        assert entry["ya_importados"] == entry["sin_cambios_de_origen"] == 2
        assert entry["candidatos_sin_aprobar"] == 0
    assert all(v["solo_antes"] == v["solo_ahora"] == 0 for v in report["filas_access"].values())


def test_latest_diagnostic_is_different_from_imported_state_and_is_not_reapplied(
    app, baseline, capsys
):
    path, _, batch = baseline
    data = original()
    data["Clientes"][0]["Cliente"] = "Nueva identidad"
    data["Clientes"][0]["Cif o Nif"] = SECRET
    data["Clientes"].append({"Cod_cli": 2, "Cliente": SECRET, "Matricula": "0001-XYZ"})
    data["Facturas"].append({"COD_CLI": 0, "FACTURA": 1})
    data["DETALLE"].append(dict(data["DETALLE"][0], FACTURA=1))
    # A complete diagnostic-only copy is newer than the imported snapshot.
    load_file(app, save(path, data), batch["source_id"])
    data["DETALLE"].append(dict(data["DETALLE"][0], FACTURA=None))
    data[SECRET] *= 2
    save(path, data)
    report = run(baseline, capsys, 1)
    assert report["filas_access"]["otras"]["solo_ahora"] == 1
    assert report["filas_access"]["DETALLE"]["solo_ahora"] == 1
    assert report["claves_access"]["invoices"]["nuevas"] == 0
    assert report["frente_a_importacion"]["invoices"]["candidatos_sin_aprobar"] == 1
    problems = report["revision"]
    # Each vehicle keeps its entire customer source row as evidence. Changing
    # the row also changes that vehicle's fingerprint, in addition to the
    # customer record itself and the separate conflict on the other plate.
    assert report["frente_a_importacion"]["customers"]["cambios_por_revisar"] == 1
    assert report["frente_a_importacion"]["vehicles"]["cambios_por_revisar"] == 1
    assert problems["incidencias_bloqueantes"] == 3
    assert (
        problems["facturas_candidatas_cliente_cambiado"] == problems["lineas_de_esas_facturas"] == 1
    )
    assert problems["cambios_nombre_o_nif"] == 1
    assert problems["lineas_sin_clave"] == 1
    assert (
        problems["matriculas_compartidas"] == problems["matriculas_ya_asignadas_a_otra_clave"] == 1
    )


def test_duplicate_ambiguous_keys_missing_invoice_and_identical_header(baseline, capsys):
    data = original()
    data["Clientes"].append(dict(data["Clientes"][0]))
    data["Facturas"] = [data["Facturas"][1]] * 2
    data["DETALLE"] = [data["DETALLE"][1]]
    save(baseline[0], data)
    report = run(baseline, capsys, 1)
    assert report["claves_access"]["customers"]["duplicadas"] == 1
    assert report["frente_a_importacion"]["customers"]["en_revision"] == 2
    assert report["revision"]["cabeceras_duplicadas_sobrantes"] == 1
    assert report["frente_a_importacion"]["invoices"]["ausentes"] == 1
    assert report["filas_access"]["Facturas"]["solo_antes"] == 1


def test_local_edits_are_not_mistaken_for_unchanged_source(app, baseline, capsys):
    with app.db.transaction() as conn:
        conn.execute("UPDATE customers SET version=version+1 WHERE legacy_code='1'")
    clients = run(baseline, capsys, 1)["frente_a_importacion"]["customers"]
    assert clients["sin_cambios_de_origen"] == 2
    assert clients["versiones_modificadas_localmente"] == 1


@pytest.mark.parametrize(
    "problem",
    [
        "lost",
        "altered",
        "metadata",
        "wal",
        "restoring",
        "lock",
        "schema",
        "linked",
        "error",
        "interrupted",
        "multiple_sources",
    ],
)
def test_fail_closed_and_never_echo_source_errors(app, baseline, capsys, monkeypatch, problem):
    path, data, batch = baseline
    previous = data / "imports" / batch["batch_id"] / "source.bin"
    if problem == "lost":
        previous.unlink()
    elif problem == "altered":
        previous.write_text(SECRET)
    elif problem == "metadata":
        metadata = previous.with_name("diagnostic.json")
        save(
            metadata, {**json.loads(metadata.read_text(encoding="utf-8")), "source_sha256": SECRET}
        )
    elif problem == "wal":
        (data / "taller.sqlite3-wal").write_text(SECRET)
    elif problem == "restoring":
        (data / update.JOURNAL).write_text(SECRET)
    elif problem == "lock":
        path.with_suffix(".ldb").touch()
    elif problem == "schema":
        save(path, {**original(), "additional_table": [{SECRET: SECRET}]})
    elif problem == "linked":

        def linked(*args):
            manifest = extract(*args)
            manifest["tables"][-1]["linked"] = True
            return manifest

        monkeypatch.setattr(update, "extract_access", linked)
    elif problem == "error":
        path.write_text(SECRET)
    elif problem == "interrupted":
        with app.db.transaction() as conn:
            conn.execute("UPDATE import_batches SET status='paused'")
    elif problem == "multiple_sources":
        load_file(app, path)
    run(baseline, capsys, 2)
