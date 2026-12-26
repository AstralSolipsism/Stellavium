use crate::Project;
use bevy::asset::{LoadState, RecursiveDependencyLoadState, io::*};
use bevy::prelude::*;
use sha2::{Digest, Sha256};
use std::{
    fs, io,
    path::{Path, PathBuf},
};
use stellavium_core::Model;

#[derive(Clone)]
struct Cooked {
    root: PathBuf,
    project: Project,
}

impl AssetReader for Cooked {
    async fn read<'a>(&'a self, path: &'a Path) -> Result<VecReader, AssetReaderError> {
        let item = self
            .project
            .assets
            .iter()
            .find(|a| Path::new(&a.path) == path)
            .ok_or_else(|| AssetReaderError::NotFound(path.to_owned()))?;
        let file = self.root.join(path).canonicalize()?;
        if !file.starts_with(&self.root) {
            return Err(io::Error::other(format!("{}: outside cooked root", item.id)).into());
        }
        let bytes = fs::read(file)?;
        let hash = format!("{:x}", Sha256::digest(&bytes));
        if bytes.len() as u64 != item.bytes || hash != item.sha256 {
            return Err(io::Error::other(format!("{}: bytes or sha256 mismatch", item.id)).into());
        }
        info!("{} sha256={hash}", item.id);
        Ok(VecReader::new(bytes))
    }

    async fn read_meta<'a>(&'a self, path: &'a Path) -> Result<VecReader, AssetReaderError> {
        Err(AssetReaderError::NotFound(path.to_owned()))
    }
    async fn is_directory<'a>(&'a self, _: &'a Path) -> Result<bool, AssetReaderError> {
        Ok(false)
    }
    async fn read_directory<'a>(
        &'a self,
        path: &'a Path,
    ) -> Result<Box<PathStream>, AssetReaderError> {
        Err(AssetReaderError::NotFound(path.to_owned()))
    }
}

pub fn install(app: &mut App, project: &Project, root: PathBuf) {
    let reader = Cooked {
        root,
        project: project.clone(),
    };
    app.register_asset_source(
        "cooked",
        AssetSourceBuilder::new(move || Box::new(reader.clone())),
    )
    .insert_resource(project.clone())
    .add_systems(Update, (request, instantiate).chain());
}

#[derive(Component)]
struct Pending(Handle<Gltf>);

fn request(
    mut commands: Commands,
    project: Res<Project>,
    server: Res<AssetServer>,
    models: Query<(Entity, &Model, Has<WorldAssetRoot>), Changed<Model>>,
    mut exit: MessageWriter<AppExit>,
) {
    for (entity, model, live) in &models {
        if let Some(item) = project.model(model) {
            commands
                .entity(entity)
                .insert(Pending(server.load(format!("cooked://{}", item.path))));
        } else {
            error!("{}: unknown glb id {}", project.entry, model.id);
            if !live {
                exit.write(AppExit::error());
            }
        }
    }
}

fn instantiate(
    mut commands: Commands,
    server: Res<AssetServer>,
    files: Res<Assets<Gltf>>,
    waiting: Query<(Entity, &Model, &Pending, Has<WorldAssetRoot>)>,
    mut exit: MessageWriter<AppExit>,
) {
    for (entity, model, pending, live) in &waiting {
        let id = pending.0.id();
        let problem = match server.get_load_states(id) {
            Some(
                (LoadState::Failed(e), _, _) | (_, _, RecursiveDependencyLoadState::Failed(e)),
            ) => e.to_string(),
            Some((LoadState::Loaded, _, RecursiveDependencyLoadState::Loaded)) => {
                let gltf = files.get(id).unwrap();
                if let Some(scene) = gltf.scenes.get(model.scene) {
                    commands
                        .entity(entity)
                        .remove::<Pending>()
                        .insert(WorldAssetRoot(scene.clone()));
                    info!(
                        "{} scene={} meshes={} skins={}",
                        model.id,
                        model.scene,
                        gltf.meshes.len(),
                        gltf.skins.len()
                    );
                    continue;
                }
                format!("missing scene {}", model.scene)
            }
            _ => continue,
        };
        commands.entity(entity).remove::<Pending>();
        error!("{}: {problem}", model.id);
        if !live {
            exit.write(AppExit::error());
        }
    }
}
