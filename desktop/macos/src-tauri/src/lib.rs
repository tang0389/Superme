//! The Superme macOS window: a WebView over the local backend. It starts the backend only
//! when none is running, reuses a running one, leaves it running when the window closes and
//! stops it on Quit Superme (Cmd+Q).

pub mod backend;

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::menu::{MenuBuilder, MenuItemBuilder, SubmenuBuilder};
use tauri::webview::{DownloadEvent, PageLoadEvent};
use tauri::{AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};

const STARTUP_TIMEOUT: Duration = Duration::from_secs(30);
const APPROVAL_POLL: Duration = Duration::from_secs(2);
/// A backend that just stopped may be restarting itself (after a restore, for example).
const RESTART_GRACE: Duration = Duration::from_secs(5);

/// Backend address and access token once the backend is reachable.
type SharedUrl = Arc<Mutex<Option<(String, String)>>>;

pub fn run() {
    let shared: SharedUrl = Arc::new(Mutex::new(None));
    let menu_url = shared.clone();
    let exit_url = shared.clone();
    // Set by Reload and by a click on the Dock icon: connect again when the backend is gone.
    let again = Arc::new(AtomicBool::new(false));
    let menu_again = again.clone();
    let reopen_again = again.clone();
    tauri::Builder::default()
        .setup(move |app| {
            // WKWebView cancels downloads unless a handler exists. wry already proposes
            // ~/Downloads/<suggested name> (deduplicated); accept it and reveal the file in Finder (library call).
            let last_download: Arc<Mutex<Option<PathBuf>>> = Arc::new(Mutex::new(None));
            let picker = app.handle().clone();
            let window = WebviewWindowBuilder::new(app.handle(), "main", WebviewUrl::App("index.html".into()))
                .title("Superme")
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
                // Library: the page asks for the folder picker or a Finder reveal by navigating to
                // superme-window://…; the window cancels that navigation and acts itself (no Tauri IPC).
                .on_navigation(move |url| {
                    if url.scheme() != "superme-window" {
                        return true;
                    }
                    let request = url.clone();
                    let handle = picker.clone();
                    let _ = picker.run_on_main_thread(move || window_action(&handle, &request));
                    false
                })
                .on_page_load(|window, payload| {
                    if payload.event() == PageLoadEvent::Finished {
                        let _ = window.eval("window.supermeWindow = true; window.dispatchEvent(new Event('superme-window'))");
                    }
                })
                .build()?;
            install_menu(app.handle())?;
            let worker = shared.clone();
            let again = again.clone();
            std::thread::spawn(move || {
                let mut start = true; // start a backend when none answers: at launch, and whenever the user asks
                loop {
                    if connect(&window, &worker, start) {
                        watch_new_clients(&window, &worker, &again);
                        start = true;
                    } else {
                        std::thread::sleep(APPROVAL_POLL);
                        start = again.swap(false, Ordering::SeqCst);
                    }
                }
            });
            Ok(())
        })
        // The close button only hides the window (macOS convention) and the backend keeps serving Agents;
        // Quit Superme (Cmd+Q) exits the window and stops the backend it shows (one Quit).
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                // A full-screen window has its own Space: hiding the window there leaves that Space empty (a
                // black screen) and hiding the app only switches away from it. Leave full screen first, then
                // hide once the exit animation (about half a second) is over.
                if window.is_fullscreen().unwrap_or(false) {
                    let _ = window.set_fullscreen(false);
                    let window = window.clone();
                    std::thread::spawn(move || {
                        std::thread::sleep(std::time::Duration::from_millis(1000));
                        let _ = window.hide();
                    });
                } else {
                    let _ = window.hide();
                }
            }
        })
        .on_menu_event(move |app, event| match event.id().0.as_str() {
            "open-browser" => {
                if let Some((url, token)) = current(&menu_url) {
                    open_in_browser(&backend::with_token(&url, &token));
                }
            }
            "reload" => {
                menu_again.store(true, Ordering::SeqCst);
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.reload(); // the page keeps its token in localStorage, so a reload stays signed in
                }
            }
            // Back and Forward (Cmd+[ / Cmd+]) reach the menu before the page, so the page hears them as events.
            "back" | "forward" => {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.eval(format!("window.dispatchEvent(new Event('superme-{}'))", event.id().0));
                }
            }
            "quit" => app.exit(0),  // the backend is stopped in RunEvent::Exit below
            _ => {}
        })
        .build(tauri::generate_context!())
        .expect("Superme window failed to start")
        .run(move |app, event| match event {
            // Dock icon clicked while the window is hidden: bring it back.
            RunEvent::Reopen { .. } => {
                reopen_again.store(true, Ordering::SeqCst);
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.show();
                    let _ = window.set_focus();
                }
            }
            // Quitting stops the backend too, so Agents no longer reach Superme until it is opened again.
            RunEvent::Exit => {
                if let Some((url, token)) = current(&exit_url) {
                    let ours = locate().ok().and_then(|(_, data_dir)| backend::find(&data_dir)).is_some_and(|info| info.url == url);
                    if ours && !backend::request_shutdown(&url, &token) {
                        still_running();
                    }
                }
            }
            _ => {}
        });
}

