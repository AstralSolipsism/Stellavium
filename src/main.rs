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
use stellavium_core::{Mechanics, Model};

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
    fn model(&self, model: &Model) -> Option<&Product> {
        self.assets
            .iter()
            .find(|a| a.id == model.id && a.kind == "glb")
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
        let file = root.join(&project.entry);
        #[cfg(feature = "dev")]
        let cooked = project.cooked_root.clone();
        #[cfg(not(feature = "dev"))]
        let cooked = root.join("cooked");
        models::install(&mut app, &project, cooked.canonicalize()?);
        let plugins = DefaultPlugins.set(AssetPlugin {
            file_path: root.to_string_lossy().into_owned(),
            ..default()
        });
        #[cfg(feature = "dev")]
        let plugins = edit::maybe_windowless(plugins);
        app.add_plugins(plugins);
        #[cfg(feature = "dev")]
        {
            edit::document(&fs::read_to_string(&file)?, app.world().resource())
                .map_err(|e| format!("{}: {e}", project.entry))?;
            edit::install(&mut app, project.entry);
        }
        #[cfg(not(feature = "dev"))]
        restore(app.world_mut(), &fs::read_to_string(file)?)?;
        Ok(app.run())
    }
    #[cfg(not(feature = "desktop"))]
    {
        let mut args = env::args_os().skip(1);
        let project: Project =
            serde_json::from_slice(&fs::read(args.next().ok_or("manifest required")?)?)?;
        let file =
            PathBuf::from(args.next().ok_or("scene directory required")?).join(&project.entry);
        app.add_plugins((MinimalPlugins, AssetPlugin::default(), TransformPlugin));
        let scene = edit::import(app.world_mut(), &fs::read_to_string(file)?)
            .map_err(|e| format!("{}: {e}", project.entry))?;
        let data = scene.serialize(&app.world().resource::<AppTypeRegistry>().read())?;
        let mut replay = App::new();
        replay.add_plugins((
            MinimalPlugins,
            AssetPlugin::default(),
            TransformPlugin,
            Mechanics,
        ));
        restore(replay.world_mut(), &data)?;
        for a in [&mut app, &mut replay] {
            a.update();
            let world = a.world_mut();
            for model in world.query::<&Model>().iter(world) {
                if project.model(model).is_none() {
                    return Err(format!("{}: unknown glb id {}", project.entry, model.id).into());
                }
            }
            let lights: Vec<_> = world
                .query::<&PointLight>()
                .iter(world)
                .map(|l| l.intensity)
                .collect();
            assert!(lights.len() >= 2 && lights.iter().all(|i| *i > 0.0));
            assert!(world.query::<&Camera3d>().single(world).is_ok());
            assert!(
                world
                    .query::<&stellavium_core::HurtBox>()
                    .iter(world)
                    .next()
                    .is_some()
            );
            println!("{} lights={lights:?} camera + target", project.entry);
        }
        if let Some(path) = args.next() {
            fs::write(path, data)?;
        }
        Ok(AppExit::Success)
    }
}

#[cfg(not(feature = "dev"))]
fn restore(world: &mut World, data: &str) -> Result<()> {
    let scene = bevy::world_serialization::serde::WorldDeserializer {
        type_registry: &world.resource::<AppTypeRegistry>().read(),
        load_from_path: &mut world.resource::<AssetServer>(),
    }
    .deserialize(&mut ron::de::Deserializer::from_str(data)?)?;
    scene.write_to_world(world, &mut default())?;
    Ok(())
}
