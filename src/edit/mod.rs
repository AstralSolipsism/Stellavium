use bevy::prelude::*;
use bevy::reflect::{
    TypeInfo, TypeRegistry,
    enums::{EnumInfo, VariantInfo},
};
use jackdaw_bsn::{
    BsnPatch, BsnStructData, BsnTupleStructData, BsnValue, SceneBsnAst, bsn_value_to_reflect,
    parse_bsn_text, patch_type_path,
};
#[cfg(feature = "dev")]
pub use jackdaw_runtime::maybe_windowless;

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
    let mismatch = || format!("{path}: expected {}", ty.type_path());
    let fields = match ty {
        TypeInfo::Struct(info) if data.type_path == ty.type_path() => info.iter(),
        TypeInfo::Enum(info) => variant(info, &data.type_path)
            .and_then(|v| v.as_struct_variant().ok())
            .ok_or_else(mismatch)?
            .iter(),
        _ => return Err(mismatch().into()),
    };
    for field in &data.fields.0 {
        let path = format!("{path}.{}", field.name);
        let ty = fields
            .clone()
            .find(|f| f.name() == field.name)
            .and_then(|f| f.type_info())
            .ok_or_else(|| format!("Unknown field {path}"))?;
        check_value(&field.value, ty, &path, registry)?;
    }
    Ok(())
}

fn variant<'a>(info: &'a EnumInfo, path: &str) -> Option<&'a VariantInfo> {
    info.iter()
        .find(|v| v.name() == path || info.variant_path(v.name()) == path)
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
        TypeInfo::Enum(info) => variant(info, &data.type_path)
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
        BsnValue::Type(name) if name != ty.type_path() => {
            ty.as_enum()
                .ok()
                .and_then(|info| variant(info, name))
                .and_then(|v| v.as_unit_variant().ok())
                .ok_or_else(mismatch)?;
        }
        BsnValue::List(items) => {
            let length = match ty {
                TypeInfo::Array(info) => info.capacity(),
                TypeInfo::Tuple(info) => info.field_len(),
                _ => items.len(),
            };
            if items.len() != length {
                return Err(mismatch().into());
            }
            for (i, item) in items.iter().enumerate() {
                let element = match ty {
                    TypeInfo::List(info) => info.item_info(),
                    TypeInfo::Set(info) => registry.get_type_info(info.value_ty().id()),
                    TypeInfo::Array(info) => info.item_info(),
                    TypeInfo::Tuple(info) => info.field_at(i).and_then(|f| f.type_info()),
                    _ => None,
                }
                .ok_or_else(mismatch)?;
                check_value(item, element, &format!("{path}[{i}]"), registry)?;
            }
        }
        BsnValue::Map(pairs) => {
            let map = ty.as_map().map_err(|_| mismatch())?;
            for (i, (key, value)) in pairs.iter().enumerate() {
                check_value(
                    key,
                    map.key_info().ok_or_else(mismatch)?,
                    &format!("{path}[{i}].key"),
                    registry,
                )?;
                check_value(
                    value,
                    map.value_info().ok_or_else(mismatch)?,
                    &format!("{path}[{i}]"),
                    registry,
                )?;
            }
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

const NODE_ID: &str = "jackdaw_scene_types::node_id::SceneNodeId";

fn component<'a>(
    registry: &'a TypeRegistry,
    path: &str,
) -> Result<(&'static TypeInfo, &'a ReflectComponent)> {
    registry
        .get_with_type_path(path)
        .or_else(|| {
            let (parent, name) = path.rsplit_once("::")?;
            let ty = registry.get_with_type_path(parent)?;
            ty.type_info().as_enum().ok()?.variant(name)?;
            Some(ty)
        })
        .and_then(|t| Some((t.type_info(), t.data::<ReflectComponent>()?)))
        .ok_or_else(|| format!("Unsupported component {path}").into())
}

pub fn document(
    text: &str,
    types: &AppTypeRegistry,
    known_model: impl Fn(&str) -> bool,
) -> Result<SceneBsnAst> {
    let ast = parse_bsn_text(text)?;
    let registry = types.read();
    for node in ast.world.iter_entities() {
        let Some(patch) = node.get::<BsnPatch>() else {
            continue;
        };
        match patch {
            BsnPatch::Name(_) | BsnPatch::Children(_) => continue,
            BsnPatch::Base(_) | BsnPatch::Template(..) => {
                return Err(format!("Unsupported BSN {patch:?}").into());
            }
            _ => {}
        }
        let path = patch_type_path(patch).unwrap();
        if path == NODE_ID {
            continue;
        }
        let (ty, _) = component(&registry, path)?;
        let fields = match patch {
            BsnPatch::Struct(data) => {
                check_fields(data, ty, path, &registry)?;
                data.fields.0.as_slice()
            }
            BsnPatch::TupleStruct(data) => {
                check_tuple(data, ty, path, &registry)?;
                continue;
            }
            _ => {
                if let TypeInfo::Enum(info) = ty
                    && path != ty.type_path()
                    && !matches!(variant(info, path), Some(VariantInfo::Unit(_)))
                {
                    return Err(format!("Expected unit variant {path}").into());
                }
                if registry
                    .get_type_data::<ReflectDefault>(ty.type_id())
                    .is_none()
                {
                    return Err(format!("{path}: missing reflected default").into());
                }
                &[] // Jackdaw omits braces when all fields have their default values.
            }
        };
        if ty.is::<stellavium_core::Model>() {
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
pub fn import(world: &mut World, ast: SceneBsnAst) -> Result<DynamicWorld> {
    let scene = jackdaw_bsn::load_bsn_document(world, ast);
    let ast = world.resource::<SceneBsnAst>();
    let types = world.resource::<AppTypeRegistry>().read();
    let mut builder = DynamicWorldBuilder::from_world(world, &types);
    for entity in scene.entities {
        // Persist only this node's patches. Bevy rebuilds #[require] state on insertion.
        let mut filter = WorldFilter::default()
            .allow::<Name>()
            .allow::<Children>()
            .allow::<ChildOf>();
        for path in ast.component_type_paths(ast.ast_for(entity).unwrap()) {
            if path == NODE_ID {
                continue;
            }
            let (ty, component) = component(&types, &path)?;
            if !component.contains(world.entity(entity)) {
                return Err(format!("Failed to apply {path}").into());
            }
            filter = filter.allow_by_id(ty.type_id());
        }
        builder = builder.with_component_filter(filter).extract_entity(entity);
    }
    Ok(builder.build())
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
