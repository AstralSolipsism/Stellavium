#![cfg(not(feature = "desktop"))]
use std::{fs, process::Command};

#[test]
fn rejects_editor_only_input() {
    assert_rejected("editor::PrivateLight", "editor::PrivateLight");
}

#[test]
fn rejects_missing_or_unknown_model_ids() {
    assert_rejected("stellavium_core::Model", "Model: missing id");
    assert_rejected("stellavium_core::Model {}", "Model: missing id");
    assert_rejected(r#"stellavium_core::Model { id: "" }"#, "Model: missing id");
    assert_rejected(
        r#"stellavium_core::Model { id: "Missing" }"#,
        "unknown glb id Missing",
    );
}

#[test]
fn round_trips_visibility_variants() {
    let ty = "bevy_camera::visibility::Visibility";
    for variant in ["Hidden", "Visible", "Inherited"] {
        let scene = export(&format!("{ty}::{variant}")).unwrap();
        assert!(scene.contains(&format!(r#""{ty}": {variant}"#)), "{scene}");
    }
    assert_rejected(&format!("{ty}::Bogus"), "Visibility::Bogus");
}

#[test]
fn rejects_mistyped_fields() {
    assert_rejected("bevy_ecs::hierarchy::ChildOf()", "ChildOf");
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
    let error = export(component).unwrap_err();
    assert!(
        error.contains("scene.bsn") && error.contains(field),
        "{error}"
    );
}

fn export(component: &str) -> Result<String, String> {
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
    if run.status.success() {
        Ok(fs::read_to_string(output).unwrap())
    } else {
        assert!(!output.exists(), "{component}");
        Err(String::from_utf8(run.stderr).unwrap())
    }
}
