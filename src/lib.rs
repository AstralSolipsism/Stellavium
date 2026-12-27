//! Shared game host. Forward dev, import and desktop separately from the game.
#[cfg(feature = "import")]
mod edit;
#[cfg(feature = "desktop")]
mod models;

use bevy::{app::Plugins, prelude::*};
use serde::Deserialize;
#[cfg(not(feature = "dev"))]
use serde::de::DeserializeSeed;
use sha2::{Digest, Sha256};
use std::{
    env, fs, io,
    path::{Path, PathBuf},
};
pub use stellavium_core as core;
use stellavium_core::Mechanics;

#[derive(Clone, Deserialize)]
struct Product {
    id: String,
    kind: String,
    path: String,
    bytes: u64,
    sha256: String,
}

fn file(root: &Path, path: &Path) -> io::Result<PathBuf> {
    let root = root.canonicalize()?;
    let resolved = root.join(path).canonicalize()?;
    if !resolved.starts_with(&root) {
        return Err(io::Error::other(format!(
            "{}: outside root",
            path.display()
        )));
    }
    Ok(resolved)
}

impl Product {
    fn read(&self, root: &Path) -> io::Result<Vec<u8>> {
        let bytes = file(root, Path::new(&self.path))
            .and_then(fs::read)
            .map_err(|error| io::Error::other(format!("{}: {error}", self.id)))?;
        let hash = format!("{:x}", Sha256::digest(&bytes));
        if bytes.len() as u64 != self.bytes || hash != self.sha256 {
            return Err(io::Error::other(format!(
                "{}: bytes or sha256 mismatch",
                self.id
            )));
        }
        info!("{} sha256={hash}", self.id);
        Ok(bytes)
    }
}

#[derive(Clone, Deserialize, Resource)]
pub struct Project {
    schema: u32,
    project: String,
    assets: Vec<Product>,
    entry: String,
    #[cfg(feature = "dev")]
    cooked_root: PathBuf,
    #[cfg(feature = "dev")]
    assets_root: PathBuf,
}

impl Project {
    pub fn read(path: &Path) -> Result<Self> {
        let project: Self = serde_json::from_slice(&fs::read(path)?)?;
        if project.schema != 1 || project.project.is_empty() {
            return Err(format!("{}: invalid project or schema", path.display()).into());
        }
        Ok(project)
    }

    fn model(&self, id: &str) -> Option<&Product> {
        self.assets.iter().find(|a| a.id == id && a.kind == "glb")
    }

    /// Check the entire cooked selection, including files not used by the entry scene.
    pub fn verify(&self, cooked: &Path) -> Result<()> {
        let root = cooked.canonicalize()?;
        for asset in &self.assets {
            asset.read(&root)?;
        }
        Ok(())
    }

    /// Import the authored scene and replay it in a second app for game-specific tests.
    /// The launcher also verifies every cooked file before calling this.
    #[cfg(all(feature = "import", not(feature = "desktop")))]
    pub fn import<M>(
        &self,
        game: impl Plugins<M> + Clone,
        assets: &Path,
    ) -> Result<(App, App, String)> {
        let new_app = || {
            let mut app = App::new();
            app.add_plugins((
                MinimalPlugins,
                AssetPlugin::default(),
                TransformPlugin,
                Mechanics,
            ))
            .add_plugins(game.clone());
            app
        };
        let mut app = new_app();
        let path = file(assets, Path::new(&self.entry))?;
        if path.extension().is_none_or(|ext| ext != "bsn") {
            return Err(format!("invalid scene entry {}", self.entry).into());
        }
        let ast = edit::document(&fs::read_to_string(path)?, app.world().resource(), |id| {
            self.model(id).is_some()
        })
        .map_err(|e| format!("{}: {e}", self.entry))?;
        let scene =
            edit::import(app.world_mut(), ast).map_err(|e| format!("{}: {e}", self.entry))?;
        let data = scene.serialize(&app.world().resource::<AppTypeRegistry>().read())?;
        let mut replay = new_app();
        restore(replay.world_mut(), &data)?;
        Ok((app, replay, data))
    }
}

/// Start the game with the same plugins in development, export and playback.
#[cfg(feature = "desktop")]
pub fn run<M>(game: impl Plugins<M> + Clone) -> Result<AppExit> {
    let mut app = App::new();
    #[cfg(feature = "dev")]
    let project = Project::read(Path::new(
        &env::var_os("STELLAVIUM_SESSION").ok_or("Missing STELLAVIUM_SESSION")?,
    ))?;
    #[cfg(feature = "dev")]
    let root = project.assets_root.clone();
    #[cfg(not(feature = "dev"))]
    let root = env::current_exe()?.parent().unwrap().to_owned();
    #[cfg(not(feature = "dev"))]
    let project = Project::read(&root.join("manifest.json"))?;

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
    app.add_plugins(plugins)
        .add_plugins(Mechanics)
        .add_plugins(game);
    #[cfg(feature = "dev")]
    edit::install(&mut app, project.entry);
    #[cfg(not(feature = "dev"))]
    restore(
        app.world_mut(),
        &fs::read_to_string(root.join(project.entry))?,
    )?;
    Ok(app.run())
}

#[cfg(all(feature = "import", not(feature = "desktop")))]
pub fn run<M>(game: impl Plugins<M> + Clone) -> Result<AppExit> {
    let mut args = env::args_os().skip(1);
    let project = Project::read(Path::new(&args.next().ok_or("manifest required")?))?;
    let assets = PathBuf::from(args.next().ok_or("scene directory required")?);
    project.verify(Path::new(&args.next().ok_or("cooked directory required")?))?;
    let (_, _, data) = project.import(game, &assets)?;
    if let Some(path) = args.next() {
        fs::write(path, data)?;
    }
    println!(
        "{}: {} verified, {} cooked files, scene replay OK",
        project.project,
        project.entry,
        project.assets.len()
    );
    Ok(AppExit::Success)
}

#[cfg(not(feature = "dev"))]
fn restore(world: &mut World, data: &str) -> Result<()> {
    let scene = bevy::world_serialization::serde::WorldDeserializer {
        type_registry: &world.resource::<AppTypeRegistry>().read(),
        load_from_path: &mut world.resource::<AssetServer>(),
    }
    .deserialize(&mut ron::de::Deserializer::from_str(data)?)?;
    #[cfg(not(feature = "desktop"))]
    if scene.serialize(&world.resource::<AppTypeRegistry>().read())? != data {
        return Err("scene changed during serialization round trip".into());
    }
    scene.write_to_world(world, &mut default())?;
    Ok(())
}

#[cfg(all(test, unix))]
#[test]
fn linked_root_accepts_entry_but_rejects_escape() -> io::Result<()> {
    use std::os::unix::fs::symlink;

    let dir = tempfile::tempdir()?;
    let assets = dir.path().join("assets");
    let alias = dir.path().join("alias");
    fs::create_dir(&assets)?;
    symlink(&assets, &alias)?;
    let entry = Path::new("scene.bsn");
    fs::write(assets.join(entry), "#Scene")?;
    assert_eq!(fs::read_to_string(file(&alias, entry)?)?, "#Scene");

    let outside = dir.path().join(entry);
    fs::rename(assets.join(entry), &outside)?;
    symlink(outside, assets.join(entry))?;
    assert!(file(&alias, entry).is_err());
    Ok(())
}