fn install_menu(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItemBuilder::with_id("open-browser", "Open in Browser").build(app)?;
    let quit = MenuItemBuilder::with_id("quit", "Quit Superme").accelerator("CmdOrCtrl+Q").build(app)?;
    // macOS: the first submenu is the application menu. Quit Superme stops the backend as well.
    let application = SubmenuBuilder::new(app, "Superme")
        .about(None).separator().item(&open).separator().item(&quit).build()?;
    let edit = SubmenuBuilder::new(app, "Edit")
        .undo().redo().separator().cut().copy().paste().select_all().build()?;
    let reload = MenuItemBuilder::with_id("reload", "Reload").accelerator("CmdOrCtrl+R").build(app)?;
    let back = MenuItemBuilder::with_id("back", "Back").accelerator("CmdOrCtrl+[").build(app)?;
    let forward = MenuItemBuilder::with_id("forward", "Forward").accelerator("CmdOrCtrl+]").build(app)?;
    let view = SubmenuBuilder::new(app, "View").item(&back).item(&forward).separator().item(&reload).build()?;
    let window_menu = SubmenuBuilder::new(app, "Window").minimize().close_window().build()?;
    let menu = MenuBuilder::new(app).item(&application).item(&edit).item(&view).item(&window_menu).build()?;
    app.set_menu(menu)?;
    Ok(())
}

fn locate() -> Result<(backend::Layout, PathBuf), String> {
    let layout = backend::Layout::current()?;
    let data_dir = layout.data_dir(std::env::var("SUPERME_DATA_DIR").ok().as_deref())?;
    Ok((layout, data_dir))
}

/// Show a healthy backend in the window; when none answers and `start` is set, start one and wait for it. False when there is
/// none yet: the caller tries again, so a backend that comes up late, or is started by hand, is still picked up.
fn connect(window: &WebviewWindow, shared: &SharedUrl, start: bool) -> bool {
    let failed = |message: &str| {
        show(window, message);
        false
    };
    let (layout, data_dir) = match locate() {
        Ok(found) => found,
        Err(message) => return failed(&message),
    };
    let mut url = backend::find(&data_dir).map(|info| info.url);
    if url.is_none() && !start {
        return false;
    }
    if url.is_none() && current(shared).is_some() {
        url = backend::wait_for_backend(&data_dir, Instant::now() + RESTART_GRACE).ok();
    }
    if url.is_none() {
        show(window, "Starting the Superme backend…");
        let manual = format!("Log: {}\nRun manually:\n{}", data_dir.join(backend::LOG_FILE).display(),
                             backend::command_line(&layout, &data_dir));
        if let Err(message) = backend::spawn_backend(&layout, &data_dir) {
            return failed(&format!("Could not start the backend: {message}\n{manual}"));
        }
        match backend::wait_for_backend(&data_dir, Instant::now() + STARTUP_TIMEOUT) {
            Ok(ready) => url = Some(ready),
            Err(_) => return failed(&format!("The backend did not become ready within 30 seconds. Still trying.\n{manual}")),
        }
    }
    let url = url.expect("resolved above");
    let token = match backend::read_token(&data_dir) {
        Ok(token) => token,
        Err(message) => return failed(&format!("Could not read the access token.\n{message}")),
    };
    *shared.lock().expect("url lock") = Some((url.clone(), token.clone()));
    match backend::with_token(&url, &token).parse::<Url>() {
        Ok(target) => {
            let _ = window.navigate(target);
            true
        }
        Err(_) => failed("The backend address in server.json is invalid."),
    }
}

