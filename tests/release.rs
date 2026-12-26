#![cfg(not(feature = "desktop"))]
use std::{fs, process::Command};

#[test]
fn rejects_editor_only_input() {
    assert_rejected("editor::PrivateLight", "editor::PrivateLight");
}

#[test]
fn rejects_mistyped_fields() {
    assert_rejected(
        r#"bevy_light::point_light::PointLight { intensity: "bright" }"#,
        "PointLight.intensity",
    );
    assert_rejected(r#"stellavium_core::Attack { stop: "five" }"#, "Attack.stop");
    assert_rejected("stellavium_core::Attack { stop: -1 }", "Attack.stop");
    assert_rejected(
        "stellavium_core::Attack { center: glam::Vec3 { x: false } }",
        "Attack.center.x",
    );
    assert_rejected(
        r#"bevy_light::point_light::PointLight {
            color: bevy_color::color::Color::Srgba(bevy_color::srgba::Srgba { red: "red" })
        }"#,
        "PointLight.color.0.red",
    );
}

fn assert_rejected(component: &str, field: &str) {
    let dir = tempfile::tempdir().unwrap();
    let manifest = dir.path().join("manifest.json");
    let output = dir.path().join("export.scn.ron");
    fs::write(&manifest, r#"{"entry":"scene.bsn","assets":[]}"#).unwrap();
    fs::write(dir.path().join("scene.bsn"), format!("#Test\n{component}")).unwrap();
    let run = Command::new(env!("CARGO_BIN_EXE_stellavium"))
        .arg(manifest)
        .arg(dir.path())
        .arg(&output)
        .output()
        .unwrap();
    assert!(!run.status.success() && !output.exists(), "{component}");
    let error = String::from_utf8_lossy(&run.stderr);
    assert!(
        error.contains("scene.bsn") && error.contains(field),
        "{error}"
    );
}
