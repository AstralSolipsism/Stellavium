use super::*;
use bevy::reflect::TypePath;
use jackdaw_bsn::{BsnValue, emit_scene_checked, set_bsn_field, write_document_text};
use jackdaw_runtime::{JackdawPlugin, JackdawScene, JackdawSceneRoot};

#[test]
fn reload_replaces_previous_instance() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("light.bsn");
    let mut app = App::new();
    app.add_plugins((
        MinimalPlugins,
        TransformPlugin,
        AssetPlugin {
            file_path: dir.path().to_string_lossy().into_owned(),
            ..default()
        },
        bevy::world_serialization::WorldSerializationPlugin,
        JackdawPlugin,
    ));
    let world = app.world_mut();
    let ty = PointLight::type_path();
    let types = world.resource::<AppTypeRegistry>().clone();
    let mut ast = document(&format!("#Key\n{ty}"), &types, |_| false)?;
    let key = ast.roots[0];
    let handle = world
        .resource_mut::<Assets<JackdawScene>>()
        .add(JackdawScene::new(
            emit_scene_checked(&ast)?,
            dir.path().into(),
        ));
    world.spawn(JackdawSceneRoot(handle.clone()));
    app.update();
    for value in [23., 47.] {
        set_bsn_field(
            &mut ast,
            key,
            ty,
            "intensity",
            BsnValue::Float(value),
            &types.read(),
        );
        write_document_text(&path, &emit_scene_checked(&ast)?)?;
        let world = app.world_mut();
        world.resource_mut::<Assets<JackdawScene>>().insert(
            handle.id(),
            JackdawScene::new(std::fs::read_to_string(&path)?, dir.path().into()),
        )?;
        for _ in 0..2 {
            app.world_mut()
                .write_message(AssetEvent::<JackdawScene>::Modified { id: handle.id() });
            app.update();
            let world = app.world_mut();
            let mut light = world.query::<&mut PointLight>().single_mut(world)?;
            assert_eq!(light.intensity, value as f32);
            light.intensity = 99.;
        }
    }
    let world = app.world_mut();
    let scene = jackdaw_bsn::load_bsn_scene(world, &std::fs::read_to_string(path)?)?;
    assert_eq!(
        world
            .get::<PointLight>(scene.entities[0])
            .unwrap()
            .intensity,
        47.
    );
    Ok(())
}
