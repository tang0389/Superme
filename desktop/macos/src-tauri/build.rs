fn main() {
    // Development builds record the repository root and the interpreters: a Finder-launched app has no
    // useful PATH, and the backend is started through the repo runner. A packaged build (P23,
    // SUPERME_PACKAGED=1) records none of them: it finds its Python and UI inside its own bundle.
    println!("cargo:rerun-if-env-changed=SUPERME_PACKAGED");
    let packaged = std::env::var("SUPERME_PACKAGED").is_ok_and(|value| value == "1");
    println!("cargo:rustc-env=SUPERME_PACKAGED={}", if packaged { "1" } else { "0" });
    let root = if packaged {
        String::new()
    } else {
        let manifest = std::path::PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR"));
        manifest.join("../../..").canonicalize().expect("repository root").display().to_string()
    };
    println!("cargo:rustc-env=SUPERME_REPO_ROOT={root}");
    for (key, default) in [("SUPERME_DESKTOP_PYTHON3", "/usr/bin/python3"), ("SUPERME_DESKTOP_UV", "uv")] {
        println!("cargo:rerun-if-env-changed={key}");
        let value = std::env::var(key).ok().filter(|value| !value.is_empty()).unwrap_or_else(|| default.to_string());
        println!("cargo:rustc-env={key}={}", if packaged { "" } else { value.as_str() });
    }
    tauri_build::build()
}
