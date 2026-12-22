# Publicar una actualización de Windows

La versión 0.9.2 incorpora el actualizador para Windows x64 de ensayo.
El equipo que aún tenga la 0.9.1 necesita una última instalación manual.
Mantener la cuenta, el identificador de Tauri y la ruta de instalación. Conservar
una copia externa cifrada y comprobada. Cerrar el programa desde la bandeja.
El instalador independiente solo contiene la aplicación. Nunca cargar la base de
datos en el repositorio ni publicarla en una release.

## Si el PC tarda en abrir

Desde la versión 0.9.3 se muestra el progreso del inicio. Si la versión 0.9.2 no
llega a abrir, utilizar el nuevo instalador oficial con el mismo usuario de Windows
y en la misma ubicación. Antes de actualizar, conservar una copia externa verificada
y cerrar el programa desde la bandeja. Si el programa no abre y hay trabajo nuevo,
preservar también su carpeta local con la aplicación completamente cerrada.
No desinstalar, borrar la carpeta de datos ni restaurar una copia antigua encima
de información más reciente. Al terminar, abrir la aplicación, comprobar la versión
y buscar los últimos documentos. Una reinstalación del programa no importa Access.

## Para el taller

Al abrir el programa y cada seis horas se busca la última versión por HTTPS.
La consulta puede fallar sin impedir el trabajo local. En Configuración, dentro de
Acerca del programa, se puede comprobar la versión a mano. Si llega una nueva
versión, guardar los cambios y elegir Actualizar ahora o Más tarde. Al confirmar,
el programa descarga el instalador, comprueba su firma y versión, prepara una
copia cifrada local, comprueba su restauración y cierra antes de instalar.
Dejar terminar el asistente y comprobar la versión y los datos al volver a abrir.

La firma del actualizador es independiente de la firma de editor de Windows.
Las instalaciones con actividad fiscal de producción o con operaciones que no
se pueden interrumpir deben revisarse por separado. Esta edición continúa siendo
de pruebas. Las actualizaciones del programa no sincronizan una base de Access.

## Para preparar la próxima versión

Desde el portátil de desarrollo, una vez guardados y confirmados en Git los
cambios revisados en `pre`, ejecutar en la raíz del proyecto

```bash
python3 scripts/publicar.py --publicar
```

Sin `--publicar` solo se diagnostica. El comando necesita Git por SSH, Python 3.11
o posterior y Node 22.22.2. Comprueba las ramas, la última publicación y las pruebas,
prepara el siguiente número si hace falta, confirma solamente los ocho archivos
de versión, sube `pre` y espera su comprobación corta. Si pasa, promociona el mismo
commit a `main` y muestra dónde seguir la compilación. Si se interrumpe, repetir
el comando. Si ya está en `main` no creará otra versión.

### Procedimiento manual equivalente

1. Trabajar en `pre` y subir los cambios revisados. Una subida a `pre` comprueba
   tipos, compilación web, formato, lint y pruebas del publicador sin distribuir un EXE.
2. Cuando se vaya a publicar, ejecutar una vez `npm run version:patch` en la raíz.
   Revisar y confirmar los cambios de versión de Node, Rust, Tauri y Python. Subir
   `pre` y esperar su comprobación. No incluir materiales locales de la visita.
3. Integrar en `main` mediante el procedimiento habitual. Con ramas alineadas
   se puede usar `git switch main`, `git merge --ff-only pre` y `git push origin main`.
   Cada versión mayor que las etiquetas publicadas pasa por Windows. Una versión
   repetida solo ejecuta las comprobaciones rápidas. No reutilizar un número para
   distribuir un cambio. Un lanzamiento manual de Actions no publica.
4. Revisar los trabajos de compilación y publicación. El entorno `windows-releases`
   restringido a la rama `main` proporciona los secretos de firma solo al firmar.
   El trabajo verifica el EXE probado, la firma y la versión. Solo publica el EXE,
   su firma, la suma SHA-256 y el manifiesto tras contrastar sus huellas en el
   borrador. Las etiquetas siguen el formato `vX.Y.Z`.
5. Si solo falla la publicación, reintentar los trabajos fallidos de la misma
   ejecución. Un borrador del mismo commit permite continuar con el EXE ya probado.
   Si el código de `main` ha avanzado, revisar el cambio antes de continuar.
   Para comprobar solo instalación y ventana o carga con datos ficticios, consultar
   `python scripts/recheck_windows.py --help`. La prueba manual nunca publica.

Para comprobar el cambio de versión ya publicado, lanzar **Windows · comprobar
actualización publicada** en Actions sobre `main`. El trabajo valida las firmas
del canal, instala la versión previa en un usuario temporal y aplica el nuevo
EXE con las opciones de actualización de NSIS. Comprueba un cliente y borrador
ficticios, la copia y la reapertura del servicio. No recompila ni publica. La
primera comparación con 0.9.1 depende de que su artefacto siga disponible en
Actions. Las siguientes comparaciones usan las versiones firmadas de Releases.

## Recuperación y límites

Las copias `backups/pre-update-*.canamo` usan la contraseña de las copias automáticas
si existe. En otro caso usan una clave protegida por Windows para el mismo usuario
y equipo. Para recuperarlas en ese perfil se puede dejar la contraseña vacía.
Conservar también una copia externa con contraseña propia, guardada aparte. Evitar
restaurar sobre trabajo posterior. Ante un problema, cerrar, conservar el estado
del equipo, revisar versión y esquema y ensayar la recuperación en un entorno
aparte. Una corrección publicada debe tener un número superior.

Guardar una copia segura e independiente de la clave de firma y de su contraseña.
La clave de actualización es distinta del certificado fiscal. Si se pierde sin
posibilidad de firmar con la clave previa, la sustitución exigirá distribución
manual por un canal de confianza. Mantener el acceso a `main` y al entorno de
publicación limitado a responsables del proyecto.
