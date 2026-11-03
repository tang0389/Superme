//! Find, start, probe and stop the local Superme backend. Plain functions, no Tauri types.

use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use serde::Deserialize;

/// Repository root recorded at build time (desktop/macos/src-tauri is three levels down).
pub const REPO_ROOT: &str = env!("SUPERME_REPO_ROOT");
/// Interpreters recorded at build time so a Finder-launched app needs no PATH.
pub const PYTHON3: &str = env!("SUPERME_DESKTOP_PYTHON3");
pub const UV: &str = env!("SUPERME_DESKTOP_UV");
pub const DEFAULT_DATA_DIR: &str = ".local/backend/state/desktop";
pub const LOG_FILE: &str = "logs/desktop-backend.log";
pub const TOKEN_FILE: &str = "config/token";
const PROBE_TIMEOUT: Duration = Duration::from_secs(2);

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct ServerInfo {
    pub url: String,
    pub pid: u32,
    pub instance_id: String,
}

pub fn repo_root() -> PathBuf {
    PathBuf::from(REPO_ROOT)
}

/// SUPERME_DATA_DIR when set (absolute only), else the repository-local desktop state directory.
pub fn data_dir(env_value: Option<&str>, repo_root: &Path) -> Result<PathBuf, String> {
    match env_value.map(str::trim).filter(|value| !value.is_empty()) {
        None => Ok(repo_root.join(DEFAULT_DATA_DIR)),
        Some(value) if Path::new(value).is_absolute() => Ok(PathBuf::from(value)),
        Some(_) => Err("SUPERME_DATA_DIR must be an absolute path".to_string()),
    }
}

pub fn server_file(data_dir: &Path) -> PathBuf {
    data_dir.join("server.json")
}

/// The local access token the backend created: 64 hex characters, surrounding whitespace ignored.
pub fn read_token(data_dir: &Path) -> Result<String, String> {
    let path = data_dir.join(TOKEN_FILE);
    let text = std::fs::read_to_string(&path).map_err(|error| format!("cannot read {}: {error}", path.display()))?;
    let token = text.trim();
    if token.len() == 64 && token.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        Ok(token.to_string())
    } else {
        Err(format!("{} does not contain a valid token", path.display()))
    }
}

/// The page address carrying the token in the fragment; the UI stores it and sends it as a header.
pub fn with_token(url: &str, token: &str) -> String {
    format!("{}/#token={token}", url.trim_end_matches('/'))
}

pub fn parse_server_file(text: &str) -> Option<ServerInfo> {
    let info: ServerInfo = serde_json::from_str(text).ok()?;
    (info.url.starts_with("http://") && !info.instance_id.is_empty()).then_some(info)
}

pub fn read_server_file(data_dir: &Path) -> Option<ServerInfo> {
    std::fs::read_to_string(server_file(data_dir)).ok().and_then(|text| parse_server_file(&text))
}

/// The backend starts through the project runner, which owns the uv environment and its variables.
pub fn launch_command(repo_root: &Path, data_dir: &Path) -> (String, Vec<String>) {
    let mut args = vec![repo_root.join("scripts/backend.py").to_string_lossy().into_owned()];
    args.extend(["--scope", "desktop", "run", UV, "run", "--no-sync", "python", "-m", "superme", "--data-dir"].map(String::from));
    args.push(data_dir.to_string_lossy().into_owned());
    (PYTHON3.to_string(), args)
}

pub fn command_line(repo_root: &Path, data_dir: &Path) -> String {
    let (program, args) = launch_command(repo_root, data_dir);
    std::iter::once(program).chain(args).collect::<Vec<_>>().join(" ")
}

