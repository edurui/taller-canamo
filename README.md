# Automecánica Talleres El Cáñamo

Aplicación local de escritorio para un taller: **buscar cliente o matrícula → factura → imprimir**.
React + TypeScript + Tauri 2 + servicio Python + SQLite. Sin nube ni suscripción obligatoria.

**Edición de consulta y pruebas. La emisión fiscal real sigue bloqueada.**

[Descargar la última versión de Windows](https://github.com/edurui/taller-canamo/releases/latest)
· [Cómo preparar una actualización](docs/ACTUALIZACIONES.md)

La rama `pre` ejecuta las comprobaciones rápidas. Al integrar una versión nueva en
`main`, Actions compila el EXE sin datos, lo prueba en Windows, lo firma para el
actualizador y lo publica. Un cambio de datos de Access no requiere publicar.
La especificación principal es [PROMPT_MAESTRO_TALLER_CANAMO.md](PROMPT_MAESTRO_TALLER_CANAMO.md).
El [estado verificado](docs/ESTADO-VERIFICADO.md) y [registro de trabajo](docs/PROGRESO.md)
distinguen resultados ejecutados, desarrollo y dependencias externas.

Para instalar una copia de consulta en el taller, véase la
[guía de visita y actualización desde Access](docs/VISITA-TALLER.md).
Mantener separados el EXE sin datos y la copia cifrada preparada ese día.
El instalador privado de noviembre contiene datos de octubre y no sincroniza las altas.

## Preparación local

Python 3.13 y Node 22.22.2 en el entorno comprobado. Desde esta carpeta:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements-dev.lock
npm ci
python scripts/prepare_assistant_models.py
python scripts/prepare_access_runtime.py
npm run typecheck
npm run build
python -m pytest
```

La preparación de Access requiere un JDK 17 o posterior para construir el lector; el paquete final incluye su JRE. Los modelos pequeños de voz/OCR se descargan una vez, con hashes fijados, durante la preparación. La facturación no descarga modelos.

Formato y lint reproducibles (con el entorno anterior y Rust fijado en `src-tauri/rust-toolchain.toml`):

```bash
npm run lint:fix
npm run format
python -m ruff check --fix backend/taller scripts tests src-tauri/tests
python -m ruff format backend/taller scripts tests src-tauri/tests
python scripts/quality.py
```

`quality.py` solo comprueba: Prettier, ESLint sin advertencias, Ruff lint/formato,
rustfmt y Clippy de la biblioteca sin features de escritorio. Guarda comandos,
resultados y logs en `reports/quality/`; un error impide construir el instalador.
Los esquemas, fuentes, licencias de terceros, datos privados y documentos históricos
quedan fuera del formateo de código. `scripts/verify.py` añade las pruebas funcionales,
ambos typechecks y build; los tipos dinámicos `Row/any` del contrato RPC siguen
documentados, sin confundir pasar el lint con demostrar ausencia de cualquier error.

Previsualización para desarrollo con datos separados de cualquier taller real:

```bash
python scripts/run_preview.py --data /tmp/canamo-demo
```

La distribución al taller es Tauri con servicio empaquetado y datos persistentes del usuario.
No abrir index.html directamente: la interfaz necesita el servicio y token de sesión.

### Abrir el ensayo local ya importado (Linux)

En este equipo está preparada una copia persistente con los datos importados. Para abrirla:

```bash
npm run start
```

Compila la interfaz actual, usa Python de `.venv` sin activarlo a mano y abre el navegador
en `http://127.0.0.1:8765`. Mantener la terminal abierta; `Ctrl+C` detiene el servicio.
Los cambios se guardan en `${XDG_DATA_HOME:-$HOME/.local/share}/taller-canamo-preview/data`,
fuera de Git. El comando reutiliza esa base, no vuelve a importar ni borra datos.
Esta copia se ha preparado localmente; no forma parte del repositorio ni de un clon nuevo.
El ensayo original se conserva aparte, sin modificar.
Si la base conserva el esquema anterior, el primer arranque la migra con copia previa.

## Direcciones de clientes

Alta/edición de clientes incorpora sugerencias opcionales de direcciones españolas:
**CartoCiudad (IGN/CNIG) · CC BY 4.0**. Escribir al menos tres caracteres en Dirección
consulta el proveedor por Internet; elegir una sugerencia completa los campos disponibles.
Siempre se puede escribir, corregir y guardar manualmente, también sin conexión.
No hay API key ni coste por llamada configurado. [Uso, privacidad y límites](docs/DIRECCIONES.md).

## Verificación reproducible

```bash
npx playwright install chromium --no-shell
python scripts/verify.py --report reports/local-verification
```

Ejecuta dependencias, pytest, TypeScript, Vite y E2E con SQLite temporal real.
Guarda comandos, salidas y hashes; no envía a AEAT ni sustituye pruebas Windows.
Se ha ejecutado una ventana Tauri real Linux y el sidecar PyInstaller; consultar evidencias
y límites en los informes de `reports/` y en el estado verificado.
Git conserva los informes redactados (`reports/*.md`) y sus scripts de reproducción
(`reports/*.py`). Los resultados automáticos, capturas, trazas y logs quedan en disco,
fuera del repositorio; las rutas a esos artefactos requieren la ejecución local correspondiente.

`python scripts/package_source.py` genera un ZIP de fuentes con hashes individuales en
`build/entrega/`, sin datos privados, bases, dependencias instaladas ni artefactos. Los
motores y dependencias se reconstruyen con los locks y scripts incluidos.

## Windows

[Construcción para Windows](docs/BUILD-WINDOWS.md).
PREPARAR-WINDOWS.cmd instala desde locks y comprueba el entorno de desarrollo.
scripts/build_desktop.py prepara servicio y artefactos Tauri.
ABRIR-PREVISUALIZACION.cmd sirve para desarrollo. El cliente final no deberá instalar
Node, Python ni Rust. Para consultar las pruebas del candidato y las limitaciones
vigentes, ver el [estado verificado](docs/ESTADO-VERIFICADO.md).

## Documentación y datos

[Manual de uso en castellano](LEEME.md): trabajo diario, impresión, agenda, asistencia,
copias/restauración y traslado. [Asistencia local](docs/ASISTENCIA.md) y
[exportación portable](docs/INFORMES-EXPORTACION.md) detallan las herramientas opcionales.

[Criterios de aceptación](docs/ACEPTACION.md), [contexto](docs/CONTEXTO-PRODUCTO.md),
[fuentes fiscales](docs/FISCAL-FUENTES-2026-09-23.md).
El acceso autenticado AEAT requiere certificado legítimo y verificación posterior;
no se presenta una simulación como aceptación.

SQLite y recursos se guardan fuera del ejecutable, en una carpeta persistente del usuario.
No incluir bases, certificados, secretos o clientes en Git. private-reference/ contiene
referencias personales de lectura local exclusivamente. Conservar Access y sus originales
durante el desarrollo y validación de la migración.
