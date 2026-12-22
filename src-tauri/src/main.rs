#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod diagnostics;
mod updates;

use base64::{engine::general_purpose::STANDARD, Engine};
use serde_json::{json, Value};
use std::{
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex, RwLock, RwLockReadGuard,
    },
    time::Duration,
};
use taller_canamo::{
    backend::Backend,
    desktop_files::{self, PdfAction},
    export::{atomic_download, atomic_export, suggested_name, validate_download, DownloadChunk},
    notifications,
};
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    Emitter, Manager,
};
use tauri_plugin_autostart::ManagerExt;

#[derive(Default)]
struct DesktopState {
    startup: Mutex<()>,
    dirty: AtomicBool,
    closing: AtomicBool,
    stopped: AtomicBool,
    exporting: AtomicBool,
    agenda_notification: Mutex<Option<notifications::ActiveNotification>>,
    test_notification: Mutex<Option<notifications::ActiveNotification>>,
    notification_error: Mutex<Option<String>>,
}

struct ExportGuard<'a>(&'a AtomicBool);
impl Drop for ExportGuard<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::SeqCst);
    }
}

// Every call takes a shared lease. The installer acquires an exclusive lease
// for the final backup, acknowledged shutdown and possible service recovery.
fn active_backend(app: &tauri::AppHandle) -> Result<RwLockReadGuard<'_, Backend>, String> {
    let backend = app
        .try_state::<RwLock<Backend>>()
        .ok_or("El servicio todavía se está iniciando.")?
        .inner()
        .try_read()
        .map_err(|_| "Espera a que termine la actualización.".to_owned())?;
    if app.state::<DesktopState>().closing.load(Ordering::SeqCst) {
        return Err("Espera a que termine el cierre o la actualización.".into());
    }
    Ok(backend)
}

// Cold start runs on a blocking worker, never inside Tauri's window setup.
// Only fixed codes and elapsed times may reach this small local support file.
fn startup_log(data: &std::path::Path, code: &str, began: std::time::Instant) {
    use std::io::Write;
    let path = data.join("inicio.log");
    let reset = path.metadata().is_ok_and(|m| m.len() > 32768);
    let mut options = std::fs::OpenOptions::new();
    if let Ok(mut log) = options
        .create(true)
        .write(true)
        .truncate(reset)
        .append(!reset)
        .open(path)
    {
        let stamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default();
        let _ = writeln!(
            log,
            "{} v{} {} {}ms",
            stamp.as_secs(),
            env!("CARGO_PKG_VERSION"),
            code,
            began.elapsed().as_millis()
        );
    }
}

fn start_backend(app: &tauri::AppHandle) -> Result<(Backend, Value), String> {
    let began = std::time::Instant::now();
    let data = app
        .path()
        .app_local_data_dir()
        .map_err(|_| "No se encuentra la carpeta del usuario de Windows.")?;
    std::fs::create_dir_all(&data).map_err(|_| {
        "No se puede acceder a la carpeta de datos. Comprueba los permisos y el espacio disponible."
    })?;
    startup_log(&data, "inicio", began);
    let backend = Backend::start(&data).map_err(|_| {
        startup_log(&data,"error-proceso",began);
        "No se pudo iniciar el servicio. Comprueba que la instalación está completa y que Windows permite abrirla."
    })?;
    startup_log(&data, "proceso", began);
    let result = backend.call_with_timeout("bootstrap".into(), json!({}), Duration::from_secs(120));
    let reply=result.map_err(|_| {
        if began.elapsed() >= Duration::from_secs(120) {
            startup_log(&data,"tiempo-agotado",began);
            "El inicio ha tardado más de dos minutos. Espera a que termine de cargar Windows y vuelve a intentarlo."
        } else {
            startup_log(&data,"error-servicio",began);
            "El servicio local se ha detenido durante el inicio. Comprueba el espacio disponible y vuelve a intentarlo."
        }
    })?;
    if reply["ok"] != true {
        startup_log(&data, "error-datos", began);
        return Err("No se han podido leer los datos del taller. Conserva la carpeta de datos y pide ayuda antes de restaurar una copia.".into());
    }
    if reply["result"]["version"] != env!("CARGO_PKG_VERSION") {
        startup_log(&data, "version", began);
        return Err("La versión del servicio no coincide con la aplicación. Reinstala el paquete completo sin borrar tus datos.".into());
    }
    startup_log(&data, "listo", began);
    Ok((backend, reply))
}

