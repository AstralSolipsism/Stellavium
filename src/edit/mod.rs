use bevy::prelude::*;
use jackdaw_bsn::{BsnPatch, SceneBsnAst, parse_bsn_text, patch_type_path};
#[cfg(feature = "dev")]
pub use jackdaw_runtime::maybe_windowless;
use stellavium_core::published;

#[cfg(all(test, feature = "jackdaw_runtime"))]
mod tests;

pub fn document(
    text: &str,
    types: &AppTypeRegistry,
    known_model: impl Fn(&str) -> bool,
) -> Result<SceneBsnAst> {
    let ast = parse_bsn_text(text)?;
    let registry = types.read();
    let allowed = published();
    for node in ast.world.iter_entities() {
        let Some(patch) = node.get::<BsnPatch>() else {
            continue;
        };
        match patch {
            BsnPatch::Name(_) | BsnPatch::Children(_) => continue,
            BsnPatch::Base(_) | BsnPatch::Template(..) => {
                return Err(format!("Unsupported BSN {patch:?}").into());
            }
            // Jackdaw uses this id for PIE, never as a runtime entity reference.
            BsnPatch::TupleStruct(data)
                if data.type_path == "jackdaw_scene_types::node_id::SceneNodeId" =>
            {
                continue;
            }
            _ => {}
        }
        let path = patch_type_path(patch).unwrap();
        let ty = registry
            .get_with_type_path(path)
            .filter(|t| allowed.is_allowed_by_id(t.type_id()))
            .ok_or_else(|| format!("Unsupported component {path}"))?;
        if let BsnPatch::Struct(data) = patch {
            let fields = ty.type_info().as_struct()?;
            if ty.type_id() == std::any::TypeId::of::<stellavium_core::Model>() {
                let Some(jackdaw_bsn::BsnValue::String(id)) = data
                    .fields
                    .0
                    .iter()
                    .find(|f| f.name == "id")
                    .map(|f| &f.value)
                else {
                    return Err(format!("{path}: missing id").into());
                };
                if !known_model(id) {
                    return Err(format!("unknown glb id {id}").into());
                }
            }
            for field in &data.fields.0 {
                if fields.field(&field.name).is_none() {
                    return Err(format!("Unknown field {path}.{}", field.name).into());
                }
            }
        }
    }
    Ok(ast)
}

#[cfg(not(feature = "desktop"))]
pub fn import(world: &mut World, ast: SceneBsnAst) -> DynamicWorld {
    let types = world.resource::<AppTypeRegistry>().clone();
    let scene = jackdaw_bsn::load_bsn_document(world, ast);
    DynamicWorldBuilder::from_world(world, &types.read())
        .with_component_filter(published())
        .extract_entities(scene.entities.into_iter())
        .build()
}

#[cfg(feature = "dev")]
pub fn install(app: &mut App, entry: String) {
    use bevy::remote::{RemotePlugin, http::RemoteHttpPlugin};
    use jackdaw_runtime::{JackdawPlugin, JackdawSceneRoot, JackdawSceneSpawnFailed};
    app.add_plugins((
        JackdawPlugin,
        RemotePlugin::default(),
        RemoteHttpPlugin::default(),
    ))
    .add_systems(
        Startup,
        move |mut commands: Commands, assets: Res<AssetServer>| {
            commands.spawn(JackdawSceneRoot(assets.load(entry.clone())));
        },
    )
    .add_systems(PostUpdate, draw_boxes.after(TransformSystems::Propagate))
    .add_observer(
        |failure: On<JackdawSceneSpawnFailed>, mut exit: MessageWriter<AppExit>| {
            error!("{}", failure.error);
            exit.write(AppExit::error());
        },
    );
}

#[cfg(feature = "dev")]
fn draw_boxes(
    mut gizmos: Gizmos,
    attacks: Query<(&stellavium_core::Attack, &GlobalTransform)>,
    targets: Query<(&stellavium_core::HurtBox, &GlobalTransform)>,
) {
    use bevy::color::palettes::css::{AQUA, ORANGE_RED};
    use stellavium_core::bounds;
    for (attack, pose) in &attacks {
        gizmos.aabb_3d(
            bounds(pose, attack.center, attack.half_size),
            Transform::IDENTITY,
            ORANGE_RED,
        );
    }
    for (target, pose) in &targets {
        gizmos.aabb_3d(
            bounds(pose, Vec3::ZERO, target.half_size),
            Transform::IDENTITY,
            AQUA,
        );
    }
}
