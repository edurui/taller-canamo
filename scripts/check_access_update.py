"""Diagnóstico local de una copia cerrada de Access frente al último MDB y a SQLite.

Uso: python -B scripts/check_access_update.py copia.mdb --data DIRECTORIO_DE_DATOS
Cierra ambas aplicaciones antes de empezar. Usa el mismo ordenador y la carpeta de
datos del ensayo importado. Las dos extracciones y el mapeo se eliminan al terminar.
Salida 0: comparación sin alertas. 1: comparar manualmente. 2: diagnóstico incompleto.
Ningún resultado autoriza altas, sustituciones, borrados ni el corte de facturación.
"""

import argparse
from collections import Counter
from contextlib import closing, nullcontext
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from taller.access import Staging, digest_file, extract_access
from taller.access_mapping import ENTITIES, fingerprint, map_tables
from taller.access_writer import AccessWriter, TABLES
from taller.backups import JOURNAL
from taller.validation import plate


class Stop(Exception):
    """Only constant, non-sensitive messages may be shown by the CLI."""


def check(ok, message):
    if not ok:
        raise Stop(message)


def closed_database(path):
    check(path.is_file() and not path.is_symlink(), "No se encuentra la base local del ensayo.")
    check(not (path.parent / JOURNAL).exists(), "Hay una restauración pendiente de recuperación.")
    for suffix in ("-wal", "-journal"):
        side = path.with_name(path.name + suffix)
        check(
            not side.is_symlink() and (not side.exists() or not side.stat().st_size),
            "Hay una transacción pendiente. Cierra la aplicación correctamente y vuelve a probar.",
        )
    return digest_file(path)


def closed_access(path):
    check(
        path.suffix.lower() in (".mdb", ".accdb") and path.is_file(),
        "Selecciona una copia MDB o ACCDB completa.",
    )
    check(
        not any(path.with_suffix(ext).exists() for ext in (".ldb", ".laccdb", ".LDB", ".LACCDB")),
        "La copia parece abierta en Access. Ciérralo y obtén una copia nueva.",
    )
    return digest_file(path)


def previous(data, db):
    # The complete copy may be a diagnostic-only batch. The last *applied*
    # batch can be just a derived ZIP containing a handful of additions.
    batches = db.execute(
        "SELECT id,source_id,source_digest,status,profile,created_at FROM import_batches "
        "WHERE status!='reverted' ORDER BY created_at DESC, rowid DESC"
    ).fetchall()
    check(len({b["source_id"] for b in batches}) == 1, "Se necesita un único origen de Access.")
    check(
        not any(b["status"] in ("running", "paused") for b in batches),
        "Hay una importación parcial. Revisa ese lote antes de comparar.",
    )
    profiles = {b["profile"] for b in batches if b["status"] == "completed"}
    check(len(profiles) == 1, "No se ha identificado un único perfil ya aplicado.")
    profile = json.loads(profiles.pop())
    check(
        profile["options"]["preservation"] == "partial"
        and all(profile[e]["table"] for e in (*ENTITIES, "lines")),
        "Se necesita el perfil de históricos parciales del taller.",
    )
    for batch in batches:
        check(re.fullmatch(r"[a-f0-9-]{36}", batch["id"]), "Identificador de lote no válido.")
        folder = data / "imports" / batch["id"]
        check(folder.resolve() == folder, "El expediente de importación contiene enlaces.")
        upload, diagnostic = folder / "upload.json", folder / "diagnostic.json"
        check(
            not upload.is_symlink() and not diagnostic.is_symlink(),
            "Hay enlaces en los metadatos de importación.",
        )
        info = json.loads(upload.read_text(encoding="utf-8"))
        metadata = json.loads(diagnostic.read_text(encoding="utf-8"))
        check(
            metadata["source_sha256"] == batch["source_digest"]
            and info["source_id"] == batch["source_id"]
            and info["suffix"] == Path(metadata["name"]).suffix.lower(),
            "Los metadatos del lote no coinciden con el origen conservado.",
        )
        if info["suffix"] not in (".mdb", ".accdb"):
            continue
        path = folder / "source.bin"
        check(
            path.is_file()
            and not path.is_symlink()
            and digest_file(path) == batch["source_digest"],
            "El archivo Access del último lote completo falta o ha cambiado.",
        )
        check(json.loads(batch["profile"]) == profile, "El último MDB usa otro perfil.")
        return path, batch["source_id"], profile, batch["source_digest"]
    raise Stop("No se conserva un MDB completo en los lotes del ensayo.")


