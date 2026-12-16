"""Ensayo temporal de altas nuevas de Access sobre una copia de la previsualización.

Nunca modifica el MDB ni el directorio indicado en --data. Sin --save no genera
ningún archivo persistente. El resultado es para consulta, no para el corte.
Salida 0 sin alertas, 1 si hay diferencias por revisar, 2 si el ensayo no termina.
"""

import argparse
import base64
from collections import Counter
from contextlib import closing
from getpass import getpass
import hashlib
import json
from pathlib import Path
import sys
import tempfile

import check_access_update as audit
from rehearse_visit import App, VisitError, check, inventory, rehearse, snapshot
from taller.access import CHUNK_BYTES, Staging
from taller.access_mapping import ENTITIES
from taller.access_writer import TABLES
from taller.validation import plate


def load(app, path, source_id, profile):
    upload = app.imports.upload_start(
        "visita" + path.suffix.lower(), path.stat().st_size, source_id
    )
    batch = upload["upload_id"]
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_BYTES):
            app.imports.upload_chunk(
                batch, stream.tell() - len(chunk), base64.b64encode(chunk).decode()
            )
    diagnostic = app.imports.diagnose(batch)["diagnostic"]
    check(
        diagnostic["read_only"] is True
        and not diagnostic["links_followed"]
        and not diagnostic["expressions"]
        and not any(t["linked"] for t in diagnostic["tables"]),
        "El MDB contiene vínculos o contenido que requiere revisión manual.",
    )
    schema = {t["name"]: (t["columns"], t["primary_key"]) for t in diagnostic["tables"]}
    check(len(schema) == len(diagnostic["tables"]), "Hay tablas repetidas.")
    app.imports.map(batch, profile)
    return batch, schema, diagnostic["source_sha256"]


def reserved_references(previous, stage, profile):
    """Reserva referencias incluso cuando la falta de titular impide crear un registro."""
    header = profile["invoices"]
    number = header["fields"]["full_number"]
    detail_key = profile["lines"]["invoice_key"]
    registration = profile["vehicles"]["fields"]["plate"]
    check(
        number
        and registration
        and header["key"].count(number) == 1
        and len(header["key"]) == len(detail_key),
        "No se puede identificar de forma inequívoca el número de factura o la matrícula.",
    )
    # El importador empareja las partes de las claves por posición. La columna
    # del número puede llamarse de forma distinta en cabeceras y en líneas.
    detail_number = detail_key[header["key"].index(number)]

    def values(entity, column):
        table = profile[entity]["table"]
        # Los datos mapeados pierden campos al quedar una fila en cuarentena.
        # En el nuevo MDB solo se reservan las filas apartadas, para que las
        # líneas válidas de una misma factura no cuenten como duplicados.
        old = previous.execute("SELECT data FROM raw_rows WHERE table_name=?", (table,))
        held = stage.execute(
            "SELECT r.data FROM row_decisions d JOIN raw_rows r USING(table_name,row_number) "
            "WHERE d.entity=? AND d.table_name=? AND d.disposition='quarantine'",
            (entity, table),
        )
        for rows in (old, held):
            for (raw,) in rows:
                value = json.loads(raw).get(column)
                if value is not None and str(value).strip():
                    yield str(value).strip()

    numbers = set(values("invoices", number))
    numbers.update(values("lines", detail_number))
    return numbers, {plate(value) for value in values("vehicles", registration)}


