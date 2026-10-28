//! The Subergar macOS window: a WebView over the local backend. It starts the backend only
//! when none is running, reuses a running one, and leaves it running when the window closes.

pub mod backend;

use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::menu::{MenuBuilder, MenuItemBuilder, SubmenuBuilder};
use tauri::webview::DownloadEvent;
use tauri::{AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};

const STARTUP_TIMEOUT: Duration = Duration::from_secs(30);

/// Backend address and access token once the backend is reachable.
type SharedUrl = Arc<Mutex<Option<(String, String)>>>;

pub fn run() {
    let shared: SharedUrl = Arc::new(Mutex::new(None));
    let menu_url = shared.clone();
    tauri::Builder::default()
        .setup(move |app| {
            // WKWebView cancels downloads unless a handler exists. wry already proposes
            // ~/Downloads/<suggested name> (deduplicated); accept it and reveal the file in Finder (library call).
            let last_download: Arc<Mutex<Option<PathBuf>>> = Arc::new(Mutex::new(None));
            let window = WebviewWindowBuilder::new(app.handle(), "main", WebviewUrl::App("index.html".into()))
                .title("Subergar")
                .inner_size(1180.0, 760.0)
                .min_inner_size(900.0, 600.0)
                .on_download(move |_, event| {
                    match event {
                        DownloadEvent::Requested { destination, .. } => {
                            *last_download.lock().expect("download lock") = Some(destination.clone());
                        }
                        DownloadEvent::Finished { success: true, .. } => {
                            if let Some(path) = last_download.lock().expect("download lock").take() {
                                reveal_in_finder(&path);
                            }
                        }
                        _ => {}
                    }
                    true
                })
                .build()?;
            install_menu(app.handle())?;
            let worker = shared.clone();
            std::thread::spawn(move || connect(&window, &worker));
            Ok(())
        })
        // The close button only hides the window (macOS convention); Quit / Cmd+Q exits the window
        // program; the backend keeps running in every case.
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .on_menu_event(move |app, event| match event.id().0.as_str() {
            "open-browser" => {
                if let Some((url, token)) = current(&menu_url) {
                    open_in_browser(&backend::with_token(&url, &token));
                }
            }
            "stop-backend" => {
                if let Some((url, token)) = current(&menu_url) {
                    backend::request_shutdown(&url, &token);
                }
                app.exit(0);
            }
            _ => {}
        })
        .build(tauri::generate_context!())
        .expect("Subergar window failed to start")
        .run(|app, event| {
            // Dock icon clicked while the window is hidden: bring it back.
            if let RunEvent::Reopen { .. } = event {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.show();
                    let _ = window.set_focus();
                }
            }
        });
}

fn install_menu(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItemBuilder::with_id("open-browser", "Open in Browser").build(app)?;
    let stop = MenuItemBuilder::with_id("stop-backend", "Stop Backend and Quit").build(app)?;
    // macOS: the first submenu is the application menu. Its Quit item closes only the window.
    let application = SubmenuBuilder::new(app, "Subergar")
        .about(None).separator().item(&open).item(&stop).separator().quit().build()?;
    let edit = SubmenuBuilder::new(app, "Edit")
        .undo().redo().separator().cut().copy().paste().select_all().build()?;
    let window_menu = SubmenuBuilder::new(app, "Window").minimize().close_window().build()?;
    let menu = MenuBuilder::new(app).item(&application).item(&edit).item(&window_menu).build()?;
    app.set_menu(menu)?;
    Ok(())
}

/// Reuse a healthy backend, otherwise start one and wait for it, then show it in the window.
fn connect(window: &WebviewWindow, shared: &SharedUrl) {
    let root = backend::repo_root();
    let env_value = std::env::var("SUBERGAR_DATA_DIR").ok();
    let data_dir = match backend::data_dir(env_value.as_deref(), &root) {
        Ok(dir) => dir,
        Err(message) => return show(window, &message),
    };
    let mut url = backend::read_server_file(&data_dir)
        .filter(|info| backend::healthy(&info.url, &info.instance_id))
        .map(|info| info.url);
    if url.is_none() {
        show(window, "Starting the Subergar backend…");
        let manual = format!("Log: {}\nRun manually:\n{}", data_dir.join(backend::LOG_FILE).display(),
                             backend::command_line(&root, &data_dir));
        if let Err(message) = backend::spawn_backend(&root, &data_dir) {
            return show(window, &format!("Could not start the backend: {message}\n{manual}"));
        }
        match backend::wait_for_backend(&data_dir, Instant::now() + STARTUP_TIMEOUT) {
            Ok(ready) => url = Some(ready),
            Err(_) => return show(window, &format!("The backend did not become ready within 30 seconds.\n{manual}")),
        }
    }
    let url = url.expect("resolved above");
    let token = match backend::read_token(&data_dir) {
        Ok(token) => token,
        Err(message) => return show(window, &format!("Could not read the access token.\n{message}")),
    };
    *shared.lock().expect("url lock") = Some((url.clone(), token.clone()));
    match backend::with_token(&url, &token).parse::<Url>() {
        Ok(target) => {
            let _ = window.navigate(target);
        }
        Err(_) => show(window, "The backend address in server.json is invalid."),
    }
}

/// Default browser via NSWorkspace: no subprocess, so the token-bearing URL never appears in argv.
fn open_in_browser(url: &str) {
    use objc2_app_kit::NSWorkspace;
    use objc2_foundation::{NSString, NSURL};
    if let Some(target) = NSURL::URLWithString(&NSString::from_str(url)) {
        NSWorkspace::sharedWorkspace().openURL(&target);
    }
}

/// Finder reveal via NSWorkspace (library call, no subprocess).
fn reveal_in_finder(path: &std::path::Path) {
    use objc2_app_kit::NSWorkspace;
    use objc2_foundation::NSString;
    let full = NSString::from_str(&path.display().to_string());
    NSWorkspace::sharedWorkspace().selectFile_inFileViewerRootedAtPath(Some(&full), &NSString::from_str(""));
}

fn show(window: &WebviewWindow, message: &str) {
    let text = serde_json::to_string(message).unwrap_or_default();
    let _ = window.eval(format!("window.subergarStatus && window.subergarStatus({text})"));
}

fn current(shared: &SharedUrl) -> Option<(String, String)> {
    shared.lock().ok().and_then(|guard| guard.clone())
}