def mapped(path, directory, profile):
    manifest = extract_access(path, directory / "tables")
    check(
        manifest["read_only"] is True
        and not manifest["expressions"]
        and not manifest["links_followed"]
        and not any(t["linked"] for t in manifest["tables"]),
        "Hay vínculos o tablas sin verificar. No se puede comparar la copia completa.",
    )
    schema = {t["name"]: (t["columns"], t["primary_key"]) for t in manifest["tables"]}
    check(len(schema) == len(manifest["tables"]), "Hay tablas repetidas en la extracción.")
    stage = Staging(directory)
    stage.load_extracted(manifest, directory / "tables")
    map_tables(stage, profile, manifest)
    return stage, schema


def raw_delta(old, new, schema):
    # Compare every occurrence, even identical duplicate rows and tables outside
    # the mapping. Never expose an arbitrary source-provided name in a report.
    def rows(conn, table):
        return Counter(
            fingerprint(json.loads(r[0]))
            for r in conn.execute("SELECT data FROM raw_rows WHERE table_name=?", (table,))
        )

    result = {}
    for table in sorted(schema):
        before, after = rows(old, table), rows(new, table)
        label = table if table in ("Clientes", "Facturas", "DETALLE", "Codigos_Postal") else "otras"
        amounts = result.setdefault(label, Counter())
        amounts.update(
            antes=before.total(),
            ahora=after.total(),
            solo_antes=(before - after).total(),
            solo_ahora=(after - before).total(),
        )
    return result


def keys(conn, entity):
    # Keys based on row positions are not stable identities. Duplicate keys
    # remain separately visible and cannot mask a changed unique record.
    return {
        r[0]: r[1] if r[2] == 1 else None
        for r in conn.execute(
            "SELECT source_key,min(source_hash),count(*) FROM records "
            "WHERE entity=? AND source_key LIKE '[%' GROUP BY source_key",
            (entity,),
        )
    }


def compare(old, new, db, source_id, profile, schema):
    rows = raw_delta(old, new, schema)
    report = {"filas_access": rows, "claves_access": {}, "frente_a_importacion": {}}
    imported = {}
    changed_clients = set()
    for entity in ENTITIES:
        before, after = keys(old, entity), keys(new, entity)
        report["claves_access"][entity] = {
            "nuevas": len(after.keys() - before.keys()),
            "ausentes": len(before.keys() - after.keys()),
            "modificadas": sum(before[k] != after[k] for k in before.keys() & after.keys()),
            "duplicadas": sum(v is None for v in after.values()),
        }
        active = {}
        edited = set()
        for key, digest, changed, missing in db.execute(
            "SELECT i.source_key, i.source_hash, "
            "json_extract(i.imported_state,'$.row.version') IS NOT target.version, target.id IS NULL "
            f"FROM import_records i LEFT JOIN {TABLES[entity]} target ON target.id=i.target_id "
            "WHERE i.active=1 AND i.source_id=? AND i.entity=?",
            (source_id, entity),
        ):
            check(not missing, "Hay registros importados sin destino. Revisa la copia local.")
            active[key] = digest
            if changed:
                edited.add(key)
        imported[entity] = active
        actions = Counter(
            r[0] for r in new.execute("SELECT action FROM records WHERE entity=?", (entity,))
        )
        report["frente_a_importacion"][entity] = {
            "ya_importados": len(active),
            "sin_cambios_de_origen": actions["unchanged"],
            "versiones_modificadas_localmente": len(edited),
            "candidatos_sin_aprobar": actions["insert"],
            "cambios_por_revisar": actions["replace"],
            "en_revision": actions["quarantine"],
            "ausentes": len(active.keys() - after.keys()),
        }
        if entity == "customers":
            changed_clients = {k for k in active if active[k] != after.get(k)} | edited

    # New invoices referring to an identity reused in Access must be held
    # even when the wizard classifies the invoice itself as an insertion.
    fields = profile["customers"]["fields"]
    identity_changes = 0
    for key in changed_clients:
        row = new.execute(
            "SELECT payload FROM records WHERE entity='customers' AND source_key=? AND action='replace'",
            (key,),
        ).fetchone()
        if row:
            current = json.loads(row[0])
            source = db.execute(
                "SELECT original_json FROM import_records WHERE source_id=? AND entity='customers' "
                "AND source_key=? AND active=1",
                (source_id, key),
            ).fetchone()
            original = json.loads(source[0])["row"]
            identity_changes += any(
                str(original.get(fields.get(f)) or "") != current[f] for f in ("name", "tax_id")
            )
    plates = Counter()
    collisions = 0
    existing = {r[0] for r in db.execute("SELECT plate_normalized FROM vehicles")}
    for key, payload in new.execute(
        "SELECT source_key,payload FROM records WHERE entity='vehicles'"
    ):
        value = plate(json.loads(payload).get("plate"))
        if value:
            plates[value] += 1
            collisions += value in existing and key not in imported["vehicles"]
    suspect = suspect_lines = 0
    for row in new.execute(
        "SELECT payload FROM records WHERE entity='invoices' AND action='insert'"
    ):
        invoice = json.loads(row[0])
        if invoice.get("customer_key") in changed_clients:
            suspect += 1
            suspect_lines += len(invoice["lines"])
    report["revision"] = {
        "incidencias_bloqueantes": new.execute(
            "SELECT count(*) FROM incidents WHERE level='error'"
        ).fetchone()[0],
        "avisos_del_asistente": new.execute(
            "SELECT count(*) FROM incidents WHERE level='warning'"
        ).fetchone()[0],
        "cambios_nombre_o_nif": identity_changes,
        "facturas_candidatas_cliente_cambiado": suspect,
        "lineas_de_esas_facturas": suspect_lines,
        "matriculas_compartidas": sum(count > 1 for count in plates.values()),
        "matriculas_ya_asignadas_a_otra_clave": collisions,
        "cabeceras_duplicadas_sobrantes": new.execute(
            "SELECT count(*)-count(DISTINCT source_key) FROM row_decisions "
            "WHERE entity='invoices' AND rule='duplicate_identical_header'"
        ).fetchone()[0],
        "lineas_sin_clave": new.execute(
            "SELECT count(*) FROM row_decisions WHERE entity='lines' AND rule='line_identity_incomplete'"
        ).fetchone()[0],
        "lineas_apartadas_total": new.execute(
            "SELECT count(*) FROM row_decisions WHERE entity='lines' AND disposition='quarantine'"
        ).fetchone()[0],
        "historicos_locales_sin_estimacion": db.execute(
            "SELECT count(*) FROM historical_review_current WHERE state='pending_review'"
        ).fetchone()[0],
    }
    report["requiere_revision"] = (
        any(report["revision"].values())
        or any(x["solo_antes"] or x["solo_ahora"] for x in rows.values())
        or any(
            x["cambios_por_revisar"]
            or x["en_revision"]
            or x["ausentes"]
            or x["candidatos_sin_aprobar"]
            or x["versiones_modificadas_localmente"]
            for x in report["frente_a_importacion"].values()
        )
    )
    return report