fn bootstrap(app: &tauri::AppHandle) -> Result<Value, String> {
    let state = app.state::<DesktopState>();
    let _guard = state
        .startup
        .lock()
        .map_err(|_| "No se ha podido completar el inicio.")?;
    if state.closing.load(Ordering::SeqCst) {
        return Err("La aplicación se está cerrando.".into());
    }
    if app.try_state::<RwLock<Backend>>().is_some() {
        return active_backend(app)?.call("bootstrap".into(), json!({}));
    }
    let (backend, reply) = start_backend(app)?;
    if !app.manage(RwLock::new(backend)) {
        return Err("Ya hay un servicio en ejecución.".into());
    }
    start_reminders(app.clone());
    Ok(reply)
}

#[tauri::command]
async fn rpc(
    app: tauri::AppHandle,
    action: String,
    params: Option<Value>,
) -> Result<Value, String> {
    if matches!(action.as_str(), "app.shutdown" | "app.prepare_update") {
        return Err("Usa Salir en el icono de la bandeja para cerrar de forma segura.".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        if action == "bootstrap"
            && params
                .as_ref()
                .is_none_or(|p| p.as_object().is_some_and(|o| o.is_empty()))
        {
            return bootstrap(&app);
        }
        active_backend(&app)?.call(action, params.unwrap_or_else(|| json!({})))
    })
    .await
    .map_err(|_| "Fallo del servicio nativo".to_owned())?
}

#[tauri::command]
fn set_document_dirty(app: tauri::AppHandle, dirty: bool) {
    app.state::<DesktopState>()
        .dirty
        .store(dirty, Ordering::SeqCst);
}

#[tauri::command]
fn startup_status(app: tauri::AppHandle) -> Result<bool, String> {
    app.autolaunch()
        .is_enabled()
        .map_err(|_| "No se puede consultar el inicio de sesión.".to_owned())
}

#[tauri::command]
fn set_startup(app: tauri::AppHandle, enabled: bool) -> Result<bool, String> {
    let result = if enabled {
        app.autolaunch().enable()
    } else {
        app.autolaunch().disable()
    };
    result.map_err(|_| {
        "No se puede cambiar el inicio de sesión. Revisa los permisos de tu usuario.".to_owned()
    })?;
    startup_status(app)
}

#[tauri::command]
async fn test_notification(app: tauri::AppHandle, sound: Option<bool>) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let sound = match sound {
            Some(sound) => sound,
            None => {
                let reply = active_backend(&app)?.call("settings.get".into(), json!({}))?;
                if reply["ok"] != true {
                    return Err("No se ha podido leer la preferencia de sonido.".into());
                }
                reply["result"]["agenda"]["sound"] == true
            }
        };
        present_notification(
            &app,
            "Talleres El Cáñamo",
            "Aviso de prueba. Los recordatorios se conservan también dentro de la aplicación.",
            sound,
            true,
        )
    })
    .await
    .map_err(|_| "No se ha podido solicitar el aviso".to_owned())?
}

#[tauri::command]
fn notification_status(app: tauri::AppHandle) -> Result<Option<String>, String> {
    app.state::<DesktopState>()
        .notification_error
        .lock()
        .map(|error| error.clone())
        .map_err(|_| "No se puede consultar el estado de los avisos.".into())
}

fn present_notification(
    app: &tauri::AppHandle,
    title: &str,
    body: &str,
    sound: bool,
    test: bool,
) -> Result<(), String> {
    let callback_app = app.clone();
    let activate = Arc::new(move || {
        let app = callback_app.clone();
        let _ = callback_app.run_on_main_thread(move || {
            show_window(&app);
            let _ = app.emit("agenda-notification-open", notifications::agenda_target());
        });
    });
    let active = notifications::show(
        &app.config().identifier,
        title,
        body,
        sound,
        if test { "test" } else { "agenda" },
        activate,
    )?;
    let state = app.state::<DesktopState>();
    let retained = if test {
        &state.test_notification
    } else {
        &state.agenda_notification
    };
    *retained
        .lock()
        .map_err(|_| "No se ha podido conservar la apertura del aviso.".to_owned())? = Some(active);
    Ok(())
}

