use bevy::prelude::*;
use bevy::reflect::{TypeInfo, TypeRegistry};
use jackdaw_bsn::{
    BsnPatch, BsnStructData, BsnTupleStructData, BsnValue, SceneBsnAst, bsn_value_to_reflect,
    parse_bsn_text, patch_type_path,
};
#[cfg(feature = "dev")]
pub use jackdaw_runtime::maybe_windowless;
use stellavium_core::published;

#[cfg(all(test, feature = "jackdaw_runtime"))]
mod tests;

// Jackdaw merges struct patches, leaving defaults in place for invalid fields.
// Check only the fields the document actually supplies, before that merge.
fn check_fields(
    data: &BsnStructData,
    ty: &TypeInfo,
    path: &str,
    registry: &TypeRegistry,
) -> Result<()> {
    let fields = ty
        .as_struct()
        .ok()
        .filter(|s| s.type_path() == data.type_path)
        .ok_or_else(|| format!("{path}: expected {}", ty.type_path()))?;
    for field in &data.fields.0 {
        let path = format!("{path}.{}", field.name);
        let ty = fields
            .field(&field.name)
            .and_then(|f| f.type_info())
            .ok_or_else(|| format!("Unknown field {path}"))?;
        check_value(&field.value, ty, &path, registry)?;
    }
    Ok(())
}

fn check_tuple(
    data: &BsnTupleStructData,
    ty: &TypeInfo,
    path: &str,
    registry: &TypeRegistry,
) -> Result<()> {
    let mismatch = || format!("{path}: expected {}", ty.type_path());
    let fields = match ty {
        TypeInfo::TupleStruct(info) if data.type_path == ty.type_path() => info.iter(),
        TypeInfo::Enum(info) => info
            .iter()
            .find(|v| v.name() == data.type_path || info.variant_path(v.name()) == data.type_path)
            .and_then(|v| v.as_tuple_variant().ok())
            .ok_or_else(mismatch)?
            .iter(),
        _ => return Err(mismatch().into()),
    };
    if fields.len() != data.values.len() {
        return Err(format!(
            "{path}: expected {} fields, got {}",
            fields.len(),
            data.values.len()
        )
        .into());
    }
    for (field, item) in fields.zip(&data.values) {
        let ty = field.type_info().ok_or_else(mismatch)?;
        check_value(item, ty, &format!("{path}.{}", field.index()), registry)?;
    }
    Ok(())
}

fn check_value(value: &BsnValue, ty: &TypeInfo, path: &str, registry: &TypeRegistry) -> Result<()> {
    let mismatch = || format!("{path}: expected {}", ty.type_path());
    match value {
        BsnValue::Struct(data) => return check_fields(data, ty, path, registry),
        BsnValue::TupleStruct(data) => return check_tuple(data, ty, path, registry),
        BsnValue::Type(name) if name != ty.type_path() && !matches!(ty, TypeInfo::Enum(_)) => {
            return Err(mismatch().into());
        }
        _ => {}
    }
    let reflected =
        bsn_value_to_reflect(value, ty.type_id(), registry, None).ok_or_else(mismatch)?;
    if reflected.get_represented_type_info().map(TypeInfo::ty) != Some(ty.ty()) {
        return Err(mismatch().into());
    }
    // Jackdaw casts integers to the target width, which can wrap.
    if let BsnValue::Int(input) = value
        && let BsnValue::Int(actual) = BsnValue::from_reflect(&*reflected, registry)
        && actual != *input
    {
        return Err(mismatch().into());
    }
    Ok(())
}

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
            .or_else(|| {
                let BsnPatch::Type(path) = patch else {
                    return None;
                };
                let (parent, name) = path.rsplit_once("::")?;
                let ty = registry.get_with_type_path(parent)?;
                let variant = ty.type_info().as_enum().ok()?.variant(name)?;
                variant.as_unit_variant().ok()?;
                Some(ty)
            })
            .filter(|t| allowed.is_allowed_by_id(t.type_id()))
            .ok_or_else(|| format!("Unsupported component {path}"))?;
        let fields = match patch {
            BsnPatch::Struct(data) => {
                check_fields(data, ty.type_info(), path, &registry)?;
                data.fields.0.as_slice()
            }
            BsnPatch::TupleStruct(data) => {
                check_tuple(data, ty.type_info(), path, &registry)?;
                continue;
            }
            _ => &[], // Jackdaw omits braces when all fields have their default values.
        };
        if ty.type_info().is::<stellavium_core::Model>() {
            let id = fields
                .iter()
                .find_map(|f| match &f.value {
                    BsnValue::String(id) if f.name == "id" && !id.is_empty() => Some(id),
                    _ => None,
                })
                .ok_or_else(|| format!("{path}: missing id"))?;
            if !known_model(id) {
                return Err(format!("{path}: unknown glb id {id}").into());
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