def diagnose(source, data):
    source, data = Path(source).resolve(), Path(data).resolve()
    sqlite = data / "taller.sqlite3"
    baseline, candidate = closed_database(sqlite), closed_access(source)
    with closing(sqlite3.connect(sqlite.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        check(
            db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            and not db.execute("PRAGMA foreign_key_check").fetchone(),
            "La base local no supera la comprobación de integridad.",
        )
        original, source_id, profile, expected = previous(data, db)
        with tempfile.TemporaryDirectory(prefix="access-check-") as directory:
            root = Path(directory)
            old, schema = mapped(original, root / "previous", profile)
            new, updated = mapped(source, root / "candidate", profile)
            check(schema == updated, "Ha cambiado la estructura de Access. Revisa el mapeo.")
            # Use exactly the wizard's classification, with no resolutions.
            # Only the temporary staging database is writable. Never start App.
            writer = AccessWriter()
            writer.db = SimpleNamespace(read=lambda: nullcontext(db))
            writer._classify({"source_id": source_id}, new, {})
            with closing(old.connect()) as prior, closing(new.connect()) as staged:
                result = compare(prior, staged, db, source_id, profile, schema)
    check(
        closed_database(sqlite) == baseline
        and closed_access(source) == candidate
        and digest_file(original) == expected,
        "Alguno de los archivos cambió durante el diagnóstico. Repite con copias cerradas.",
    )
    return result


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Copia cerrada del nuevo Access.")
    parser.add_argument(
        "--data", type=Path, required=True, help="Carpeta que contiene taller.sqlite3 e imports."
    )
    options = parser.parse_args(args)
    try:
        report = diagnose(options.source, options.data)
    except Stop as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception:
        # Files, paths and library error messages may contain customer details.
        print(
            "Diagnóstico incompleto. Revisa el lector, el esquema y el expediente de Access.",
            file=sys.stderr,
        )
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    print(
        "Solo diagnóstico. Ningún cambio aplicado. Revisa las diferencias y simula antes de importar.",
        file=sys.stderr,
    )
    return int(report["requiere_revision"])


if __name__ == "__main__":
    raise SystemExit(main())