#[tauri::command]
async fn save_export(
    app: tauri::AppHandle,
    name: String,
    content: Option<String>,
    capability: Option<String>,
    bytes: Option<u64>,
    sha256: Option<String>,
) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<DesktopState>();
        if state.exporting.swap(true, Ordering::SeqCst) {
            return Err("Ya hay un guardado en curso. Espera a que termine.".into());
        }
        let _guard = ExportGuard(&state.exporting);
        if state.closing.load(Ordering::SeqCst) {
            return Err("Espera a que termine el cierre o la actualización.".into());
        }
        if let Some(capability) = capability {
            let backend = active_backend(&app)?;
            let result = (|| {
                let bytes = bytes.ok_or_else(|| "Falta el tamaño de la descarga.".to_owned())?;
                let sha256 = sha256.ok_or_else(|| "Falta la huella de la descarga.".to_owned())?;
                validate_download(&capability, bytes, &sha256)?;
                let Some(path) = rfd::FileDialog::new().set_file_name(suggested_name(&name)).save_file() else {
                    return Ok(json!({"saved": false}));
                };
                atomic_download(&path, bytes, &sha256, |offset, length| {
                    let reply = backend.call("backup.download_chunk".into(), json!({"capability": capability, "offset": offset, "length": length}))?;
                    DownloadChunk::from_reply(&reply)
                })?;
                Ok(json!({"saved": true, "bytes": bytes, "sha256": sha256}))
            })();
            // Revoking the handle never removes the durable local backup.
            // This runs after save, cancellation, malformed metadata or failure.
            let _ = backend.call("backup.release_download".into(), json!({"capability": capability}));
            result
        } else {
            let content = content.ok_or_else(|| "Falta el contenido del archivo.".to_owned())?;
            if content.len() > 280_000_000 { return Err("Archivo demasiado grande; usa descarga por fragmentos.".into()); }
            let bytes = STANDARD.decode(content).map_err(|_| "Archivo no válido".to_owned())?;
            match rfd::FileDialog::new().set_file_name(suggested_name(&name)).save_file() {
                Some(path) => {
                    atomic_export(&path, &bytes).map_err(|_| "No se ha podido guardar el archivo. El archivo anterior se conserva; revisa espacio libre y permisos o elige otra carpeta.".to_owned())?;
                    Ok(json!({"saved": true}))
                }
                None => Ok(json!({"saved": false})),
            }
        }
    }).await.map_err(|_| "Fallo al guardar".to_owned())?
}

#[tauri::command]
async fn open_external(url: String) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || desktop_files::open_external(&url))
        .await
        .map_err(|_| "No se ha podido solicitar la apertura del borrador.".to_owned())?
}

#[tauri::command]
async fn handle_pdf(
    app: tauri::AppHandle,
    name: String,
    content: String,
    action: String,
) -> Result<Value, String> {
    let action = PdfAction::parse(&action)?;
    let cache = app
        .path()
        .app_cache_dir()
        .map_err(|_| "No se puede obtener la carpeta temporal del usuario.".to_owned())?;
    tauri::async_runtime::spawn_blocking(move || {
        let pdf = desktop_files::prepare_pdf(&cache, &name, &content)?;
        desktop_files::request_pdf(&pdf, action)?;
        Ok(json!({"requested": true, "pages": pdf.pages, "action": if action == PdfAction::Print { "print" } else { "open" }}))
    }).await.map_err(|_| "No se ha podido preparar el PDF.".to_owned())?
}