/// A new client waits until the user allows it: bring the window to the front once per waiting client,
/// hidden or not, and tell the page, which asks. The page hears it on every round, so a reload asks again. Returns when the
/// backend moved, or when it is gone and the user asked for it.
fn watch_new_clients(window: &WebviewWindow, shared: &SharedUrl, again: &AtomicBool) {
    use objc2_foundation::{NSActivityOptions, NSProcessInfo, NSString};
    let Some((url, token)) = current(shared) else { return };
    let Ok((_, data_dir)) = locate() else { return };
    // Without this macOS slows the timers of an app whose window is hidden (App Nap); the Mac may still sleep.
    let _awake = NSProcessInfo::processInfo().beginActivityWithOptions_reason(
        NSActivityOptions::UserInitiatedAllowingIdleSystemSleep, &NSString::from_str("Watching for new clients"));
    let mut raised = Vec::new();
    loop {
        // The token goes only to the instance server.json names: another program may have taken the port meanwhile.
        match backend::find(&data_dir) {
            Some(info) if info.url != url => return,
            Some(_) => again.store(false, Ordering::SeqCst),
            None if again.swap(false, Ordering::SeqCst) => return,
            None => {
                std::thread::sleep(APPROVAL_POLL);
                continue;
            }
        }
        if let Some(pending) = backend::pending_clients(&url, &token) {
            if pending.iter().any(|client| !raised.contains(client)) {
                let _ = window.show();
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
            if !pending.is_empty() {
                let _ = window.eval("window.dispatchEvent(new Event('superme-clients'))");
            }
            raised = pending;
        }
        std::thread::sleep(APPROVAL_POLL);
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

/// Quit could not stop the backend: say that Agents can still use it.
fn still_running() {
    use objc2_app_kit::NSAlert;
    use objc2_foundation::{MainThreadMarker, NSString};
    let Some(marker) = MainThreadMarker::new() else { return };
    let alert = NSAlert::new(marker);
    alert.setMessageText(&NSString::from_str("Superme is still running in the background"));
    alert.setInformativeText(&NSString::from_str("It did not answer the request to stop. Open Superme and quit again to stop it."));
    alert.runModal();
}

/// Finder reveal via NSWorkspace (library call, no subprocess).
fn reveal_in_finder(path: &std::path::Path) {
    use objc2_app_kit::NSWorkspace;
    use objc2_foundation::NSString;
    let full = NSString::from_str(&path.display().to_string());
    NSWorkspace::sharedWorkspace().selectFile_inFileViewerRootedAtPath(Some(&full), &NSString::from_str(""));
}

/// superme-window://pick-folder (or pick-file) hands the chosen path to the page; superme-window://reveal?path=… shows a file in Finder.
fn window_action(app: &AppHandle, request: &Url) {
    match request.host_str() {
        Some(kind @ ("pick-folder" | "pick-file")) => {
            let folder = kind == "pick-folder";
            if let (Some(path), Some(window)) = (pick_path(folder), app.get_webview_window("main")) {
                let text = serde_json::to_string(&path).unwrap_or_default();
                let callback = if folder { "supermeFolderPicked" } else { "supermeFilePicked" };
                let _ = window.eval(format!("window.{callback} && window.{callback}({text})"));
            }
        }
        Some("reveal") => {
            let path = request.query_pairs().find(|(key, _)| key == "path").map(|(_, value)| PathBuf::from(value.as_ref()));
            if let Some(path) = path.filter(|path| path.is_absolute() && path.exists()) {
                reveal_in_finder(&path);
            }
        }
        // An OAuth sign-in page opens in the default browser; https only.
        Some("open-url") => {
            let target = request.query_pairs().find(|(key, _)| key == "url").map(|(_, value)| value.into_owned());
            if let Some(target) = target.filter(|url| Url::parse(url).map(|url| url.scheme() == "https").unwrap_or(false)) {
                open_in_browser(&target);
            }
        }
        _ => {}
    }
}

/// The macOS chooser for one folder or one file; runs on the main thread.
fn pick_path(folder: bool) -> Option<String> {
    use objc2_app_kit::{NSModalResponseOK, NSOpenPanel};
    use objc2_foundation::MainThreadMarker;
    let marker = MainThreadMarker::new()?;
    let panel = NSOpenPanel::openPanel(marker);
    panel.setCanChooseDirectories(folder);
    panel.setCanChooseFiles(!folder);
    panel.setAllowsMultipleSelection(false);
    if panel.runModal() != NSModalResponseOK {
        return None;
    }
    let url = panel.URLs().firstObject()?;
    url.path().map(|path| path.to_string())
}

fn show(window: &WebviewWindow, message: &str) {
    let text = serde_json::to_string(message).unwrap_or_default();
    let _ = window.eval(format!("window.supermeStatus && window.supermeStatus({text})"));
}

fn current(shared: &SharedUrl) -> Option<(String, String)> {
    shared.lock().ok().and_then(|guard| guard.clone())
}
