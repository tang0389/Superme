//! The pure functions of `superme_desktop::backend`, without Tauri or a real backend.
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use superme_desktop::backend::{data_dir, find, healthy, is_loopback, launch_command, parse_server_file, stop, wait_for_backend};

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
    assert!(parse_server_file(&VALID.replace("127.0.0.1", "example.com")).is_none(), "the token never leaves this Mac");
}

#[test]
fn only_a_loopback_address_with_a_port_is_accepted() {
    for url in ["http://127.0.0.1:8766", "http://localhost:1", "http://[::1]:8766/"] {
        assert!(is_loopback(url), "{url}");
    }
    for url in ["https://127.0.0.1:8766", "http://127.0.0.1", "http://127.0.0.1:x", "http://127.0.0.1.example.com:80",
                "http://127.0.0.1:8766@example.com:80", "http://user@127.0.0.1:80", "http://10.0.0.2:8766", ""] {
        assert!(!is_loopback(url), "{url}");
    }
}

#[test]
#[ignore = "loopback: binds 127.0.0.1; run `python3 scripts/desktop.py test -- --ignored` in the user's terminal"]
fn find_needs_the_instance_that_server_json_names() {
    let dir = std::env::temp_dir().join("superme-find");
    std::fs::create_dir_all(&dir).unwrap();
    assert!(find(&dir).is_none(), "no server.json");
    for (answers, found) in [("abc-123", true), ("another", false)] {
        let url = canned_backend(answers);
        std::fs::write(dir.join("server.json"), format!(r#"{{"url":"{url}","pid":1,"instance_id":"abc-123"}}"#)).unwrap();
        assert_eq!(find(&dir).map(|info| info.url), found.then_some(url));
    }
    std::fs::remove_dir_all(&dir).unwrap();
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
    assert_eq!(&args[5..], ["run", "--no-sync", "python", "-m", "superme", "--data-dir", "/repo/.local/backend/state/desktop"]);
}

#[test]
fn wait_for_backend_times_out_without_server_file() {
    let dir = std::env::temp_dir().join("superme-p8-wait"); // TMPDIR is set by scripts/desktop.py inside the workspace
    std::fs::create_dir_all(&dir).unwrap();
    let started = Instant::now();
    assert!(wait_for_backend(&dir, started + Duration::from_millis(300)).is_err());
    assert!(started.elapsed() < Duration::from_secs(5), "must give up at the deadline");
}

#[test]
fn stop_takes_a_backend_that_server_json_does_not_name_as_stopped() {
    let dir = std::env::temp_dir().join("superme-stop");
    std::fs::create_dir_all(&dir).unwrap();
    assert!(stop(&dir, "http://127.0.0.1:8766", "token"), "no server.json");
    std::fs::write(dir.join("server.json"), VALID).unwrap();
    assert!(stop(&dir, "http://127.0.0.1:9", "token"), "server.json names another address");
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
#[ignore = "loopback: binds 127.0.0.1; run `python3 scripts/desktop.py test -- --ignored` in the user's terminal"]
fn stop_reports_a_backend_that_listens_without_answering() {
    let dir = std::env::temp_dir().join("superme-stop-silent");
    std::fs::create_dir_all(&dir).unwrap();
    let listener = TcpListener::bind("127.0.0.1:0").expect("loopback bind (run outside the sandbox)");
    let url = format!("http://{}", listener.local_addr().unwrap());
    std::fs::write(dir.join("server.json"), format!(r#"{{"url":"{url}","pid":1,"instance_id":"abc-123"}}"#)).unwrap();
    assert!(!stop(&dir, &url, "token"), "it listens and does not answer: still running");
    drop(listener);
    assert!(stop(&dir, &url, "token"), "nothing listens any more: stopped");
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
#[ignore = "loopback: binds 127.0.0.1; run `python3 scripts/desktop.py test -- --ignored` in the user's terminal"]
fn stop_sends_the_token_only_after_the_instance_answered() {
    let dir = std::env::temp_dir().join("superme-stop-ours");
    std::fs::create_dir_all(&dir).unwrap();
    let listener = TcpListener::bind("127.0.0.1:0").expect("loopback bind (run outside the sandbox)");
    let url = format!("http://{}", listener.local_addr().unwrap());
    std::fs::write(dir.join("server.json"), format!(r#"{{"url":"{url}","pid":1,"instance_id":"abc-123"}}"#)).unwrap();
    let body = r#"{"status":"ok","instance_id":"abc-123"}"#;
    let answers = [format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len()),
                   "HTTP/1.1 202 Accepted\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".to_string()];
    let served = std::thread::spawn(move || answers.map(|answer| {
        let (mut stream, _) = listener.accept().unwrap();
        let (mut request, mut chunk) = (Vec::new(), [0u8; 2048]);
        while !request.windows(4).any(|window| window == b"\r\n\r\n") {
            match stream.read(&mut chunk) {
                Ok(0) | Err(_) => break,
                Ok(read) => request.extend_from_slice(&chunk[..read]),
            }
        }
        let _ = stream.write_all(answer.as_bytes());
        String::from_utf8_lossy(&request).to_string()
    }));
    assert!(stop(&dir, &url, "secret"), "it answered as the instance and accepted the request");
    let [health, shutdown] = served.join().unwrap();
    assert!(health.starts_with("GET /health ") && !health.contains("secret"), "{health}");
    assert!(shutdown.starts_with("POST /api/v1/shutdown ") && shutdown.contains("Authorization: Bearer secret"), "{shutdown}");
    std::fs::remove_dir_all(&dir).unwrap();
}

/// One canned backend: answers the first connection with `{"status":"ok","instance_id":...}` and closes.
fn canned_backend(instance_id: &str) -> String {
    let listener = TcpListener::bind("127.0.0.1:0").expect("loopback bind (run outside the sandbox)");
    let url = format!("http://{}", listener.local_addr().unwrap());
    let body = format!(r#"{{"status":"ok","instance_id":"{instance_id}"}}"#);
    std::thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let (mut request, mut chunk) = (Vec::new(), [0u8; 2048]);
        while !request.windows(4).any(|window| window == b"\r\n\r\n") {  // the whole request: closing on unread bytes resets the answer
            match stream.read(&mut chunk) {
                Ok(0) | Err(_) => break,
                Ok(read) => request.extend_from_slice(&chunk[..read]),
            }
        }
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
