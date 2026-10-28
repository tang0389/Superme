//! P8b contract §3/§5: the pure token helpers of `subergar_desktop::backend`, without Tauri or a real backend.
use subergar_desktop::backend::{read_token, with_token};

const TOKEN: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

#[test]
fn with_token_puts_the_token_in_the_hash_fragment() {
    assert_eq!(with_token("http://127.0.0.1:8766", "abc"), "http://127.0.0.1:8766/#token=abc");
}

#[test]
fn read_token_trims_whitespace_and_rejects_a_malformed_or_missing_file() {
    let dir = std::env::temp_dir().join("subergar-p8b-token"); // TMPDIR is set by scripts/desktop.py inside the workspace
    std::fs::create_dir_all(dir.join("config")).unwrap();
    assert!(read_token(&dir.join("missing")).is_err(), "no file yet: the window keeps waiting");
    std::fs::write(dir.join("config/token"), format!("{TOKEN}\n")).unwrap();
    assert_eq!(read_token(&dir), Ok(TOKEN.to_string()));
    std::fs::write(dir.join("config/token"), "abc\n").unwrap();
    assert!(read_token(&dir).is_err(), "not 64 hex: Err, never a navigate with a bad token");
    std::fs::remove_dir_all(&dir).unwrap();
}
