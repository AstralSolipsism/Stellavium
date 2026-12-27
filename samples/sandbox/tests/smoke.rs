#![cfg(all(feature = "import", not(any(feature = "desktop", feature = "dev"))))]
use bevy::prelude::*;
use std::path::Path;

#[test]
fn sandbox_and_replay() -> Result<()> {
    let project = stellavium::Project::read(Path::new("project/manifest.json"))?;
    let (mut app, mut replay, _) = project.import((), Path::new("assets"))?;
    smoke(&mut app)?;
    smoke(&mut replay)
}

fn smoke(app: &mut App) -> Result<()> {
    use bevy::time::TimeUpdateStrategy;
    use std::time::Duration;
    use stellavium::core::{Attack, Hit, HurtBox, Motion};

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
