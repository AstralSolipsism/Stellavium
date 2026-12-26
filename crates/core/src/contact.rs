use bevy::prelude::*;
use bevy::shape::{Aabb3d, IntersectsVolume};

/// Attack frames repeat after period. The active interval is [start, end).
#[derive(Component, Reflect, Default)]
#[reflect(Component, Default)]
#[type_path = "stellavium_core"]
#[require(Transform, Motion)]
pub struct Attack {
    pub center: Vec3,
    pub half_size: Vec3,
    pub rate: u32,
    pub period: u32,
    pub start: u32,
    pub end: u32,
    pub stop: u32,
}

#[derive(Component, Reflect, Default)]
#[reflect(Component, Default)]
#[type_path = "stellavium_core"]
#[require(Transform)]
pub struct HurtBox {
    pub half_size: Vec3,
}

/// The clock and contacts belong to one live attack, never to the document.
#[derive(Component, Default)]
pub struct Motion {
    fraction: f64,
    frame: u32,
    remaining: u32,
    contacts: Vec<Entity>,
}

impl Motion {
    pub fn paused(&self) -> bool {
        self.remaining > 0
    }
}

#[derive(EntityEvent)]
pub struct Hit {
    pub entity: Entity,
    pub attacker: Entity,
    pub frame: u32,
}

pub fn bounds(pose: &GlobalTransform, center: Vec3, half: Vec3) -> Aabb3d {
    let transform = pose.affine();
    Aabb3d::new(
        transform.transform_point3(center),
        transform.matrix3.abs() * half,
    )
}

pub(crate) fn sample(
    mut commands: Commands,
    time: Res<Time>,
    mut attacks: Query<(Entity, &Attack, &GlobalTransform, &mut Motion)>,
    targets: Query<(Entity, &HurtBox, &GlobalTransform)>,
) {
    for (attacker, attack, pose, mut clock) in &mut attacks {
        clock.fraction += time.delta_secs_f64() * f64::from(attack.rate);
        while clock.fraction >= 1.0 {
            clock.fraction -= 1.0;
            if clock.paused() {
                clock.remaining -= 1;
                if !clock.paused() {
                    info!("resume {attacker} at frame {}", clock.frame);
                }
                continue;
            }
            let frame = clock.frame;
            if (attack.start..attack.end).contains(&frame) {
                let area = bounds(pose, attack.center, attack.half_size);
                for (entity, target, transform) in &targets {
                    if entity != attacker
                        && !clock.contacts.contains(&entity)
                        && area.intersects(&bounds(transform, Vec3::ZERO, target.half_size))
                    {
                        commands.trigger(Hit {
                            entity,
                            attacker,
                            frame,
                        });
                        clock.contacts.push(entity);
                        clock.remaining = attack.stop;
                        info!(
                            "hit {attacker} -> {entity} frame={frame} stop={}",
                            attack.stop
                        );
                    }
                }
            }
            clock.frame += 1;
            if clock.frame >= attack.period {
                clock.frame = 0;
                clock.contacts.clear();
            }
        }
    }
}
