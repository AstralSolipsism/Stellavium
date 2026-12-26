use bevy::prelude::*;
use std::time::Duration;
use stellavium_core::*;

#[test]
fn cutaway_restores_authored_visibility() {
    let mut app = App::new();
    app.add_plugins((MinimalPlugins, TransformPlugin, Mechanics));
    let world = app.world_mut();
    let camera = world
        .spawn(ViewRig {
            offset: Vec3::Z * 4.0,
            target: Vec3::ZERO,
            fov: 1.0,
        })
        .id();
    let wall = world
        .spawn((
            Cutaway {
                half_size: Vec2::ONE,
                thickness: 0.5,
            },
            Transform::from_xyz(0.0, 0.0, 2.0),
            Visibility::Visible,
        ))
        .id();
    app.update();
    assert_eq!(
        app.world().get::<Visibility>(wall),
        Some(&Visibility::Hidden)
    );
    app.world_mut().get_mut::<ViewRig>(camera).unwrap().offset = Vec3::X * 4.0;
    app.update();
    assert_eq!(
        app.world().get::<Visibility>(wall),
        Some(&Visibility::Visible)
    );
}

#[test]
fn missing_socket_keeps_previous() {
    let mut world = World::new();
    let owner = world.spawn_empty().id();
    let hand = world.spawn((Name::new("hand"), ChildOf(owner))).id();
    let mut socket = Socket {
        joint: "hand".into(),
        slot: "main".into(),
        ..default()
    };
    let blade = equip(&mut world, owner, &socket, Name::new("blade")).unwrap();
    socket.joint = "absent".into();
    assert!(
        equip(&mut world, owner, &socket, ())
            .unwrap_err()
            .to_string()
            .contains("absent")
    );
    socket.joint = "hand".into();
    let duplicate = world.spawn((Name::new("hand"), ChildOf(owner))).id();
    assert!(equip(&mut world, owner, &socket, ()).is_err());
    assert_eq!(world.get::<ChildOf>(blade).unwrap().parent(), hand);
    world.despawn(duplicate);
    let shield = equip(&mut world, owner, &socket, Name::new("shield")).unwrap();
    assert!(world.get_entity(blade).is_err());
    assert_eq!(world.get::<ChildOf>(shield).unwrap().parent(), hand);
}

#[derive(Resource, Default)]
struct Hits(Vec<(Entity, u32)>);

#[test]
fn one_hit_per_window() {
    let mut app = App::new();
    app.add_plugins((Mechanics, TransformPlugin))
        .init_resource::<Time>()
        .init_resource::<Hits>()
        .add_observer(|hit: On<Hit>, mut hits: ResMut<Hits>| {
            hits.0.push((hit.entity, hit.frame));
        });
    let w = app.world_mut();
    w.resource_mut::<Time>()
        .advance_by(Duration::from_millis(50));
    let attacker = w
        .spawn(Attack {
            rate: 20,
            period: 5,
            start: 1,
            end: 4,
            stop: 2,
            half_size: Vec3::ONE,
            ..default()
        })
        .id();
    let target = w
        .spawn(HurtBox {
            half_size: Vec3::ONE,
        })
        .id();
    for (tick, expected) in [false, true, true, false, false, false, false, false, true]
        .into_iter()
        .enumerate()
    {
        if tick == 6 {
            // First contact exactly at the excluded end.
            app.world_mut().spawn(HurtBox {
                half_size: Vec3::ONE,
            });
        }
        app.update();
        assert_eq!(
            app.world().get::<Motion>(attacker).unwrap().paused(),
            expected
        );
        if tick == 6 {
            assert_eq!(app.world().resource::<Hits>().0, [(target, 1)]);
        }
    }
    assert_eq!(app.world().resource::<Hits>().0.len(), 3);
}
