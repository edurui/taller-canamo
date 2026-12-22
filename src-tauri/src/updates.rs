//! Native update commands. The webview never supplies endpoints, signatures or executable paths.
use serde_json::Value;

#[cfg(windows)]
fn enabled() -> bool {
    !cfg!(test)
        && std::env::var_os("GITHUB_ACTIONS").is_none()
        && std::env::var_os("CI").is_none()
        && std::env::var_os("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS")
            .is_none_or(|args| !args.to_string_lossy().contains("--remote-debugging-port"))
}

pub fn configure(builder: tauri::Builder<tauri::Wry>) -> tauri::Builder<tauri::Wry> {
    #[cfg(windows)]
    if enabled() {
        return builder
            .plugin(tauri_plugin_updater::Builder::new().build())
            .append_invoke_initialization_script(
                ";Object.defineProperty(window, '__CANAMO_UPDATES__', {value: true});",
            );
    }
    builder
}

#[tauri::command]
pub async fn check_for_update(app: tauri::AppHandle) -> Result<Option<Value>, String> {
    #[cfg(windows)]
    if enabled() {
        return Ok(windows::check(&app)
            .await?
            .map(|update| serde_json::json!({"version":update.version})));
    }
    let _ = app;
    Ok(None)
}

#[tauri::command]
pub async fn install_update(app: tauri::AppHandle, version: String) -> Result<(), String> {
    #[cfg(windows)]
    if enabled() {
        return windows::install(app, version).await;
    }
    let _ = (app, version);
    Err("Las actualizaciones no están disponibles en este entorno.".into())
}

#[cfg(windows)]
mod windows {
    use crate::{start_backend, DesktopState, ExportGuard};
    use reqwest::{redirect::Policy, ClientBuilder, StatusCode};
    use serde_json::json;
    use std::{
        sync::{atomic::Ordering, RwLock},
        time::{Duration, Instant},
    };
    use taller_canamo::backend::Backend;
    use tauri::{AppHandle, Emitter, Manager};
    use tauri_plugin_updater::{Error, Update, UpdaterExt};

    const CHANNEL: &str =
        "https://github.com/edurui/taller-canamo/releases/latest/download/latest.json";
    const CHECK_FAILED: &str = "No se ha podido comprobar si hay una actualización. Revisa la conexión e inténtalo más tarde.";
    const BUSY: &str = "Hay otra operación en curso. Espera a que termine antes de actualizar.";

    fn client(builder: ClientBuilder) -> ClientBuilder {
        builder
            .https_only(true)
            .connect_timeout(Duration::from_secs(10))
            .redirect(Policy::custom(|attempt| {
                let url = attempt.url();
                if attempt.previous().len() < 5
                    && url.scheme() == "https"
                    && url.port().is_none()
                    && url.username().is_empty()
                    && url.password().is_none()
                    && (url
                        .as_str()
                        .starts_with("https://github.com/edurui/taller-canamo/releases/download/")
                        || url.host_str() == Some("release-assets.githubusercontent.com"))
                {
                    attempt.follow()
                } else {
                    attempt.error("Redirección de actualización rechazada")
                }
            }))
    }

    pub(super) async fn check(app: &AppHandle) -> Result<Option<Update>, String> {
        let updater = app
            .updater_builder()
            .timeout(Duration::from_secs(15))
            .configure_client(client)
            // Default Tauri cleanup destroys the tray *before* ShellExecuteW.
            // Keep it alive if Windows refuses to start the signed installer.
            .on_before_exit(|| {})
            .build()
            .map_err(|_| CHECK_FAILED)?;
        let mut update = match updater.check().await {
            Ok(Some(update)) => update,
            Ok(None) => return Ok(None),
            Err(Error::ReleaseNotFound) => {
                // The plugin collapses all HTTP errors into ReleaseNotFound.
                // Only an actual 404 means the first release has not been published.
                let response = client(ClientBuilder::new())
                    .timeout(Duration::from_secs(10))
                    .build()
                    .map_err(|_| CHECK_FAILED)?
                    .head(CHANNEL)
                    .send()
                    .await
                    .map_err(|_| CHECK_FAILED)?;
                if response.status() == StatusCode::NOT_FOUND {
                    return Ok(None);
                }
                return Err(CHECK_FAILED.into());
            }
            Err(_) => return Err(CHECK_FAILED.into()),
        };
        if !taller_canamo::update_policy::valid_release(
            &update.version,
            update.download_url.as_str(),
            &update.signature,
        ) {
            return Err(
                "La actualización publicada no corresponde al instalador oficial del taller."
                    .into(),
            );
        }
        update.timeout = Some(Duration::from_secs(30 * 60));
        Ok(Some(update))
    }

