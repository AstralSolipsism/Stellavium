#![cfg(not(feature = "desktop"))]
use std::{fs, process::Command};

#[test]
fn rejects_editor_only_input() {
    let dir = tempfile::tempdir().unwrap();
    let manifest = dir.path().join("manifest.json");
    let output = dir.path().join("export.scn.ron");
    fs::write(&manifest, r#"{"entry":"scene.bsn","assets":[]}"#).unwrap();
    fs::write(dir.path().join("scene.bsn"), "#Light\neditor::PrivateLight").unwrap();
    let run = Command::new(env!("CARGO_BIN_EXE_stellavium"))
        .arg(manifest)
        .arg(dir.path())
        .arg(&output)
        .output()
        .unwrap();
    assert!(!run.status.success() && !output.exists());
    assert!(String::from_utf8_lossy(&run.stderr).contains("editor::PrivateLight"));
}
