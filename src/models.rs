use crate::Project;
use bevy::asset::{LoadState, RecursiveDependencyLoadState, io::*};
use bevy::prelude::*;
use bevy::world_serialization::WorldInstanceReady;
use sha2::{Digest, Sha256};
use std::{
    fs, io,
    path::{Path, PathBuf},
};
use stellavium_core::{Model, Motion, Socket, equip};

#[derive(Clone)]
struct Checked {
    root: PathBuf,
    project: Project,
    #[cfg(feature = "dev")]
    scene: Option<AppTypeRegistry>,
}

impl Checked {
    fn file(&self, path: &Path) -> io::Result<PathBuf> {
        let file = self.root.join(path).canonicalize()?;
        if !file.starts_with(&self.root) {
            return Err(io::Error::other(format!(
                "{}: outside root",
                path.display()
            )));
        }
        Ok(file)
    }
}

impl AssetReader for Checked {
    async fn read<'a>(&'a self, path: &'a Path) -> Result<VecReader, AssetReaderError> {
        #[cfg(feature = "dev")]
        if let Some(types) = &self.scene {
            // Reject invalid saves before Jackdaw replaces a live instance.
            if path != Path::new(&self.project.entry) {
                return Err(AssetReaderError::NotFound(path.to_owned()));
            }
            let text = fs::read_to_string(self.file(path)?)?;
            crate::edit::document(&text, types, |id| self.project.model(id).is_some())
                .map_err(|e| io::Error::other(format!("{}: {e}", path.display())))?;
            return Ok(VecReader::new(text.into_bytes()));
        }
        let item = self
            .project
            .assets
            .iter()
            .find(|a| Path::new(&a.path) == path)
            .ok_or_else(|| AssetReaderError::NotFound(path.to_owned()))?;
        let bytes = self
            .file(path)
            .and_then(fs::read)
            .map_err(|error| io::Error::other(format!("{}: {error}", item.id)))?;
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
    #[cfg(feature = "dev")]
    {
        let reader = Checked {
            root: project.assets_root.clone(),
            project: project.clone(),
            scene: Some(app.world().resource::<AppTypeRegistry>().clone()),
        };
        app.register_asset_source(
            AssetSourceId::Default,
            AssetSourceBuilder::platform_default(&reader.root.to_string_lossy(), None)
                .with_reader(move || Box::new(reader.clone())),
        );
    }
    let reader = Checked {
        #[cfg(feature = "dev")]
        scene: None,
        root,
        project: project.clone(),
    };
    app.register_asset_source(
        "cooked",
        AssetSourceBuilder::new(move || Box::new(reader.clone())),
    )
    .insert_resource(project.clone())
    // Finish model commands before Jackdaw replaces scene entities in Update.
    .add_systems(PreUpdate, (request, instantiate, sync_animation).chain())
    .add_observer(ready);
}

#[derive(Component)]
struct Pending(Handle<Gltf>);

#[derive(Component)]
struct Ready;

#[derive(Component)]
struct Loaded {
    // Retain the source so a socket edit cannot reload and respawn its live scene.
    _source: Handle<Gltf>,
    clip: Option<Handle<AnimationClip>>,
}

type SelectionChanged = Or<(Changed<Model>, Changed<Socket>)>;
type Loading<'a> = (
    Entity,
    &'a Model,
    &'a Pending,
    Has<Loaded>,
    Option<(&'a Socket, &'a ChildOf)>,
);

fn request(
    mut commands: Commands,
    project: Res<Project>,
    server: Res<AssetServer>,
    models: Query<(Entity, &Model, Has<Loaded>), SelectionChanged>,
    mut exit: MessageWriter<AppExit>,
) {
    for (entity, model, live) in &models {
        if let Some(item) = project.model(&model.id) {
            commands
                .entity(entity)
                .insert(Pending(server.load(format!("cooked://{}", item.path))));
        } else {
            commands.entity(entity).remove::<Pending>();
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
    waiting: Query<Loading>,
    rigs: Query<(), With<Ready>>,
    mut exit: MessageWriter<AppExit>,
) {
    for (entity, model, pending, live, attachment) in &waiting {
        let id = pending.0.id();
        let loaded = match server.get_load_states(id) {
            Some(
                (LoadState::Failed(e), _, _) | (_, _, RecursiveDependencyLoadState::Failed(e)),
            ) => Err(e.to_string()),
            Some((LoadState::Loaded, _, RecursiveDependencyLoadState::Loaded)) => {
                select(files.get(id).unwrap(), &pending.0, model)
            }
            _ => continue,
        };
        let (root, selected) = match loaded {
            Ok(selection) => selection,
            Err(problem) => {
                commands.entity(entity).remove::<Pending>();
                error!("{}: {problem}", model.id);
                if !live {
                    exit.write(AppExit::error());
                }
                continue;
            }
        };
        if let Some((socket, parent)) = attachment {
            let owner = parent.parent();
            if !rigs.contains(owner) {
                continue;
            }
            let socket = socket.clone();
            commands.queue(move |world: &mut World| {
                if let Err(e) = equip(world, owner, &socket, root) {
                    error!("{e}");
                    if !live {
                        world.write_message(AppExit::error());
                    }
                } else {
                    world.entity_mut(entity).insert(selected);
                }
            });
        } else {
            commands
                .entity(entity)
                .insert((root, selected))
                .remove::<Ready>();
        }
        commands.entity(entity).remove::<Pending>();
        info!("{} scene={}", model.id, model.scene);
    }
}

fn select(
    gltf: &Gltf,
    source: &Handle<Gltf>,
    model: &Model,
) -> std::result::Result<(WorldAssetRoot, Loaded), String> {
    let scene = gltf
        .scenes
        .get(model.scene)
        .ok_or_else(|| format!("missing scene {}", model.scene))?;
    let clip = if model.clip.is_empty() {
        None
    } else {
        let clip = gltf
            .named_animations
            .get(model.clip.as_str())
            .ok_or_else(|| format!("missing clip {}", model.clip))?;
        Some(clip.clone())
    };
    Ok((
        WorldAssetRoot(scene.clone()),
        Loaded {
            _source: source.clone(),
            clip,
        },
    ))
}

fn ready(
    event: On<WorldInstanceReady>,
    mut commands: Commands,
    models: Query<&Loaded>,
    children: Query<&Children>,
    mut players: Query<&mut AnimationPlayer>,
    mut graphs: ResMut<Assets<AnimationGraph>>,
) {
    // A reload can despawn both the root and its players before these commands run.
    commands.entity(event.entity).try_insert(Ready);
    if let Ok(Loaded {
        clip: Some(clip), ..
    }) = models.get(event.entity)
    {
        let (graph, node) = AnimationGraph::from_clip(clip.clone());
        let graph = graphs.add(graph);
        for child in children.iter_descendants(event.entity) {
            if let Ok(mut player) = players.get_mut(child) {
                player.play(node).repeat();
                commands
                    .entity(child)
                    .try_insert(AnimationGraphHandle(graph.clone()));
            }
        }
    }
}

fn sync_animation(
    actions: Query<(Entity, &Motion), Changed<Motion>>,
    children: Query<&Children>,
    mut players: Query<&mut AnimationPlayer>,
) {
    for (actor, motion) in &actions {
        for child in children.iter_descendants(actor) {
            if let Ok(mut player) = players.get_mut(child)
                && motion.paused() != player.all_paused()
            {
                if motion.paused() {
                    player.pause_all();
                } else {
                    player.resume_all();
                }
            }
        }
    }
}
