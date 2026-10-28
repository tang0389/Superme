fn main() {
    // Record the repository root and the interpreters at build time: a Finder-launched
    // app has no useful PATH, and the backend is always started through the repo runner.
    let manifest = std::path::PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR"));
    let root = manifest.join("../../..").canonicalize().expect("repository root");
    println!("cargo:rustc-env=SUBERGAR_REPO_ROOT={}", root.display());
    for (key, default) in [("SUBERGAR_DESKTOP_PYTHON3", "/usr/bin/python3"), ("SUBERGAR_DESKTOP_UV", "uv")] {
        println!("cargo:rerun-if-env-changed={key}");
        let value = std::env::var(key).ok().filter(|value| !value.is_empty()).unwrap_or_else(|| default.to_string());
        println!("cargo:rustc-env={key}={value}");
    }
    tauri_build::build()
}
