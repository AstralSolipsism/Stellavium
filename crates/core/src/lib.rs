mod contact;
mod socket;

use bevy::prelude::*;
use bevy::shape::RayCast3d;
pub use contact::{Attack, Hit, HurtBox, Motion, bounds};
pub use socket::{Socket, equip};

pub struct Mechanics;

impl Plugin for Mechanics {
    fn build(&self, app: &mut App) {
        app.register_type::<Model>()
            .register_type::<ViewRig>()
            .register_type::<HurtBox>()
            .register_type::<Socket>()
            .register_type::<Attack>()
            .register_type::<Cutaway>()
            .add_systems(
                PostUpdate,
                (contact::sample, cutaway).after(TransformSystems::Propagate),
            )
            .add_systems(Update, aim);
    }
}

/// World-space target, camera offset and vertical field of view in radians.
#[derive(Component, Reflect, Default)]
#[reflect(Component, Default)]
#[require(Camera3d, bevy::camera::ShadowLodOrigin)]
pub struct ViewRig {
    pub target: Vec3,
    pub offset: Vec3,
    pub fov: f32,
}

fn aim(mut cameras: Query<(&ViewRig, &mut Transform, &mut Projection), Changed<ViewRig>>) {
    for (view, mut camera, mut projection) in &mut cameras {
        *camera =
            Transform::from_translation(view.target + view.offset).looking_at(view.target, Vec3::Y);
        if let Projection::Perspective(perspective) = &mut *projection {
            perspective.fov = view.fov;
        }
    }
}

/// Only tagged occluders block the camera-to-target segment.
#[derive(Component, Reflect, Default)]
#[reflect(Component, Default)]
#[require(Transform, Visibility, CutState)]
pub struct Cutaway {
    pub half_size: Vec2,
    pub thickness: f32,
}

#[derive(Component, Default)]
struct CutState(Option<Visibility>);

fn cutaway(
    cameras: Query<(&ViewRig, &GlobalTransform)>,
    mut objects: Query<(&Cutaway, &GlobalTransform, &mut Visibility, &mut CutState)>,
) {
    for (wall, pose, mut visibility, mut previous) in &mut objects {
        let volume = bounds(
            pose,
            Vec3::ZERO,
            wall.half_size.extend(wall.thickness * 0.5),
        );
        let blocked = cameras.iter().any(|(view, camera)| {
            let offset = view.target - camera.translation();
            Dir3::new(offset).is_ok_and(|dir| {
                RayCast3d::new(camera.translation(), dir, offset.length())
                    .aabb_intersection_at(&volume)
                    .is_some()
            })
        });
        if blocked && previous.0.is_none() {
            previous.0 = Some(*visibility);
            *visibility = Visibility::Hidden;
        } else if !blocked && let Some(saved) = previous.0.take() {
            *visibility = saved;
        }
    }
}

pub fn published() -> WorldFilter {
    WorldFilter::deny_all()
        .allow::<Name>()
        .allow::<Transform>()
        .allow::<Visibility>()
        .allow::<ChildOf>()
        .allow::<Children>()
        .allow::<PointLight>()
        .allow::<Model>()
        .allow::<Socket>()
        .allow::<Attack>()
        .allow::<Cutaway>()
        .allow::<ViewRig>()
        .allow::<HurtBox>()
}

/// Project-local glTF identifier and zero-based scene.
#[derive(Component, Reflect, Default)]
#[reflect(Component, Default)]
#[require(Transform, Visibility)]
pub struct Model {
    pub id: String,
    pub scene: usize,
    pub clip: String,
}