fn show_window(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn message(title: &str, text: &str) {
    rfd::MessageDialog::new()
        .set_title(title)
        .set_description(text)
        .set_level(rfd::MessageLevel::Warning)
        .set_buttons(rfd::MessageButtons::Ok)
        .show();
}

fn request_exit(app: &tauri::AppHandle) {
    let state = app.state::<DesktopState>();
    if state.exporting.load(Ordering::SeqCst) {
        show_window(app);
        std::thread::spawn(|| {
            message(
                "Guardado en curso",
                "Espera a que termine el guardado del archivo o cancela el diálogo antes de salir.",
            )
        });
        return;
    }
    if state.dirty.load(Ordering::SeqCst) {
        show_window(app);
        std::thread::spawn(|| {
            message("Cambios pendientes", "Hay cambios sin guardar. Guarda el borrador o descarta los cambios desde la aplicación antes de salir.")
        });
        return;
    }
    if state.closing.swap(true, Ordering::SeqCst) {
        return;
    }
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.set_enabled(false);
    }
    let app = app.clone();
    std::thread::spawn(move || {
        // If Salir races the first launch, wait for that worker off the UI thread.
        let state = app.state::<DesktopState>();
        let result = state
            .startup
            .lock()
            .map_err(|_| "No se puede acceder al servicio.".to_owned())
            .and_then(|_guard| {
                let Some(slot) = app.try_state::<RwLock<Backend>>() else {
                    return Ok(());
                };
                let backend = slot
                    .read()
                    .map_err(|_| "No se puede acceder al servicio.".to_owned())?;
                backend.shutdown()
            });
        match result {
            Ok(()) => {
                app.state::<DesktopState>()
                    .stopped
                    .store(true, Ordering::SeqCst);
                app.exit(0);
            }
            Err(error) => {
                app.state::<DesktopState>()
                    .closing
                    .store(false, Ordering::SeqCst);
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.set_enabled(true);
                }
                show_window(&app);
                message("No se ha completado el cierre", &error);
            }
        }
    });
}

fn start_reminders(app: tauri::AppHandle) {
    std::thread::spawn(move || {
        let mut ledger = notifications::DeliveryLedger::default();
        loop {
            if app.state::<DesktopState>().stopped.load(Ordering::SeqCst) {
                break;
            }
            if app.state::<DesktopState>().closing.load(Ordering::SeqCst) {
                std::thread::sleep(Duration::from_secs(1));
                continue;
            }
            let Ok(backend) = active_backend(&app) else {
                std::thread::sleep(Duration::from_secs(1));
                continue;
            };
            if !backend.is_running() {
                drop(backend);
                // A failed shutdown can return to RUNNING after showing its error.
                // Keep the poller alive across that transition.
                std::thread::sleep(Duration::from_secs(1));
                continue;
            }
            let result = (|| -> Result<(), String> {
                let config = backend.call("settings.get".into(), json!({}))?;
                if config["ok"] != true {
                    return Err("No se ha podido leer la configuración de avisos.".into());
                }
                let agenda = &config["result"]["agenda"];
                if agenda["desktop_notifications"] != true {
                    return Ok(());
                }
                let response = backend.call(
                    "notifications.list".into(),
                    json!({"only_undelivered": true}),
                )?;
                if response["ok"] != true {
                    return Err("No se han podido consultar los avisos pendientes. Abre la agenda para revisarlos.".into());
                }
                let items = response["result"]
                    .as_array()
                    .ok_or("No se han podido leer los avisos pendientes.")?;
                let unseen = ledger.unseen(items)?;
                if items.is_empty() {
                    return Ok(());
                }
                let body = if unseen.len() == 1 {
                    unseen[0]["message"]
                        .as_str()
                        .unwrap_or("Tienes un aviso pendiente en la agenda.")
                        .to_owned()
                } else {
                    format!("Tienes {} avisos pendientes. Abre la aplicación para revisarlos o posponerlos.", unseen.len())
                };
                // OS acceptance does not prove visibility (e.g. Windows focus assist).
                if !unseen.is_empty() {
                    present_notification(
                        &app,
                        "Talleres El Cáñamo · Agenda",
                        &body,
                        agenda["sound"] == true,
                        false,
                    )?;
                    // Remember before ACK: a transport/backend failure must not play
                    // the same accepted reminder again on every twenty-second poll.
                    ledger.remember_accepted(&unseen)?;
                }
                let accepted = ledger.accepted_for(items)?;
                let ids: Vec<&Value> = accepted.iter().map(|item| &item["id"]).collect();
                let expected_due_at: serde_json::Map<String, Value> = accepted
                    .iter()
                    .map(|item| {
                        (
                            item["id"].as_str().unwrap().to_owned(),
                            item["due_at"].clone(),
                        )
                    })
                    .collect();
                let expected_members: serde_json::Map<String, Value> = accepted
                    .iter()
                    .map(|item| {
                        (
                            item["id"].as_str().unwrap().to_owned(),
                            item["delivery_members"].clone(),
                        )
                    })
                    .collect();
                let acknowledged = backend.call(
                "notifications.mark".into(),
                json!({"identifiers": ids, "action": "delivered", "expected_due_at": expected_due_at, "expected_members": expected_members}),
            ).map_err(|_| notifications::DELIVERY_ERROR.to_owned())?;
                notifications::check_acknowledgement(&acknowledged)?;
                Ok(())
            })();
            drop(backend);
            if let Ok(mut error) = app.state::<DesktopState>().notification_error.lock() {
                *error = result.err();
            }
            // Failure retains reminders for the next poll; never log personal data.
            std::thread::sleep(Duration::from_secs(20));
        }
    });
}