def plan(previous, stage, db, profile):
    """Solo altas con clave estable, inédita y sin conflicto. Nunca sustituye ni vincula."""
    blocked = {
        tuple(pair)
        for pair in stage.execute("SELECT entity,source_key FROM incidents WHERE level='error'")
    }
    customers = set()
    allowed = set()
    reasons = {}
    tax_ids = Counter(
        plate(r[0])
        for r in stage.execute(
            "SELECT json_extract(payload,'$.tax_id') FROM records WHERE entity='customers'"
        )
        if r[0]
    )
    existing_ids = {
        plate(r[0]) for r in db.execute("SELECT tax_id FROM customers WHERE tax_id!=''")
    }
    numbers = Counter(
        str(r[0]).strip()
        for r in stage.execute(
            "SELECT json_extract(payload,'$.full_number') FROM records WHERE entity='invoices'"
        )
        if r[0] is not None
    )
    used, reserved_plates = reserved_references(previous, stage, profile)
    used.update(
        str(r[0]).strip()
        for r in db.execute("SELECT full_number FROM documents WHERE kind='invoice'")
    )
    for entity in ENTITIES:
        old = audit.keys(previous, entity)
        new = audit.keys(stage, entity)
        for key, action, raw in stage.execute(
            "SELECT source_key,action,payload FROM records WHERE entity=?", (entity,)
        ):
            value = json.loads(raw)
            reason = None
            if (entity, key) in blocked or action == "replace":
                reason = "Conflicto o modificación del original"
            elif action == "quarantine":
                continue
            elif not new.get(key) or value.get("invalid"):
                reason = "Clave no estable o duplicada"
            elif action == "unchanged":
                if entity == "customers" and old.get(key) == new[key]:
                    customers.add(key)
                continue
            elif action != "insert" or key in old:
                reason = "Referencia anterior sin aprobar"
            elif entity == "customers":
                tax = plate(value.get("tax_id") or "")
                if tax and (tax_ids[tax] != 1 or tax in existing_ids):
                    reason = "NIF compartido"
            elif value.get("customer_key") not in customers:
                reason = "Identidad de cliente pendiente"
            elif entity == "vehicles" and plate(value["plate"]) in reserved_plates:
                reason = "Matrícula pendiente de verificar"
            elif entity == "invoices":
                number = str(value.get("full_number") or "").strip()
                if not number or numbers[number] != 1 or number in used:
                    reason = "Numeración pendiente"
                elif (
                    not value.get("lines")
                    or value.get("header_state") != "source"
                    or value.get("date_state") != "known"
                    or value.get("vehicle_key")
                    or any(line.get("amount_raw") is None for line in value["lines"])
                ):
                    reason = "Revisar original de factura"
            if reason:
                reasons[entity + ":" + key] = {
                    "skip": True,
                    "reason": "Ensayo de consulta. " + reason,
                }
            else:
                allowed.add((entity, key))
                if entity == "customers":
                    customers.add(key)
    return reasons, allowed


def preserved(db):
    result = {}
    for table in (
        *TABLES.values(),
        "vehicle_owners",
        "historical_review_versions",
        "document_payment_baselines",
        "payments",
        "series",
        "fiscal_records",
        "fiscal_outbox",
        "stock_movements",
        "events",
        "historical_review_current",
    ):
        result[table] = Counter(
            hashlib.sha256(repr(tuple(row)).encode()).digest()
            for row in db.execute("SELECT * FROM " + table)
        )
    return result


def simulate(app, batch, profile, decisions, allowed):
    preview = app.imports.map(batch, profile, resolutions=decisions)
    check(not preview["incident_counts"]["error"], "Quedan errores de mapeo. Revisa el MDB.")
    check(
        set(preview["actions"]) <= {"insert", "unchanged", "quarantine", "skip"},
        "Acción no permitida.",
    )
    with closing(Staging(app.imports._folder(batch)).connect()) as stage:
        inserts = [
            (r[0], r[1])
            for r in stage.execute("SELECT entity,source_key FROM records WHERE action='insert'")
        ]
    check(
        len(inserts) == len(allowed) and set(inserts) == allowed,
        "Las altas han cambiado al revisar el lote.",
    )
    expected = {name: sum(entity == name for entity, _ in allowed) for name in ENTITIES}
    with app.db.read() as db:
        initial = preserved(db)
    while True:
        result = app.imports.simulate(batch, 500, acknowledge_warnings=True)
        if result["done"]:
            break
    check(result["counts"] == expected, "La simulación difiere de lo previsto.")
    with app.db.read() as db:
        check(preserved(db) == initial, "La simulación alteró datos.")
    while True:
        result = app.imports.run(batch, 500)
        if result["done"]:
            break
    check(result["summary"]["counts"] == expected, "El ensayo difiere de la simulación.")
    check(app.imports.reconcile(batch)["balanced"], "Falta conciliar el ensayo.")
    with app.db.read() as db:
        after = preserved(db)
    changes = {TABLES[entity]: count for entity, count in expected.items()}
    changes["historical_review_current"] = expected["invoices"]
    changes["historical_review_versions"] = expected["invoices"]
    changes["vehicle_owners"] = expected["vehicles"]
    for table, rows in initial.items():
        check(
            rows <= after[table] and after[table].total() - rows.total() == changes.get(table, 0),
            "Hay filas anteriores alteradas o recuentos inesperados.",
        )
    return {
        "altas": expected,
        "acciones": preview["actions"],
        "exclusiones": Counter(d["reason"] for d in decisions.values()),
        "conciliado_solo_incluidos": True,
    }


