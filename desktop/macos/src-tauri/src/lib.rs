//! The Subergar macOS window: a WebView over the local backend. It starts the backend only
//! when none is running, reuses a running one, and leaves it running when the window closes.

pub mod backend;

use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::menu::{MenuBuilder, MenuItemBuilder, SubmenuBuilder};
use tauri::{AppHandle, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

const STARTUP_TIMEOUT: Duration = Duration::from_secs(30);

type SharedUrl = Arc<Mutex<Option<String>>>;

pub fn run() {
    let shared: SharedUrl = Arc::new(Mutex::new(None));
    let menu_url = shared.clone();
    tauri::Builder::default()
        .setup(move |app| {
            let window = WebviewWindowBuilder::new(app.handle(), "main", WebviewUrl::App("index.html".into()))
                .title("Subergar")
                .inner_size(1180.0, 760.0)
                .min_inner_size(900.0, 600.0)
                .build()?;
            install_menu(app.handle())?;
            let worker = shared.clone();
            std::thread::spawn(move || connect(&window, &worker));
            Ok(())
        })
        .on_menu_event(move |app, event| match event.id().0.as_str() {
            "open-browser" => {
                if let Some(url) = current(&menu_url) {
                    let _ = std::process::Command::new("/usr/bin/open").arg(url).spawn();
                }
            }
            "stop-backend" => {
                if let Some(url) = current(&menu_url) {
                    backend::request_shutdown(&url);
                }
                app.exit(0);
            }
            _ => {}
        })
        .run(tauri::generate_context!())
        .expect("Subergar window failed to start");
}

fn install_menu(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItemBuilder::with_id("open-browser", "在浏览器中打开").build(app)?;
    let stop = MenuItemBuilder::with_id("stop-backend", "停止后台服务并退出").build(app)?;
    // macOS: the first submenu is the application menu. Its Quit item closes only the window.
    let application = SubmenuBuilder::new(app, "Subergar")
        .about(None).separator().item(&open).item(&stop).separator().quit().build()?;
    let edit = SubmenuBuilder::new(app, "编辑")
        .undo().redo().separator().cut().copy().paste().select_all().build()?;
    let menu = MenuBuilder::new(app).item(&application).item(&edit).build()?;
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
        show(window, "正在启动 Subergar 后台…");
        let manual = format!("日志：{}\n可手工执行：\n{}", data_dir.join(backend::LOG_FILE).display(),
                             backend::command_line(&root, &data_dir));
        if let Err(message) = backend::spawn_backend(&root, &data_dir) {
            return show(window, &format!("无法启动后台：{message}\n{manual}"));
        }
        match backend::wait_for_backend(&data_dir, Instant::now() + STARTUP_TIMEOUT) {
            Ok(ready) => url = Some(ready),
            Err(_) => return show(window, &format!("后台在 30 秒内没有就绪。\n{manual}")),
        }
    }
    let url = url.expect("resolved above");
    *shared.lock().expect("url lock") = Some(url.clone());
    match url.parse::<Url>() {
        Ok(target) => {
            let _ = window.navigate(target);
        }
        Err(_) => show(window, "server.json 里的后台地址无效。"),
    }
}

fn show(window: &WebviewWindow, message: &str) {
    let text = serde_json::to_string(message).unwrap_or_default();
    let _ = window.eval(format!("window.subergarStatus && window.subergarStatus({text})"));
}

fn current(shared: &SharedUrl) -> Option<String> {
    shared.lock().ok().and_then(|guard| guard.clone())
}
