#[cfg(feature = "import")]
mod edit;
#[cfg(feature = "desktop")]
mod models;

use bevy::prelude::*;
use serde::Deserialize;
#[cfg(not(feature = "dev"))]
use serde::de::DeserializeSeed;
#[cfg(feature = "import")]
use std::path::PathBuf;
use std::{env, fs};
use stellavium_core::Mechanics;

#[derive(Clone, Deserialize)]
struct Product {
    id: String,
    kind: String,
    #[cfg(feature = "desktop")]
    path: String,
    #[cfg(feature = "desktop")]
    bytes: u64,
    #[cfg(feature = "desktop")]
    sha256: String,
}

#[derive(Clone, Deserialize, Resource)]
struct Project {
    assets: Vec<Product>,
    #[cfg(feature = "dev")]
    cooked_root: PathBuf,
    entry: String,
    #[cfg(feature = "dev")]
    assets_root: PathBuf,
}

impl Project {
    fn model(&self, id: &str) -> Option<&Product> {
        self.assets.iter().find(|a| a.id == id && a.kind == "glb")
    }
}

fn main() -> Result<AppExit> {
    let mut app = App::new();
    app.add_plugins(Mechanics);
    #[cfg(feature = "desktop")]
    {
        #[cfg(feature = "dev")]
        let project: Project = serde_json::from_slice(&fs::read(
            env::var("STELLAVIUM_SESSION").map_err(|_| "Missing STELLAVIUM_SESSION")?,
        )?)?;
        #[cfg(feature = "dev")]
        let root = project.assets_root.clone();
        #[cfg(not(feature = "dev"))]
        let root = env::current_exe()?.parent().unwrap().to_owned();
        #[cfg(not(feature = "dev"))]
        let project: Project = serde_json::from_slice(&fs::read(root.join("manifest.json"))?)?;

        #[cfg(feature = "dev")]
        let cooked = project.cooked_root.clone();
        #[cfg(not(feature = "dev"))]
        let cooked = root.join("cooked");
        models::install(&mut app, &project, cooked.canonicalize()?);
        // A rejected startup can tear down Vulkan while async pipelines are still compiling.
        let plugins = DefaultPlugins
            .set(bevy::render::RenderPlugin {
                synchronous_pipeline_compilation: true,
                ..default()
            })
            .set(AssetPlugin {
                file_path: root.to_string_lossy().into_owned(),
                ..default()
            });
        #[cfg(feature = "dev")]
        let plugins = edit::maybe_windowless(plugins);
        app.add_plugins(plugins);
        #[cfg(feature = "dev")]
        edit::install(&mut app, project.entry);
        #[cfg(not(feature = "dev"))]
        restore(
            app.world_mut(),
            &fs::read_to_string(root.join(project.entry))?,
        )?;
        Ok(app.run())
    }
    #[cfg(not(feature = "desktop"))]
    {
        let mut args = env::args_os().skip(1);
        let project: Project =
            serde_json::from_slice(&fs::read(args.next().ok_or("manifest required")?)?)?;
        let root = PathBuf::from(args.next().ok_or("scene directory required")?).canonicalize()?;
        let file = root.join(&project.entry).canonicalize()?;
        if !file.starts_with(root) || file.extension().is_none_or(|ext| ext != "bsn") {
            return Err(format!("invalid scene entry {}", project.entry).into());
        }
        app.add_plugins((MinimalPlugins, AssetPlugin::default(), TransformPlugin));
        let ast = edit::document(&fs::read_to_string(file)?, app.world().resource(), |id| {
            project.model(id).is_some()
        })
        .map_err(|e| format!("{}: {e}", project.entry))?;
        let scene = edit::import(app.world_mut(), ast);
        let data = scene.serialize(&app.world().resource::<AppTypeRegistry>().read())?;
        let mut replay = App::new();
        replay.add_plugins((
            MinimalPlugins,
            AssetPlugin::default(),
            TransformPlugin,
            Mechanics,
        ));
        restore(replay.world_mut(), &data)?;
        if let Some(path) = args.next() {
            fs::write(path, data)?;
        } else {
            smoke(&mut app)?;
            smoke(&mut replay)?;
        }
        Ok(AppExit::Success)
    }
}

#[cfg(not(feature = "desktop"))]
fn smoke(app: &mut App) -> Result<()> {
    use bevy::time::TimeUpdateStrategy;
    use std::time::Duration;
    use stellavium_core::{Attack, Hit, HurtBox, Motion};

    #[derive(Resource, Default)]
    struct Hits(Vec<(Entity, u32)>);
    let world = app.world_mut();
    let lights: Vec<_> = world
        .query::<&PointLight>()
        .iter(world)
        .map(|l| l.intensity)
        .collect();
    assert!(lights.len() >= 2 && lights.iter().all(|i| *i > 0.0));
    world.query::<&Camera3d>().single(world)?;
    let target = world
        .query_filtered::<Entity, With<HurtBox>>()
        .single(world)?;
    let (actor, attack) = world.query::<(Entity, &Attack)>().single(world)?;
    let (start, stop, period) = (attack.start, attack.stop, attack.period);
    let tick = Duration::from_secs_f64(1.0 / f64::from(attack.rate));
    app.insert_resource(TimeUpdateStrategy::ManualDuration(tick))
        .init_resource::<Hits>()
        .add_observer(|hit: On<Hit>, mut hits: ResMut<Hits>| hits.0.push((hit.entity, hit.frame)));
    let mut paused = 0;
    for _ in 0..=period + stop {
        app.update();
        paused += u32::from(app.world().get::<Motion>(actor).unwrap().paused());
    }
    assert_eq!(app.world().resource::<Hits>().0, [(target, start)]);
    assert!(stop > 0 && paused == stop && !app.world().get::<Motion>(actor).unwrap().paused());
    println!("lights={lights:?} camera + target, hit={start} paused={paused} resumed");
    Ok(())
}

#[cfg(not(feature = "dev"))]
fn restore(world: &mut World, data: &str) -> Result<()> {
    let scene = bevy::world_serialization::serde::WorldDeserializer {
        type_registry: &world.resource::<AppTypeRegistry>().read(),
        load_from_path: &mut world.resource::<AssetServer>(),
    }
    .deserialize(&mut ron::de::Deserializer::from_str(data)?)?;
    #[cfg(not(feature = "desktop"))]
    assert_eq!(
        scene.serialize(&world.resource::<AppTypeRegistry>().read())?,
        data
    );
    scene.write_to_world(world, &mut default())?;
    Ok(())
}