    fn ensure_clean(state: &DesktopState) -> Result<(), String> {
        if state.dirty.load(Ordering::SeqCst) {
            return Err("Guarda o descarta los cambios pendientes antes de actualizar.".into());
        }
        if state.exporting.load(Ordering::SeqCst) || state.stopped.load(Ordering::SeqCst) {
            return Err(BUSY.into());
        }
        Ok(())
    }

    pub(super) async fn install(app: AppHandle, version: String) -> Result<(), String> {
        let state = app.state::<DesktopState>();
        ensure_clean(&state)?;
        if state.closing.swap(true, Ordering::SeqCst) {
            return Err(BUSY.into());
        }
        let _closing = ExportGuard(&state.closing);
        let window = app.get_webview_window("main").ok_or(BUSY)?;
        window.set_enabled(false).map_err(|_| BUSY)?;
        let result = download_and_install(&app, &version).await;
        // On success the updater exits the process. Every failed attempt leaves the UI usable.
        let _ = window.set_enabled(true);
        result
    }

    async fn download_and_install(app: &AppHandle, version: &str) -> Result<(), String> {
        ensure_clean(&app.state::<DesktopState>())?;
        let update = check(app)
            .await?
            .filter(|update| update.version == version)
            .ok_or("La versión disponible ha cambiado. Vuelve a buscar actualizaciones.")?;
        let mut received = 0u64;
        let mut last = Instant::now();
        // download verifies both the executable signature and the signed version
        // before any action touching the local workshop is requested.
        let bytes = update.download(|size, total| {
            received += size as u64;
            if last.elapsed() >= Duration::from_millis(100) || Some(received) == total {
                let _ = app.emit("update-progress", json!({"received": received, "total": total}));
                last = Instant::now();
            }
        }, || {}).await.map_err(|error| match error {
            Error::Network(_) | Error::Reqwest(_) => "Se ha interrumpido la descarga. Comprueba la conexión e inténtalo de nuevo.",
            _ => "No se ha podido verificar la firma y la versión de la actualización. Se mantiene la versión instalada.",
        })?;
        let _ = app.emit(
            "update-progress",
            json!({"received": received, "total": received}),
        );
        let app = app.clone();
        tauri::async_runtime::spawn_blocking(move || {
            let slot = app.try_state::<RwLock<Backend>>().ok_or(BUSY)?;
            let mut backend = slot.try_write().map_err(|_| BUSY)?;
            let state = app.state::<DesktopState>();
            ensure_clean(&state)?;
            let result = (|| {
                backend.prepare_update()?;
                ensure_clean(&state)?;
                backend.shutdown_for_update()?;
                update.install(&bytes).map_err(|_| "Windows no pudo iniciar el instalador. Puedes seguir usando la versión actual.".to_owned())
            })();
            if result.is_err() && !backend.is_running() {
                *backend = start_backend(&app).map(|(service, _)| service).map_err(|_| "No se pudo actualizar ni reabrir el servicio. Cierra y vuelve a abrir la aplicación.")?;
            }
            result
        }).await.map_err(|_| "No se pudo finalizar la instalación. Vuelve a abrir la aplicación.".to_owned())?
    }
}
