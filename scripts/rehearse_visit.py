"""Ensaya una copia cifrada de consulta sobre dos directorios desechables.

Para el histórico importado antes del corte, con la previsualización cerrada.
Por defecto no conserva ningún archivo. --save necesita un nombre nuevo local
fuera del proyecto y una contraseña introducida en la terminal. No transfiere
el equipo, no activa facturación y nunca abre la aplicación sobre el origen.
"""

import argparse
import base64
from contextlib import closing
from getpass import getpass
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from taller.app import App  # noqa: E402
from taller.backups import GUARD, JOURNAL, MAGIC, SCHEMA_VERSION  # noqa: E402
from taller.errors import AppError  # noqa: E402

DATABASE = "taller.sqlite3"


class VisitError(Exception):
    """Mensajes que se pueden mostrar sin identificar a personas."""


def check(ok, message):
    if not ok:
        raise VisitError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def resources(root):
    files = {}
    for folder in ("assets", "pdfs", "imports"):
        parent = root / folder
        check(not parent.is_symlink(), "Enlace en la carpeta de recursos.")
        if not parent.exists():
            continue
        check(parent.is_dir(), "Carpeta de recursos incorrecta.")
        for path in parent.rglob("*"):
            check(not path.is_symlink(), "Enlace en los recursos.")
            if path.is_dir() or (folder == "imports" and path.name.startswith("simulation.")):
                continue
            check(path.is_file(), "Recurso no regular.")
            files[path.relative_to(root)] = digest(path)
    return files


def inventory(root):
    db = root / DATABASE
    check(db.is_file() and not db.is_symlink(), "Falta la base local o es un enlace.")
    for name in (JOURNAL, GUARD, DATABASE + "-journal", DATABASE + "-wal"):
        path = root / name
        check(
            not path.is_symlink()
            and (not path.exists() or (name.endswith("-wal") and path.stat().st_size == 0)),
            "Hay una recuperación, un traslado o escrituras pendientes. Cierra la aplicación y revisa el origen.",
        )
    return {Path(DATABASE): digest(db), **resources(root)}


def table_proof(connection):
    """Compara multiconjuntos, con duplicados y sin exportar filas."""
    names = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN ('sqlite_sequence','settings','audit')"
    )
    result = {}
    for (name,) in names:
        quoted = '"' + name.replace('"', '""') + '"'
        hashes = sorted(
            hashlib.sha256(repr(tuple(row)).encode()).digest()
            for row in connection.execute("SELECT * FROM " + quoted)
        )
        result[name] = (len(hashes), hashlib.sha256(b"".join(hashes)).digest())
    return result


def snapshot(root, destination, before):
    # La conexión inmutable no escribe WAL ni SHM. Se admite solo el origen cerrado y estable.
    uri = (root / DATABASE).as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as src:
        src.execute("PRAGMA trusted_schema=OFF")
        check(
            src.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION,
            "Revisa la versión de la base.",
        )
        check(
            src.execute("SELECT count(*) FROM documents WHERE status != 'historical'").fetchone()[0]
            == 0
            and not src.execute("SELECT 1 FROM fiscal_records LIMIT 1").fetchone()
            and not src.execute("SELECT 1 FROM series WHERE used != 0 LIMIT 1").fetchone(),
            "Esta herramienta es solo para históricos anteriores al corte.",
        )
        config = json.loads(src.execute("SELECT data FROM settings WHERE id=1").fetchone()[0])
        check(
            config["fiscal"]["mode"] == "local_test",
            "El origen debe ser la previsualización local.",
        )
        tables = table_proof(src)
        with closing(sqlite3.connect(destination / DATABASE)) as dst:
            src.backup(dst)
    for name, fingerprint in before.items():
        if name == Path(DATABASE):
            continue
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, target, follow_symlinks=False)
        check(
            not target.is_symlink() and digest(target) == fingerprint,
            "Recurso modificado durante la copia.",
        )
    return tables


def receive(backup, receiver, password):
    """El mismo protocolo por bloques que utiliza la ventana Copias y traslado."""
    upload = receiver.upload_start("consulta.canamo", backup.stat().st_size)
    with backup.open("rb") as stream:
        while block := stream.read(upload["chunk_bytes"]):
            upload = receiver.upload_chunk(
                upload["upload_id"], upload["offset"], base64.b64encode(block).decode("ascii")
            )
    preview = receiver.upload_finish(upload["upload_id"], password)
    receiver.restore(preview["token"], "RESTAURAR")
    return preview["counts"]


