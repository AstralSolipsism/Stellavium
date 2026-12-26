use bevy::prelude::*;

pub struct Mechanics;

impl Plugin for Mechanics {
    fn build(&self, app: &mut App) {
        app.register_type::<Model>()
            .register_type::<ViewRig>()
            .register_type::<HurtBox>()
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

/// Local box centred on the entity.
#[derive(Component, Reflect, Default)]
#[reflect(Component, Default)]
#[require(Transform)]
pub struct HurtBox {
    pub half_size: Vec3,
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
}