fn main() {
    let mut arguments = std::env::args_os().skip(1);
    if arguments.next().as_deref() == Some(std::ffi::OsStr::new("--diagnose-sidecar")) {
        let Some(report) = arguments.next() else {
            std::process::exit(2)
        };
        let result = diagnostics::run(std::path::Path::new(&report));
        std::process::exit(if result.is_ok() { 0 } else { 1 });
    }
    let result = updates::configure(
        tauri::Builder::default()
            .plugin(tauri_plugin_single_instance::init(|app, _, _| {
                show_window(app)
            }))
            .plugin(tauri_plugin_autostart::init(
                tauri_plugin_autostart::MacosLauncher::LaunchAgent,
                Some(vec!["--background"]),
            ))
            .manage(DesktopState::default()),
    )
    .setup(|app| {
        let open = MenuItem::with_id(app, "open", "Abrir Talleres El Cáñamo", true, None::<&str>)?;
        let quit = MenuItem::with_id(app, "quit", "Salir y guardar copia", true, None::<&str>)?;
        let menu = Menu::with_items(app, &[&open, &quit])?;
        TrayIconBuilder::new()
            .icon(
                app.default_window_icon()
                    .ok_or("Falta el icono de la aplicación")?
                    .clone(),
            )
            .tooltip("Talleres El Cáñamo · Los avisos siguen activos")
            .menu(&menu)
            .show_menu_on_left_click(false)
            .on_menu_event(|app, event| match event.id.as_ref() {
                "open" => show_window(app),
                "quit" => request_exit(app),
                _ => {}
            })
            .on_tray_icon_event(|tray, event| {
                if matches!(
                    event,
                    TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    }
                ) {
                    show_window(tray.app_handle());
                }
            })
            .build(app)?;
        if std::env::args().any(|arg| arg == "--background") {
            if let Some(window) = app.get_webview_window("main") {
                window.hide()?;
            }
        }
        Ok(())
    })
    .on_window_event(|window, event| {
        if let tauri::WindowEvent::CloseRequested { api, .. } = event {
            api.prevent_close();
            let _ = window.hide();
        }
    })
    .invoke_handler(tauri::generate_handler![
        rpc,
        save_export,
        handle_pdf,
        open_external,
        test_notification,
        notification_status,
        set_document_dirty,
        startup_status,
        set_startup,
        updates::check_for_update,
        updates::install_update
    ])
    .build(tauri::generate_context!());
    match result {
        Ok(app) => app.run(|app, event| match event {
            tauri::RunEvent::ExitRequested { api, .. } => {
                if !app.state::<DesktopState>().stopped.load(Ordering::SeqCst) {
                    api.prevent_exit();
                    request_exit(app);
                }
            }
            tauri::RunEvent::Exit => {
                if let Some(slot) = app.try_state::<RwLock<Backend>>() {
                    if let Ok(backend) = slot.try_read() { backend.abort(); }
                }
            }
            _ => {}
        }),
        Err(error) => message("No se puede abrir Talleres El Cáñamo", &format!("{error}\n\nTus datos se conservan en la carpeta del usuario. Revisa la instalación completa.")),
    }
}
