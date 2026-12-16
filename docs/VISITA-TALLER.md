# Instalación de consulta y preparación del cambio desde Access

Revisión de 16 de diciembre de 2026 para la versión 0.9.2. El día de la visita, trabajar en el portátil de preparación con el proyecto local y con la copia persistente ya importada. La copia del 27 de octubre pertenece al ensayo. El 4 de noviembre fue la fecha del empaquetado. El histórico no se mantiene sincronizado.

## Entrega segura

Llevar el instalador Windows x64 sin clientes y una memoria cifrada. El EXE privado preparado en noviembre incorpora una copia legible de la base y, en un perfil que ya tenga SQLite, omite la carga. No usarlo para actualizar, ni enviarlo por correo, ni subirlo al repositorio público. [Gmail bloquea los adjuntos EXE](https://support.google.com/mail/answer/6590?hl=es). Los archivos de clientes, cualquier comparativa privada, las contraseñas de las copias y los certificados fiscales se mantienen fuera del proyecto y de Actions.

El EXE independiente se instala con doble clic desde la cuenta de Windows que utilizará el titular. Si falta WebView2, el instalador intenta descargarlo. Para un equipo sin conexión se puede llevar el [instalador independiente Evergreen x64 de Microsoft](https://developer.microsoft.com/es-es/microsoft-edge/webview2/). Esta compilación carece de firma de editor. Ante un bloqueo de Windows, comprobar el origen y la huella y mantener las protecciones del equipo.

## Preparación al recibir el MDB actualizado

1. Cerrar Access, anotar fecha, última serie y número usados y obtener una **copia completa** del archivo que esté en uso. Conservar aparte el original intacto. Usar una ruta local privada fuera del repositorio. Si se emiten más facturas después, habrá que actualizar otra vez antes del cambio.
2. Cerrar la previsualización y cualquier proceso que esté trabajando en esa copia. No mover SQLite manualmente. Seleccionar en el portátil la carpeta con los datos del ensayo y sus originales de importación. Los comandos siguientes se ejecutan en la raíz del proyecto y solo en el equipo de preparación. Sustituir la ruta del MDB por la de la copia.
3. Ejecutar el ensayo completo. Es posible ejecutar únicamente el diagnóstico rápido con `scripts/check_access_update.py` y los mismos argumentos.

```bash
DATOS="${XDG_DATA_HOME:-$HOME/.local/share}/taller-canamo-preview/data"
MDB="/ruta/privada/copia-del-dia.mdb"
.venv/bin/python -B scripts/stage_access_visit.py "$MDB" --data "$DATOS"
```

La herramienta exige una base de previsualización cerrada, solo históricos, modo local de pruebas y sin traslado pendiente. Verifica los originales, el perfil y las versiones de las filas. El lector compara **todo** el archivo, sin deducir altas por fecha ni por el contador interno de Access. La simulación y el ensayo de escritura se hacen en directorios temporales privados. No se abre el programa sobre el origen.

- El código de salida 0 significa ensayo sin avisos. El 1 señala diferencias o casos pendientes de revisión, incluso si el ensayo terminó correctamente. El 2 indica ensayo incompleto. No utilizar una copia que no haya superado todas las comprobaciones.
- `filas_access` cuenta ocurrencias de filas completas. Una edición puede aparecer en ambos sentidos. `claves_access` compara claves estables. `frente_a_importacion` compara con lo ya incorporado, que puede diferir del último MDB completo. El diagnóstico no aprueba altas.
- `ensayo.altas` cuenta únicamente las incorporaciones propuestas. Se reservan los números y las matrículas de la copia anterior, incluidos los pendientes. No se aceptan sustituciones ni vínculos automáticos. Los casos con identidad dudosa, datos ambiguos o información incompleta requieren revisión. Los recuentos se solapan y no se suman.
- `conciliado_solo_incluidos` comprueba lo que se ha incluido. La segunda lectura debe dejar cero altas nuevas. `copia.counts` contiene los recuentos que deben aparecer al comprobar la copia en Windows. El ensayo conserva los originales completos y comprueba la restauración de la base y de sus recursos en un tercer directorio. Por defecto se elimina todo al terminar.

Si el esquema ha cambiado, faltan altas anteriores, hay modificaciones locales o no coincide un recuento, investigar antes de seguir. Las cifras de octubre no son requisitos fijos para el nuevo archivo. Solicitar al titular evidencia de los conflictos, sin enviar NIF ni fotos a canales externos. Comprobar si cada código que cambió de identidad era una corrección o una ficha reutilizada y contrastar factura y titular de la matrícula con documentos originales. Conservar sin atribuir lo desconocido.

### Guardar únicamente la copia de consulta revisada

Una vez revisadas las diferencias, repetir el ensayo con `--save` en la terminal local del portátil. Elegir un nombre nuevo en una carpeta privada ya existente fuera de Git y del origen. Este ejemplo presupone que la carpeta existe. Evitar rutas sincronizadas. La contraseña se solicita dos veces sin pasarla por argumentos ni escribirla en el chat.

```bash
.venv/bin/python -B scripts/stage_access_visit.py "$MDB" --data "$DATOS" \
  --save "/ruta/privada/consulta-del-dia.canamo"
```

Revisar el resumen antes de confirmar `SOLO CONSULTA`. Solo se publica un archivo tras verificar el cifrado, la restauración y la conservación del origen. El destino local debe admitir enlaces físicos. Después copiar el archivo cifrado al USB, comparar las huellas SHA-256 de ambas copias y guardar la clave separada. No seleccionar un archivo anterior si el proceso se interrumpió. Para ensayar solo la copia ya importada sin incorporar ningún MDB nuevo, usar `scripts/rehearse_visit.py --data "$DATOS"`.

## En el ordenador del taller

1. Verificar que la cuenta es la correcta y que no existe trabajo anterior en la aplicación. Si lo hay, cerrar, conservar una copia cifrada y conciliar antes de restaurar. La restauración **sustituye** el conjunto de datos y retira el certificado que pudiera haber configurado. Evitar cargar una demostración en la cuenta de destino.
2. Abrir **Configuración → Copias y traslado**. Escribir la clave en **Contraseña de cifrado**, seleccionar el archivo en **Restaurar una copia o recibir un traslado** y pulsar **Comprobar copia**. Contrastar las cifras con las de ese día. Solo para un destino vacío y verificado, escribir `RESTAURAR` y pulsar **Restaurar datos**.
3. Verificar matrículas, teléfonos, un cliente nuevo, un histórico anterior y las últimas facturas que se aceptaron. Salir desde la bandeja y repetir al abrir. Probar papel A4 y PDF de borrador ficticio en un perfil de ensayo separado. No generar facturas de prueba sobre la copia destinada a conservar el histórico.
4. Mientras el titular siga usando Access, llevar allí el trabajo definitivo. Evitar dos historiales divergentes. El nuevo programa permite consultar y preparar borradores, pero cualquier dato introducido en el ensayo puede perderse al sustituirlo por otra copia.

## Dos condiciones independientes para abandonar Access

- Una copia normal restaurada en otro equipo deja `transfer_required`. Bloquea la numeración de facturas, presupuestos y órdenes. Al acordar el cambio, preparar primero una instancia de origen definitiva con todos los registros conciliados y las decisiones aprobadas. Solo entonces seguir [Copias y traslado](COPIAS-TRASLADO.md). **Preparar traslado** deja inactivo para emisión el origen de la nueva aplicación. No afecta al antiguo Access. No preparar el traslado desde un clon desechable.
- Activar el equipo de destino no activa la facturación real. La versión actual solo ofrece modos de prueba o producción con controles VERI*FACTU. Hay que validar los datos fiscales del autónomo, numeración, productor, certificado, pruebas autenticadas, expediente de versión y equipo real. Ver [liberación fiscal](FISCAL-LIBERACION-2026-09-23.md). No retirar etiquetas, inventar acuses ni reutilizar series de ensayo.

A 16/12/2026, la [AEAT sitúa el plazo general de adaptación de los usuarios antes del 6 de octubre de 2028](https://sede.agenciatributaria.gob.es/Sede/iva/sistemas-informaticos-facturacion-verifactu/nota-informativa-ampliacion-plazo-adaptacion-facturacion.html). La [disposición final primera del RDL 43/2026](https://www.boe.es/buscar/doc.php?id=BOE-A-2026-24701) mantiene un régimen distinto para los productores y comercializadores. La [AEAT distingue sus obligaciones](https://sede.agenciatributaria.gob.es/Sede/iva/sistemas-informaticos-facturacion-verifactu/preguntas-frecuentes/cuestiones-generales-ambitos-aplicacion.html). Consultar el caso de este desarrollo a medida con la asesoría antes de entregarlo para emitir. El plazo del usuario no convierte una prueba en una factura operativa.

## Mantenimiento

A partir de la 0.9.2 el programa comprueba si hay nuevas versiones al abrirse y
cada seis horas. Para verificarlo en el taller, elegir **Configuración → Acerca del
programa → Buscar actualizaciones**. El servicio sigue disponible si no hay conexión
durante la consulta. En el momento de instalar, terminar primero el trabajo,
comprobar la copia externa y confirmar únicamente cuando se pueda dejar que el
asistente termine. El equipo no admite trabajar mientras descarga e instala.

Se comprueban la firma, la versión y la copia local antes de cerrar. Mantener el
mismo usuario de Windows y comprobar los datos al volver a abrir. Una actualización
de software no importa el MDB ni habilita la facturación. En modo de pruebas de la
AEAT, incluso si se muestra el aviso, el servicio impide actualizar. Solo se instala
desde el modo de prueba local sin actividad de producción. Para gestionar las
versiones y recuperar copias, ver [Actualizaciones](ACTUALIZACIONES.md).
