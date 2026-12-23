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
/// The packaged app's data directory under the user's home folder.
pub const PACKAGED_DATA_DIR: &str = "Library/Application Support/Superme";
pub const MACOS_KEYRING: &str = "keyring.backends.macOS.Keyring";
pub const LOG_FILE: &str = "logs/desktop-backend.log";
/// Opens /api only. Client exports carry tokens of their own, which open /mcp only.
pub const TOKEN_FILE: &str = "config/admin-token";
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
    data_dir_or(env_value, repo_root.join(DEFAULT_DATA_DIR))
}

fn data_dir_or(env_value: Option<&str>, default: PathBuf) -> Result<PathBuf, String> {
    match env_value.map(str::trim).filter(|value| !value.is_empty()) {
        None => Ok(default),
        Some(value) if Path::new(value).is_absolute() => Ok(PathBuf::from(value)),
        Some(_) => Err("SUPERME_DATA_DIR must be an absolute path".to_string()),
    }
}

pub fn server_file(data_dir: &Path) -> PathBuf {
    data_dir.join("server.json")
}

/// The management token the backend created: 64 hex characters, surrounding whitespace ignored.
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
    (is_loopback(&info.url) && !info.instance_id.is_empty()).then_some(info)
}

/// The backend only listens on this Mac; any other address in server.json is refused, since the token would go there.
pub fn is_loopback(url: &str) -> bool {
    let Some((host, port)) = authority(url).and_then(|authority| authority.rsplit_once(':')) else { return false };
    matches!(host, "127.0.0.1" | "localhost" | "[::1]") && port.parse::<u16>().is_ok()
}

pub fn read_server_file(data_dir: &Path) -> Option<ServerInfo> {
    std::fs::read_to_string(server_file(data_dir)).ok().and_then(|text| parse_server_file(&text))
}

/// The backend server.json names, only when it answers as that very instance. Asked before a token is sent.
pub fn find(data_dir: &Path) -> Option<ServerInfo> {
    read_server_file(data_dir).filter(|info| healthy(&info.url, &info.instance_id))
}

/// Where the backend comes from: this checkout (development) or the app bundle itself.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Layout {
    Repo { root: PathBuf },
    /// `resources` is `<app>/Contents/Resources`; `home` stands for the workspace boundary.
    Packaged { resources: PathBuf, home: PathBuf },
}

/// How to start the backend: program, arguments, working directory and the variables to set.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Launch {
    pub program: String,
    pub args: Vec<String>,
    pub cwd: PathBuf,
    pub env: Vec<(String, String)>,
}

impl Layout {
    /// The layout this binary was built for; a packaged app finds its bundle from its own executable.
    pub fn current() -> Result<Layout, String> {
        if env!("SUPERME_PACKAGED") != "1" {
            return Ok(Layout::Repo { root: repo_root() });
        }
        let exe = std::env::current_exe().map_err(|error| format!("cannot locate the app: {error}"))?;
        let contents = exe.parent().and_then(Path::parent).ok_or("cannot locate the app bundle")?;
        let home = std::env::var_os("HOME").filter(|home| Path::new(home).is_absolute()).ok_or("HOME is not set")?;
        Ok(Layout::Packaged { resources: contents.join("Resources"), home: PathBuf::from(home) })
    }

    /// SUPERME_DATA_DIR when set (absolute only), else this layout's default.
    pub fn data_dir(&self, env_value: Option<&str>) -> Result<PathBuf, String> {
        match self {
            Layout::Repo { root } => data_dir(env_value, root),
            Layout::Packaged { home, .. } => data_dir_or(env_value, home.join(PACKAGED_DATA_DIR)),
        }
    }

    /// The packaged backend runs the bundled interpreter isolated (-I) and without writing bytecode (-B),
    /// so nothing is ever written inside the signed app.
    pub fn launch(&self, data_dir: &Path) -> Launch {
        let data = data_dir.to_string_lossy().into_owned();
        match self {
            Layout::Repo { root } => {
                let (program, args) = launch_command(root, data_dir);
                Launch { program, args, cwd: root.clone(), env: vec![("SUPERME_KEYRING_BACKEND".into(), MACOS_KEYRING.into())] }
            }
            Layout::Packaged { resources, home } => Launch {
                program: resources.join("python/bin/python3.12").to_string_lossy().into_owned(),
                args: ["-I", "-B", "-m", "superme", "--data-dir", &data, "--ui-dir", &resources.join("ui").to_string_lossy()]
                    .map(String::from).to_vec(),
                cwd: data_dir.to_path_buf(),
                env: vec![("SUPERME_WORKSPACE_ROOT".into(), home.to_string_lossy().into_owned()),
                          ("PYTHON_KEYRING_BACKEND".into(), MACOS_KEYRING.into())],
            },
        }
    }
}

