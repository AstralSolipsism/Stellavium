use bevy::prelude::*;

/// Slash-separated child names starting at the loaded scene, and pose relative to the joint.
#[derive(Component, Reflect, Default, Clone)]
#[reflect(Component, Default)]
#[type_path = "stellavium_core"]
pub struct Socket {
    pub joint: String,
    pub slot: String,
    pub local: Transform,
}

#[derive(Component)]
struct Equipped(Entity, String);

pub fn equip(
    world: &mut World,
    owner: Entity,
    socket: &Socket,
    item: impl Bundle,
) -> Result<Entity> {
    let mut joint = owner;
    for segment in socket.joint.split('/') {
        let mut candidates = world
            .get::<Children>(joint)
            .into_iter()
            .flatten()
            .filter(|&&child| {
                world
                    .get::<Name>(child)
                    .is_some_and(|n| n.as_str() == segment)
            });
        let Some(&next) = candidates.next() else {
            return Err(format!("missing joint {}", socket.joint).into());
        };
        if candidates.next().is_some() {
            return Err(format!("ambiguous joint {}", socket.joint).into());
        }
        joint = next;
    }
    let old = world
        .query::<(Entity, &Equipped)>()
        .iter(world)
        .find(|(_, binding)| binding.0 == owner && binding.1 == socket.slot);
    if let Some((old, _)) = old {
        world.despawn(old);
    }
    let entity = world
        .spawn((
            item,
            socket.local,
            ChildOf(joint),
            Equipped(owner, socket.slot.clone()),
        ))
        .id();
    info!(
        "equipped {} on {} entity={entity}",
        socket.slot, socket.joint
    );
    Ok(entity)
}