/// Start the backend detached: own process group, no stdin, output appended to the data directory log.
pub fn spawn_backend(repo_root: &Path, data_dir: &Path) -> Result<u32, String> {
    use std::os::unix::fs::DirBuilderExt;
    use std::os::unix::process::CommandExt;
    let log_path = data_dir.join(LOG_FILE);
    let log_dir = log_path.parent().expect("log file has a parent");
    std::fs::DirBuilder::new().recursive(true).mode(0o700).create(log_dir)
        .map_err(|error| format!("cannot create {}: {error}", log_dir.display()))?;
    let log = std::fs::OpenOptions::new().create(true).append(true).open(&log_path)
        .map_err(|error| format!("cannot open {}: {error}", log_path.display()))?;
    let errors = log.try_clone().map_err(|error| error.to_string())?;
    let (program, args) = launch_command(repo_root, data_dir);
    let mut command = Command::new(&program);
    command.args(&args).current_dir(repo_root).stdin(Stdio::null())
        .stdout(Stdio::from(log)).stderr(Stdio::from(errors)).process_group(0)
        // The user's own Superme keeps secrets in the macOS Keychain (user 2026-11-02);
        // tests and development runs keep the runner's null or in-memory backend.
        .env("SUPERME_KEYRING_BACKEND", "keyring.backends.macOS.Keyring");
    for (key, _) in std::env::vars_os() {
        if key.to_string_lossy().ends_with("_API_KEY") {
            command.env_remove(&key);
        }
    }
    let child = command.spawn().map_err(|error| format!("cannot start {program}: {error}"))?;
    Ok(child.id())
}

fn authority(url: &str) -> Option<&str> {
    let rest = url.strip_prefix("http://")?;
    let authority = &rest[..rest.find('/').unwrap_or(rest.len())];
    (!authority.is_empty()).then_some(authority)
}

/// One loopback HTTP/1.1 exchange without a client library: status code and body.
pub fn http_request(method: &str, url: &str, path: &str, timeout: Duration, token: Option<&str>) -> Result<(u16, String), String> {
    let authority = authority(url).ok_or("backend url is not http://host:port")?;
    let address = authority.to_socket_addrs().map_err(|error| error.to_string())?
        .next().ok_or("backend host does not resolve")?;
    let mut stream = TcpStream::connect_timeout(&address, timeout).map_err(|error| error.to_string())?;
    stream.set_read_timeout(Some(timeout)).and_then(|_| stream.set_write_timeout(Some(timeout)))
        .map_err(|error| error.to_string())?;
    let auth = token.map(|value| format!("Authorization: Bearer {value}\r\n")).unwrap_or_default();
    write!(stream, "{method} {path} HTTP/1.1\r\nHost: {authority}\r\nConnection: close\r\nContent-Length: 0\r\n{auth}\r\n")
        .map_err(|error| error.to_string())?;
    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).map_err(|error| error.to_string())?;
    let text = String::from_utf8_lossy(&raw);
    let status = text.split_whitespace().nth(1).and_then(|code| code.parse::<u16>().ok()).ok_or("malformed HTTP response")?;
    let body = text.split_once("\r\n\r\n").map(|(_, body)| body.to_string()).unwrap_or_default();
    Ok((status, body))
}

/// True only when `/health` answers 200 with the expected instance id.
pub fn healthy(url: &str, instance_id: &str) -> bool {
    match http_request("GET", url, "/health", PROBE_TIMEOUT, None) {
        Ok((200, body)) => serde_json::from_str::<serde_json::Value>(&body).ok()
            .and_then(|value| value.get("instance_id")?.as_str().map(|id| id == instance_id))
            .unwrap_or(false),
        _ => false,
    }
}

/// Ask the backend to stop; true when it accepted (202).
pub fn request_shutdown(url: &str, token: &str) -> bool {
    matches!(http_request("POST", url, "/api/v1/shutdown", PROBE_TIMEOUT, Some(token)), Ok((202, _)))
}

/// Poll server.json and /health until the backend is healthy or the deadline passes.
pub fn wait_for_backend(data_dir: &Path, deadline: Instant) -> Result<String, String> {
    loop {
        if let Some(info) = read_server_file(data_dir) {
            if healthy(&info.url, &info.instance_id) {
                return Ok(info.url);
            }
        }
        if Instant::now() >= deadline {
            return Err("the backend did not become healthy before the deadline".to_string());
        }
        std::thread::sleep(Duration::from_millis(250));
    }
}