/// The backend starts through the project runner, which owns the uv environment and its variables.
pub fn launch_command(repo_root: &Path, data_dir: &Path) -> (String, Vec<String>) {
    let mut args = vec![repo_root.join("scripts/backend.py").to_string_lossy().into_owned()];
    args.extend(["--scope", "desktop", "run", UV, "run", "--no-sync", "python", "-m", "superme", "--data-dir"].map(String::from));
    args.push(data_dir.to_string_lossy().into_owned());
    (PYTHON3.to_string(), args)
}

/// The launch as one pasteable shell line: its variables first, words with spaces or quotes quoted.
pub fn command_line(layout: &Layout, data_dir: &Path) -> String {
    let launch = layout.launch(data_dir);
    let quote = |word: &str| if word.bytes().all(|byte| byte.is_ascii_alphanumeric() || b"/._-=:@%+,".contains(&byte)) {
        word.to_string()
    } else {
        format!("'{}'", word.replace('\'', "'\\''"))
    };
    let env = launch.env.iter().map(|(key, value)| format!("{key}={}", quote(value)));
    env.chain(std::iter::once(launch.program).chain(launch.args).map(|word| quote(&word))).collect::<Vec<_>>().join(" ")
}

/// Start the backend detached: own process group, no stdin, output appended to the data directory log.
pub fn spawn_backend(layout: &Layout, data_dir: &Path) -> Result<u32, String> {
    use std::os::unix::fs::DirBuilderExt;
    use std::os::unix::process::CommandExt;
    let log_path = data_dir.join(LOG_FILE);
    let log_dir = log_path.parent().expect("log file has a parent");
    std::fs::DirBuilder::new().recursive(true).mode(0o700).create(log_dir)
        .map_err(|error| format!("cannot create {}: {error}", log_dir.display()))?;
    let log = std::fs::OpenOptions::new().create(true).append(true).open(&log_path)
        .map_err(|error| format!("cannot open {}: {error}", log_path.display()))?;
    let errors = log.try_clone().map_err(|error| error.to_string())?;
    let launch = layout.launch(data_dir);
    let program = launch.program.clone();
    let mut command = Command::new(&launch.program);
    // The user's own Superme keeps secrets in the macOS Keychain;
    // tests and development runs keep the runner's null or in-memory backend.
    command.args(&launch.args).current_dir(&launch.cwd).envs(launch.env).stdin(Stdio::null())
        .stdout(Stdio::from(log)).stderr(Stdio::from(errors)).process_group(0);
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

/// The clients waiting for the user's approval, as (name, first_seen); None when the backend did not answer.
pub fn pending_clients(url: &str, token: &str) -> Option<Vec<(String, String)>> {
    match http_request("GET", url, "/api/v1/clients", PROBE_TIMEOUT, Some(token)) {
        Ok((200, body)) => parse_pending(&body),
        _ => None,
    }
}

pub fn parse_pending(body: &str) -> Option<Vec<(String, String)>> {
    let value: serde_json::Value = serde_json::from_str(body).ok()?;
    let text = |item: &serde_json::Value, key: &str| item.get(key).and_then(|value| value.as_str()).unwrap_or_default().to_string();
    Some(value.get("items")?.as_array()?.iter().filter(|item| item.get("pending") == Some(&serde_json::Value::Bool(true)))
        .map(|item| (text(item, "name"), text(item, "first_seen"))).collect())
}

/// Ask the backend to stop; true when it accepted (202).
pub fn request_shutdown(url: &str, token: &str) -> bool {
    matches!(http_request("POST", url, "/api/v1/shutdown", PROBE_TIMEOUT, Some(token)), Ok((202, _)))
}

/// True while anything accepts connections at the backend's address: a busy backend does, one that has stopped does not.
pub fn listening(url: &str) -> bool {
    let Some(address) = authority(url).and_then(|host| host.to_socket_addrs().ok()).and_then(|mut found| found.next()) else { return false };
    TcpStream::connect_timeout(&address, PROBE_TIMEOUT).is_ok()
}

/// Quit: stop the backend the window was showing; false when it may still be running. The token goes only to the instance
/// server.json names, after it answered as that instance. One that listens there without answering in time is still
/// running; nothing recorded for that address, or nothing listening, means it has stopped.
pub fn stop(data_dir: &Path, url: &str, token: &str) -> bool {
    let Some(info) = read_server_file(data_dir).filter(|info| info.url == url) else { return true };
    if (0..2).any(|_| healthy(&info.url, &info.instance_id)) {
        return request_shutdown(url, token);
    }
    !listening(url)
}

/// Poll server.json and /health until the backend is healthy or the deadline passes.
pub fn wait_for_backend(data_dir: &Path, deadline: Instant) -> Result<String, String> {
    loop {
        if let Some(info) = find(data_dir) {
            return Ok(info.url);
        }
        if Instant::now() >= deadline {
            return Err("the backend did not become healthy before the deadline".to_string());
        }
        std::thread::sleep(Duration::from_millis(250));
    }
}
