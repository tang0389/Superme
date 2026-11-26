//! P23 contract §4: the pure `superme_desktop::backend::Layout` (packaged data directory and backend Launch; Repo keeps today's command),
//! without Tauri, a bundle or a backend. Paths are literals: nothing is created or started.
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use superme_desktop::backend::{launch_command, Launch, Layout};

const RESOURCES: &str = "/Applications/Superme.app/Contents/Resources";
const HOME: &str = "/Users/p23-someone";
const SUPPORT: &str = "/Users/p23-someone/Library/Application Support/Superme";
const REPO: &str = "/repo";
const REPO_DATA: &str = "/repo/.local/backend/state/desktop";

fn packaged() -> Layout {
    Layout::Packaged { resources: PathBuf::from(RESOURCES), home: PathBuf::from(HOME) }
}

fn repo() -> Layout {
    Layout::Repo { root: PathBuf::from(REPO) }
}

fn env(launch: &Launch) -> BTreeMap<&str, &str> {
    launch.env.iter().map(|(key, value)| (key.as_str(), value.as_str())).collect()
}

#[test]
fn data_dir_is_application_support_unless_an_absolute_superme_data_dir_is_given() {
    assert_eq!(packaged().data_dir(None), Ok(PathBuf::from(SUPPORT)));
    assert_eq!(packaged().data_dir(Some("/abs/p23-state")), Ok(PathBuf::from("/abs/p23-state")));
    assert!(packaged().data_dir(Some("relative/p23-state")).is_err(), "SUPERME_DATA_DIR must be absolute");
    assert_eq!(repo().data_dir(None), Ok(PathBuf::from(REPO_DATA))); // development default unchanged
    assert_eq!(repo().data_dir(Some("/abs/p23-state")), Ok(PathBuf::from("/abs/p23-state")));
}

#[test]
fn packaged_launch_runs_the_bundled_python_in_the_data_dir_with_home_and_keychain() {
    let launch = packaged().launch(Path::new(SUPPORT));
    assert_eq!(launch.program, format!("{RESOURCES}/python/bin/python3.12"));
    let ui = format!("{RESOURCES}/ui");
    assert_eq!(launch.args, ["-I", "-B", "-m", "superme", "--data-dir", SUPPORT, "--ui-dir", ui.as_str()]);
    assert_eq!(launch.cwd, PathBuf::from(SUPPORT));
    // Exactly these two: no runner, uv, PYTHONPATH or repository path.
    let expected = BTreeMap::from([("PYTHON_KEYRING_BACKEND", "keyring.backends.macOS.Keyring"), ("SUPERME_WORKSPACE_ROOT", HOME)]);
    assert_eq!(env(&launch), expected);
}

#[test]
fn repo_launch_is_todays_runner_command_from_the_repository() {
    let launch = repo().launch(Path::new(REPO_DATA));
    assert_eq!((launch.program.clone(), launch.args.clone()), launch_command(Path::new(REPO), Path::new(REPO_DATA)));
    assert_eq!(launch.cwd, PathBuf::from(REPO));
    // Today's window sets only this; the runner maps it to PYTHON_KEYRING_BACKEND and keeps the repository as the workspace root.
    assert_eq!(env(&launch), BTreeMap::from([("SUPERME_KEYRING_BACKEND", "keyring.backends.macOS.Keyring")]));
}