def save_verified(backup, target, expected, verify_origin):
    # Publicación exclusiva en un directorio local. No se reemplaza una copia existente.
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "consulta.canamo"
        with backup.open("rb") as source, stage.open("xb") as output:
            shutil.copyfileobj(source, output)
            output.flush()
            os.fsync(output.fileno())
        stage.chmod(0o600)
        check(digest(stage) == expected, "La copia guardada no coincide.")
        verify_origin()
        try:
            os.link(stage, target)
        except OSError as exc:
            raise VisitError(
                "No se pudo crear el archivo sin reemplazar otro. Usa una ruta local nueva "
                "con soporte de enlaces físicos y después copia el .canamo cifrado al USB."
            ) from exc


def rehearse(data, *, save=None, password=None, check_inputs=None):
    root = data.resolve(strict=True)
    if save is not None:
        check(
            save.suffix == ".canamo"
            and not save.exists()
            and not save.is_symlink()
            and not save.resolve().is_relative_to(root)
            and not save.resolve().is_relative_to(ROOT),
            "Usa un archivo .canamo nuevo fuera del proyecto y del origen.",
        )
        check(
            password and 10 <= len(password) <= 1024,
            "Se necesita una contraseña de 10 a 1024 caracteres.",
        )
    else:
        password = secrets.token_urlsafe(32)
    before = inventory(root)
    with tempfile.TemporaryDirectory(prefix="canamo-visita-") as temp:
        clone = Path(temp) / "origen"
        clone.mkdir()
        tables = snapshot(root, clone, before)
        source = App(clone)
        source.settings.internal_update("backup", "external_directory", "")
        result = source.backups._create(password, export=False)
        backup = clone / "backups" / result["name"]
        with backup.open("rb") as stream:
            check(result["encrypted"] and stream.read(len(MAGIC)) == MAGIC, "Falta cifrado.")
        check(digest(backup) == result["sha256"], "La copia ha cambiado.")
        dest = Path(temp) / "equipo de ensayo"
        counts = receive(backup, App(dest).backups, password)
        reopened = App(dest)
        guard = reopened.backups.recovery_status()
        check(
            guard["blocked"] and guard["reason"] == "transfer_required",
            "Falta el bloqueo de traslado.",
        )
        check(reopened.db.check_audit()["ok"], "Auditoría incorrecta.")
        with reopened.db.read() as conn:
            check(
                conn.execute("PRAGMA integrity_check").fetchall()[0][0] == "ok",
                "Integridad incorrecta.",
            )
            check(not conn.execute("PRAGMA foreign_key_check").fetchone(), "Relaciones rotas.")
            check(table_proof(conn) == tables, "Los datos restaurados no coinciden.")
        files = resources(dest)
        check(
            {Path(DATABASE): before[Path(DATABASE)], **files} == before,
            "Los recursos no coinciden.",
        )

        def verify_origin():
            check(
                inventory(root) == before,
                "El origen cambió durante el ensayo. Repite con la aplicación cerrada.",
            )
            if check_inputs is not None:
                check_inputs()

        if save is not None:
            save_verified(backup, save, result["sha256"], verify_origin)
        else:
            verify_origin()
        return {
            "ok": True,
            "counts": counts,
            "tables_verified": len(tables),
            "resources_verified": len(files),
            "encrypted": True,
            "source_unchanged": True,
            "recovery": guard["reason"],
            "saved": save is not None,
            "fiscal_activated": False,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True, help="Previsualización cerrada")
    parser.add_argument(
        "--save", type=Path, help="Opcional. Ruta local nueva para consulta cifrada"
    )
    args = parser.parse_args()
    password = None
    try:
        if args.save:
            check(sys.stdin.isatty(), "Introduce la contraseña en una terminal local interactiva.")
            password = getpass("Contraseña para la copia de consulta: ")
            check(password == getpass("Repite la contraseña: "), "Las contraseñas no coinciden.")
        report = rehearse(args.data, save=args.save, password=password)
    except VisitError as exc:
        parser.error(str(exc))
    except (OSError, sqlite3.Error, AppError, ValueError, KeyError, TypeError) as exc:
        parser.error(
            f"No se pudo validar la copia ({type(exc).__name__}). Revisa las rutas, el espacio y la base."
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
