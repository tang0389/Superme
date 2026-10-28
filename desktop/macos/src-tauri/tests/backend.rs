//! P8 contract §3/§5: the pure functions of `subergar_desktop::backend`, without Tauri or a real backend.
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use subergar_desktop::backend::{data_dir, healthy, launch_command, parse_server_file, wait_for_backend};

const VALID: &str = r#"{"url":"http://127.0.0.1:8766","pid":4242,"instance_id":"abc-123"}"#;
const REPO: &str = "/repo";

#[test]
fn parse_server_file_reads_url_pid_and_instance_id() {
    let info = parse_server_file(VALID).expect("a complete server.json parses");
    assert_eq!(info.url, "http://127.0.0.1:8766");
    assert_eq!(info.pid, 4242);
    assert_eq!(info.instance_id, "abc-123");
}

#[test]
fn parse_server_file_rejects_missing_field_and_non_json() {
    assert!(parse_server_file(r#"{"url":"http://127.0.0.1:8766","pid":4242}"#).is_none());
    assert!(parse_server_file(r#"{"url":"http://127.0.0.1:8766","instance_id":"abc-123"}"#).is_none());
    assert!(parse_server_file("{not json").is_none());
    assert!(parse_server_file("").is_none());
}

#[test]
fn data_dir_env_wins_when_absolute_else_repo_default() {
    assert_eq!(data_dir(Some("/abs/state"), Path::new(REPO)), Ok(PathBuf::from("/abs/state")));
    assert_eq!(data_dir(None, Path::new(REPO)), Ok(PathBuf::from("/repo/.local/backend/state/desktop")));
}

#[test]
fn data_dir_rejects_relative_env_value() {
    assert!(data_dir(Some("relative/state"), Path::new(REPO)).is_err());
}

#[test]
fn launch_command_targets_repo_runner_and_data_dir() {
    let (program, args) = launch_command(Path::new(REPO), Path::new("/repo/.local/backend/state/desktop"));
    assert!(Path::new(&program).is_absolute() && program.ends_with("python3"), "{program}");
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    assert_eq!(args.len(), 12, "{args:?}");
    assert_eq!(&args[..4], ["/repo/scripts/backend.py", "--scope", "desktop", "run"]);
    assert!(args[4].ends_with("uv"), "{}", args[4]); // build-time uv path, default "uv"
    assert_eq!(&args[5..], ["run", "--no-sync", "python", "-m", "subergar", "--data-dir", "/repo/.local/backend/state/desktop"]);
}

#[test]
fn wait_for_backend_times_out_without_server_file() {
    let dir = std::env::temp_dir().join("subergar-p8-wait"); // TMPDIR is set by scripts/desktop.py inside the workspace
    std::fs::create_dir_all(&dir).unwrap();
    let started = Instant::now();
    assert!(wait_for_backend(&dir, started + Duration::from_millis(300)).is_err());
    assert!(started.elapsed() < Duration::from_secs(5), "must give up at the deadline");
}

/// One canned backend: answers the first connection with `{"status":"ok","instance_id":...}` and closes.
fn canned_backend(instance_id: &str) -> String {
    let listener = TcpListener::bind("127.0.0.1:0").expect("loopback bind (run outside the sandbox)");
    let url = format!("http://{}", listener.local_addr().unwrap());
    let body = format!(r#"{{"status":"ok","instance_id":"{instance_id}"}}"#);
    std::thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut request = [0u8; 2048];
        let _ = stream.read(&mut request);
        let _ = write!(stream, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len());
        let _ = stream.flush();
    });
    url
}

#[test]
#[ignore = "loopback: binds 127.0.0.1; run `python3 scripts/desktop.py test -- --ignored` in the user's terminal"]
fn healthy_is_true_when_instance_id_matches() {
    assert!(healthy(&canned_backend("abc-123"), "abc-123"));
}

#[test]
#[ignore = "loopback: binds 127.0.0.1; run `python3 scripts/desktop.py test -- --ignored` in the user's terminal"]
fn healthy_is_false_when_instance_id_differs() {
    assert!(!healthy(&canned_backend("abc-123"), "someone-else"));
}
