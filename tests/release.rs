#![cfg(all(feature = "import", not(feature = "desktop")))]
use bevy::prelude::*;
use std::fs;
use stellavium::Project;

#[derive(Component, Reflect, Default)]
#[reflect(Component, Default)]
#[require(Runtime)]
struct SceneNodeId {
    score: u8,
    samples: Vec<u8>,
    offset: (i16, i16),
}

#[derive(Component, Reflect, Default)]
#[reflect(Component, Default)]
struct Runtime;

#[derive(Reflect)]
struct Value;

fn register(app: &mut App) {
    app.register_type::<SceneNodeId>()
        .register_type::<Runtime>()
        .register_type::<Value>();
}

#[test]
fn round_trips_game_component() {
    let (mut original, mut replay, data) = import(
        r#"release::SceneNodeId { score: 73, samples: [1, 2], offset: [-2, 4] }
        jackdaw_scene_types::node_id::SceneNodeId(42)
        bevy_ecs::hierarchy::Children [ #Child ]"#,
    )
    .unwrap();
    assert!(!data.contains("jackdaw_scene_types") && !data.contains("release::Runtime"));
    for app in [&mut original, &mut replay] {
        let world = app.world_mut();
        let (game, children) = world
            .query::<(&SceneNodeId, &Children)>()
            .single(world)
            .unwrap();
        assert_eq!((game.score, game.samples.as_slice()), (73, &[1, 2][..]));
        assert_eq!(game.offset, (-2, 4));
        assert_eq!(world.get::<Name>(children[0]).unwrap().as_str(), "Child");
    }
    assert_rejected(
        r#"release::SceneNodeId { score: "bad" }"#,
        "SceneNodeId.score",
    );
    assert_rejected("release::SceneNodeId { samples: [256] }", "samples[0]");
    assert_rejected("release::SceneNodeId { offset: [] }", "SceneNodeId.offset");
    assert_rejected("release::SceneNodeId { extra: 1 }", "SceneNodeId.extra");
}

#[test]
fn rejects_editor_only_input() {
    assert_rejected("editor::PrivateLight", "editor::PrivateLight");
    assert_rejected("release::Value", "release::Value");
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
        let (_, _, scene) = import(&format!("{ty}::{variant}")).unwrap();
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
    let error = import(component).err().unwrap().to_string();
    assert!(
        error.contains("scene.bsn") && error.contains(field),
        "{error}"
    );
}

fn import(component: &str) -> Result<(App, App, String)> {
    let dir = tempfile::tempdir()?;
    let manifest = dir.path().join("manifest.json");
    fs::write(
        &manifest,
        r#"{"schema":1,"project":"test","entry":"scene.bsn","assets":[]}"#,
    )?;
    fs::write(dir.path().join("scene.bsn"), format!("#Test\n{component}"))?;
    Project::read(&manifest)?.import(register, dir.path())
}

#[test]
fn verifies_unused_cooked_files() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let manifest = dir.path().join("manifest.json");
    fs::write(
        &manifest,
        r#"{"schema":1,"project":"test","entry":"scene.bsn","assets":[
        {"id":"spare","kind":"texture","path":"spare","bytes":3,
         "sha256":"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"}]}"#,
    )?;
    let project = Project::read(&manifest)?;
    let file = dir.path().join("spare");
    assert!(project.verify(dir.path()).is_err());
    fs::write(&file, "abd")?;
    assert!(
        project
            .verify(dir.path())
            .unwrap_err()
            .to_string()
            .contains("spare")
    );
    fs::write(&file, "abc")?;
    project.verify(dir.path())
}