def prepare(app, path, work):
    with app.db.read() as db:
        old, source_id, profile, expected = audit.previous(app.db.root, db)
    previous, schema = audit.mapped(old, work / "anterior", profile)
    batch, updated, fingerprint = load(app, path, source_id, profile)
    check(updated == schema, "Cambió la estructura de Access. Revisa el perfil.")
    stage = Staging(app.imports._folder(batch))
    with (
        closing(previous.connect()) as prior,
        closing(stage.connect()) as current,
        app.db.read() as db,
    ):
        report = audit.compare(prior, current, db, source_id, profile, schema)
        check(
            not any(
                item["versiones_modificadas_localmente"] or item["ausentes"]
                for item in report["frente_a_importacion"].values()
            ),
            "Hay registros locales editados o ausentes del MDB. Revisa antes de continuar.",
        )
        reasons, allowed = plan(prior, current, db, profile)
    report["ensayo"] = simulate(app, batch, profile, reasons, allowed)
    check(audit.digest_file(old) == expected, "El MDB anterior cambió.")
    # Reclassify the complete input against a new batch, but never commit this second batch.
    retry, _, second = load(app, path, source_id, profile)
    check(second == fingerprint, "La copia de Access ha cambiado.")
    with (
        closing(previous.connect()) as prior,
        closing(Staging(app.imports._folder(retry)).connect()) as current,
        app.db.read() as db,
    ):
        _, remaining = plan(prior, current, db, profile)
        check(not remaining, "Repetir el lote generaría altas adicionales.")
        for entity, key in allowed:
            rows = current.execute(
                "SELECT action FROM records WHERE entity=? AND source_key=?", (entity, key)
            ).fetchall()
            check(
                len(rows) == 1 and rows[0][0] == "unchanged",
                "La segunda lectura no reconoce todas las altas.",
            )
    app.imports.discard(retry, "Segunda lectura temporal para comprobar duplicados")
    report["ensayo"]["repeticion_sin_altas"] = True
    return report, fingerprint


def trial(data, mdb, *, save=None):
    data = data.resolve(strict=True)
    mdb = mdb.resolve(strict=True)
    before, fingerprint = inventory(data), audit.closed_access(mdb)
    with tempfile.TemporaryDirectory(prefix="canamo-ensayo-") as directory:
        work = Path(directory)
        clone = work / "origen"
        clone.mkdir()
        snapshot(data, clone, before)
        app = App(clone)
        app.settings.internal_update("backup", "external_directory", "")
        report, processed = prepare(app, mdb, work)
        check(processed == fingerprint, "La copia de Access cambió antes de su lectura.")
        password = None
        if save is not None:
            check(not save.resolve().is_relative_to(data), "No guardes la copia en el origen.")
            check(sys.stdin.isatty(), "Revisa primero el ensayo desde una terminal interactiva.")
            print(json.dumps(report, indent=2))
            check(
                input(
                    "Se conservarán pendientes sin incluir en las altas. Para guardar escribe SOLO CONSULTA: "
                )
                == "SOLO CONSULTA",
                "Cancelado.",
            )
            password = getpass("Contraseña para la copia de consulta: ")
            check(password == getpass("Repite la contraseña: "), "Las contraseñas no coinciden.")

        def check_inputs():
            check(
                inventory(data) == before and audit.closed_access(mdb) == fingerprint,
                "El origen cambió. Vuelve a obtener una copia con Access cerrado.",
            )

        check_inputs()
        report["copia"] = rehearse(clone, save=save, password=password, check_inputs=check_inputs)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mdb", type=Path, help="Copia cerrada de Access")
    parser.add_argument("--data", type=Path, required=True, help="Directorio del ensayo, cerrado")
    parser.add_argument(
        "--save", type=Path, help="Solo tras revisar las diferencias. Copia cifrada de consulta."
    )
    args = parser.parse_args()
    try:
        report = trial(args.data, args.mdb, save=args.save)
    except (VisitError, audit.Stop) as exc:
        parser.error(str(exc))
    except Exception as exc:
        parser.error(f"Ensayo incompleto ({type(exc).__name__}). Revisa las copias y el perfil.")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print("Solo ensayo de consulta. El origen sigue intacto.", file=sys.stderr)
    return int(report["requiere_revision"])


if __name__ == "__main__":
    raise SystemExit(main())
