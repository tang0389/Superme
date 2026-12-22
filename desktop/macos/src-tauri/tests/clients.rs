//! v0.34.1: which clients of GET /api/v1/clients bring the window to the front.
use superme_desktop::backend::parse_pending;

#[test]
fn only_waiting_clients_are_reported() {
    let body = r#"{"items":[{"name":"Codex","first_seen":"t1","enabled":false,"pending":true},
        {"name":"Off","first_seen":"t2","enabled":false,"pending":false},{"name":"Old","first_seen":"t3","enabled":true}]}"#;
    assert_eq!(parse_pending(body), Some(vec![("Codex".to_string(), "t1".to_string())]));
    assert_eq!(parse_pending("not json"), None);
}
