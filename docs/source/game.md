# Game

The `game` package is the session's runtime: the `FlightState` that owns
every live subsystem, physics integration, collision resolution, time
keeping, and the mission engine that runs a level's scripted events. This
page is the guided tour; the per-class API is in the
[code reference](apidocs/index.rst).

The code lives in [`src/space_flight/game/`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/game/),
with level definitions under
[`game/levels/`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/game/levels/) and the mission engine
under [`game/scenario/`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/game/scenario/).

## `FlightState` — the session owner

[`flight_state.py`](../../src/space_flight/game/flight_state.py)'s `FlightState`
is the app state active while flying (as opposed to menus or loading
screens); `game` elsewhere in the codebase almost always means "the current
`FlightState`". It owns every session-scoped object (see
[Where things live](#where-things-live)) plus the player, the scene and the
HUD, and drives the per-frame update.

- **Two-phase, animated level entry.** `enter()` builds the level around a
  hyperspace-jump animation
  ([`hyperspace_loading_state.py`](../../src/space_flight/game/hyperspace_loading_state.py),
  drawing with the opaque look of the shared
  [hyperspace overlay](fx.md#hyperspace_overlaypy-the-hyperspace-jump-effect)):
  1. the level's upfront function runs synchronously on a black screen for the
     GPU-heavy one-time work (the player, then the scene's heavy objects, such
     as a planet's whole world), so its first-render compile spike is
     invisible;
  2. the loading overlay then advances `_build_generator` (the rest of the
     scene, then the mission) one step per frame via `_advance_build`,
     during its looping "inside" phase;
  3. `_on_build_complete` wires up input, HUD and tasks, still hidden behind
     the animation;
  4. `_on_reveal` starts the simulation partway through the drop-out
     ("outof") phase, when its black background starts dissolving into the
     scene behind the streaks (`REVEAL_START`), so the world is alive the
     moment it becomes visible. The overlay pops when the drop ends. Its
     frame time is clamped (`MAX_DT`), so a stall in the first simulated
     frames shows as a hitch instead of cutting the dissolve short.

  With `WAIT_FOR_JUMP_KEY` (`True` by default) the overlay holds the tunnel
  after the build until the player presses the jump-out key. Headless runs
  (`FlightState(app, headless=True)`) skip the overlay and HUD:
  `_enter_headless` builds both phases synchronously and starts at once.
- **`update_game_world_task`** is the fixed per-frame order: delayed methods
  → kill destructibles whose health hit zero → resolve collisions →
  recompute actor interactions → integrate physics → run every actor's
  registered update methods (`game.method_lists`) → re-centre the render
  origin on the player, then the depth camera and the scene follow it
  (`follow_render_origin`, see
  [The floating render origin](#the-floating-render-origin) and
  [Depth](#depth)) → check player death. **`update_mission_task`** separately advances `game.mission`. Both
  are no-ops while `is_paused`.
- **`initialize_game_structure()`** builds the session-scoped objects in
  dependency order; **`exit()`** tears them down in roughly reverse order
  (the `Mission` is simply dropped).
- `pause()`/`resume()` propagate to `IntervalManager`, `GameTimeManager` and
  `SFX` (sounds are silenced while a menu is open), so intervals, the game
  clock and the sound freeze together (e.g. for the pause menu). `exit()` also
  stops and releases every pooled sound still playing
  (`SFX.stop_level_sounds`).

## The floating render origin

The scene graph has three frames that are easy to confuse:

- **The world frame** is where gameplay lives: physics (`pawn.position`, in
  float64 numpy), AI, missions, collision points as the handlers report them.
- **`game.root_node`'s frame is local:** local = world −
  `game.render_origin.origin`. `root_node` is the single child of `render`
  created by `initialize_game_structure()`, and every gameplay node hangs under
  it: ships, munitions, particle buffers, waypoints, 2D planets. WorldBuilder's
  parts are the exception: a `World` (sky, lights, planets) and an asteroid
  field hang under `render` and place themselves around the camera in float64,
  from the player's world position.
- **`render` is the frame Panda3D draws from.** The engine composes every
  node's net transform from `render` down, in float32.

**Why.** A float32 world position only has a coarse grid far from the
origin: about 1 mm at 10 km, 8 mm at 100 km, and 1 m at the moon's distance
(10,000 km), which a warp now reaches. Everything placed in world coordinates
would jitter by that much. That covers bolts, sparks and other ships, but also
culling, which runs in `root_node`'s frame: cockpit parts closer to the camera
than a grid step blink in and out.

[`RenderOrigin`](../../src/space_flight/game/render_origin.py) keeps every
coordinate in the scene graph small:

- **`origin`** is a float64 world point near the player.
  `to_local(world)` / `to_world(local)` convert between the world and the
  root's frame, in float64.
- **`follow(player_position)`** runs every frame from
  `FlightState.recenter_render_origin()`, right after the actors' updates, and
  once before the level builds so it starts centred.
  - When the player is more than `REBASE_DISTANCE_M` (5 km) from the origin,
    it **re-bases**: the origin jumps onto the player, and the root's direct
    children are shifted back by the jump. A node placed once (a waypoint, a
    particle buffer) stays where it was in the world; a node placed every frame
    (a ship) is placed afresh anyway. Subscribers (`subscribe`) are told the
    shift.
  - Then it offsets the root by −(player − origin), a small vector, so that
    the player sits at render's origin. The ship node and that offset are
    rounded from the same float64 value, so they cancel exactly: the camera and
    the cockpit (siblings under the ship node) never shake against each other
    (issue #29). After a re-base, `FlightState` places the player's ship again
    from float64.
- Render's origin is therefore always the player's world position, which is
  what the scene's WorldBuilder world is given. It needs no change.

**Rules for code that touches the scene graph:**

- **Convert at the boundary.**
  - World → node: `node.setPos(*game.render_origin.to_local(world))`.
  - Node → world: `game.render_origin.to_world(node.getPos(game.root_node))`,
    and the same for `getSurfacePoint(root_node)` and `getMat(root_node)`
    transforms.
  - Directions, normals and rotations need no conversion: the frames differ by
    a translation only.
  - A query that takes a point together with its frame (WorldBuilder's terrain
    `material_at`, `velocity_at`) gets the local point with `root_node`.
- **Keep world positions in float64.** A world point in a float32 `Point3`
  is rounded to the metre far from the origin. `CollisionSystem._world_point`
  and `impact_position` return float64 arrays.
- **Parent new nodes under `root_node`.** Local moves (`setPos()` with no
  reference node) are unaffected. A grandchild placed every frame relative to
  its parent breaks on a re-base (only direct children are shifted): move the
  direct child instead, as `Planet2D` does.
- **Don't interpolate in the root's frame.** An interval would jump at a
  re-base. Munitions coast instead: each frame, launch + velocity × time, in
  float64 (`Munition.move`).
- **Particle buffers write spawn positions relative to an anchor.** The
  buffer's node is placed at the anchor. A spawn more than `ANCHOR_REACH_M`
  from it moves the anchor, rewriting the live particles' positions (see
  [docs/fx.md](fx.md)).
- **Treat render-space positions as valid for the current frame only.**
  `render` space moves with the player every frame.
- **In shaders,** Panda3D's `p3d_ModelMatrix`, `p3d_ViewMatrix` and
  `p3d_ViewProjectionMatrix` are relative to `render`, not to the world. Don't
  mix them with world positions. See the shader
  [mental model](shaders.md#mental-model) for how each shader deals with it.
- **3D audio** (`Audio3DManager`) works in `render` space. That's fine because
  only positions relative to the listener matter, but a sound must be placed
  before it plays: see `SFX.attach_sound` in [docs/fx.md](fx.md).

**What stays at world scale:** world-anchored shader noise (the ocean swell)
is sampled at world coordinates.

The behaviour is pinned by [`tests/test_render_origin.py`](../../tests/test_render_origin.py)
(conversions, re-basing, munitions and particles across a re-base, and a node
placed to the millimetre at the moon's distance) and by the
`recenter_render_origin` tests in
[`tests/test_flight_state.py`](../../tests/test_flight_state.py), including one
that shows the imprecision without it.

## Depth

One standard depth buffer cannot cover a cockpit a metre away and a horizon
600 km away: with a 24-bit buffer and a 1 m near plane, two surfaces at 10 km
must be about 6 m apart to be told apart.

`Scene.depth` is WorldBuilder's `ReversedDepthCamera` (WorldBuilder #57), in
every drawn level, so the level scripts never deal with it: one camera with a
reversed, infinite projection (near at 1, infinity at 0) and a 32-bit float
depth buffer, about 1e-7 of the distance at every range. It draws the view
into a scene buffer of its own, at the world's render scale and with its MSAA
(the graphics settings' `world.render`), and shows it in the window where
`app.cam` drew, through WorldBuilder's post chain (a copy, FXAA, or FSR 1).
`app.cam`'s region is switched off meanwhile.

**Clip control.** `simulator.py` sets `gl-depth-zero-to-one #t` before the
window opens (OpenGL's 0-1 depth keeps the float precision); not on macOS,
whose OpenGL has none: there the depth keeps about a 24-bit range's precision
(far planets' depths may fight). The near plane stays at 1 m everywhere.

**Lifecycle.**
- The scene builds it in `build_upfront`. It is the loaded world's (`GameWorld.depth`, from WorldBuilder's `load_world`), and the
  scene hands its depth mode to the rear-view mirror.
- Each frame, `follow_render_origin()` calls `scene.update_after_recenter()`:
  `GameWorld.update` gives the camera the world's far distance, and draws the
  world.
- `exit()` has the scene remove it (`Scene.release_depth()`, which also gives
  the mirror the standard depth back) first.
- Headless (no window), `load_world` builds no depth camera
  (`GameWorld.depth` is None) and no sea: `build_upfront` then leaves the
  mirror as it is.

**What draws or reads depth.**
- The HUD's markers (`project_to_screen`) project through `app.camLens`, which
  stays a standard lens: unaffected.
- The laser writes its own depth (`laser.frag`): through WorldBuilder's shared
  depth mode (`uDepthMode`, `world_builder.depth.depth_mode_input`).
- The rear-view mirror draws the scene with a camera of its own: reversed too
  (`RearViewMirror.set_depth_mode`), or the sky, pinned at the reversed far
  plane, fails its depth test there.
- Translucent volumes (shield bubbles) are drawn once by the one camera. A
  cloud in front of one hides it through its shader (WorldBuilder's
  `cloud_cover.glsl`, see [shaders.md](shaders.md)).

## Time keeping

[`time_keeping.py`](../../src/space_flight/game/time_keeping.py) has three small
pause-aware managers:

- **`GameTimeManager`** is the single source of truth for game time. It
  subtracts the cumulative time spent paused (`time_in_pause_s`) from
  Panda3D's real clock, so `get_current_time()` and `get_time_step()` freeze
  across a pause instead of jumping when play resumes. Everything that needs
  "now" or "dt" — physics, PID controllers, cooldowns — reads it rather than
  Panda3D's clock.
- **`IntervalManager`** tracks Panda3D `Interval`s (like the laser travel
  animation) so they pause/resume as a group, and drops each one once it
  finishes (`on_interval_done`).
- **`DelayedMethodManager`** reimplements Panda3D's `doMethodLater` on game
  time, so scheduled callbacks (laser cleanup, sound release, hit-force
  removal) respect pause too.

## `Integrator` — shared physics stepping

[`integrator.py`](../../src/space_flight/game/integrator.py)'s `Integrator` is
one flat state buffer shared by every physics-driven actor (ships, capital
ships), not one integrator per actor. Each frame, each actor calls
`set_state_variables` to claim the next contiguous slice of a pre-allocated
array (`FlightState` allocates `max_state_size=5000`) and gets back the index
to read its result from after `step()`. This avoids per-actor allocation and
lets one call advance the whole simulation. `step()` is a 2nd-order
Adams-Bashforth integrator (forward Euler on the very first step, when there
is no previous time step, and whenever the step is more than 10 times longer or
shorter than the previous one: AB2 extrapolates with `dt / dt_previous`, which
diverges after a long frame such as a stall or a load), computed in place on the claimed `[:next_idx]`
slice only; it then releases the whole buffer, since which actors exist can
change from frame to frame. `first_order_euler_step` is a separate one-off
integrator for low-precision motion (e.g. the player's camera head bob) that
needs no slot in the shared buffer.

## `CollisionSystem` — layers, routing and physical response

[`collisions.py`](../../src/space_flight/game/collisions.py) defines the
Panda3D collision layers and owns the handlers that turn a raw collision
entry into game effects.

- **`CollisionLayers`** defines bitmask layers (`MUNITION`, `SHIELD`,
  `DESTRUCTIBLE`, `ENVIRONMENT`, `DECOY`, plus `SENSOR` sharing bit 0 with
  `MUNITION`) and, for each collider type
  (`laser`/`ordnance`/`flare`/`sensor`/`destructible`/`terrain`/`subsystem`/`shield`),
  which layers it collides *from* and *into*. `terrain`, `subsystem`,
  `shield` and `flare` are into-only (they are only ever hit), so they are not
  registered with the traverser at all (`add_to_collision_handler=False`).
  `ordnance` (bombs, rockets, missiles) hits what a laser hits plus `DECOY`,
  the flares' layer; nothing hits ordnance, and only ordnance hits flares, so
  two flares never collide.
  `ENVIRONMENT` is terrain's layer: planets and asteroids are the only
  colliders with it in their into mask (`TERRAIN_INTO`), and whatever has it in
  its from mask hits them. That is how a warping ship's hull hits terrain and
  nothing else (`WARPING_HULL_FROM`).
- **`owners_share_vehicle()`** spares a ship from colliding with its own
  bolted-on parts: two collision owners are the "same vehicle" if they're
  identical, one is `mounted_on` the other, or both share the same
  `mounted_on` host (siblings). Every handler that could fire on a
  ship-vs-its-own-subsystem pair checks it first.
- **`CollisionSystem`** owns the `CollisionTraverser` and two handlers:
  - a `CollisionHandlerEvent` with `-into-`/`-again-` patterns, used by every
    collider except sensors, with a handler method subscribed to each event
    name Panda3D emits;
  - a `CollisionHandlerQueue` for collision sensors (`sensor_queue`), read
    directly instead of going through events: see
    [Sensor contacts](#sensor-contacts-from-traversal-to-avoidance) below.

  `update_collisions()` (called once per frame from `FlightState`) runs the
  traverser, then hands each queued sensor contact to `sensor_into_obstacle`.
  The game logic lives in the handler methods:
  - **Munition hits** (`munition_into_destructible`, `munition_into_terrain`,
    `munition_into_shield`, shared by lasers and ordnance) apply damage, spend
    the munition (`on_impact()`), and trigger sparks and sound. A shield only blocks a
    munition fired from *outside* it — one fired from inside passes through —
    decided by whether the munition's launch point (`launch_position`, carried
    by lasers and ordnance) lies inside the bubble at the time of the hit
    (`Shield.contains`). Neither the hit's surface normal nor the munition's
    current position can tell: panda3d reports a munition lying wholly inside
    a bubble as a collision too, every frame, with an outward normal, and
    collision events are handled on the next frame, once the munition has
    moved on. The launch point does not move, and a shielded ship is slow next
    to a munition, so its bubble has barely moved since the launch.
    On terrain, the sparks follow its material at the hit point
    (`material_at`: `"water"` or a biome on a planet, `"rock"` or `"snow"`
    on an asteroid; terrain with a single material declares it,
    `material`); `_TERRAIN_SPARK_PRESET` maps water and snow to ice, and
    anything else to rock. Where the terrain moves (a turning asteroid,
    `velocity_at`), the sparks leave with its surface, and a crash's bounce
    and damage take the ship's speed relative to it.
  - **Flares** (`ordnance_into_flare`): ordnance hitting a flare of another
    team is spent, and so is the flare.
  - **Ship physical hits** (`ship-into-*` / `ship-again-*` events, against
    ships, terrain, turrets and subsystems) resolve an impulse collision
    tuned by `SOLID_COLLISION_ELASTICITY`, rather than Panda3D's collision
    forces, which are too stiff. In `ship_into_subsystem_pushback` the hit
    subsystem is rigid and never itself pushed: momentum is exchanged between
    the incoming ship and the subsystem's **parent ship** (split by mass),
    while the collision *damage* goes to the subsystem alone. A box subsystem
    (a hangar bay) works the same, its normal read from the box face; for a
    laser struck on some faces of a box panda3d reports a zero normal, which
    `munition_into_destructible` replaces with the face's (`_box_face_normal`).
    Collision damage is `COLLISION_DAMAGE_FACTOR` times the squared impact
    speed along the contact normal (`collision_damage`). The player's ship
    alone has it scaled by its `collision_damage_multiplier`
    [gameplay setting](global_architecture.md#gameplay_settingspy--difficulty),
    read once when the collision system is built: what the player rams takes
    the unscaled damage.
  - **`sensor_into_obstacle`** records the hit (normal + point) onto the
    sensor for `CollisionSensor.compute_repulsion` (see [docs/ai.md](ai.md))
    to consume later in the same frame.
- **`attach_collision_sphere` / `_tube` / `_box` / `_segment` / `_plane`** are the
  factory functions every actor uses to build a collider: they resolve the
  from/into masks for a collider type, attach the Panda3D collision solid,
  tag it with an `owner` python-tag (read back by every handler above), and
  register it with the traverser unless its type is into-only (with the
  sensor queue for sensors, the event handler otherwise).

### Sensor contacts: from traversal to avoidance

Sensor contacts don't go through Panda3D's event messenger: there are ~100
of them per frame, and routing each one through events cost more than the
avoidance itself. They are plain function calls instead.

**Setup.** `CollisionSensor.__init__` builds its three look-ahead spheres
with `attach_collision_sphere(..., collider_type="sensor")`, which registers
them with the traverser using `CollisionSystem.sensor_queue`.

**Each frame, inside `FlightState.update_game_world_task`:**

1. **Traversal.** `update_collisions()` runs `traverser.traverse(render)`,
   during which Panda3D clears `sensor_queue` and fills it with one
   `CollisionEntry` per contact of an *active* sensor sphere (other colliders
   still throw their events).
2. **Recording.** Right after, `update_collisions()` calls
   `sensor_into_obstacle(entry)` for each queued entry. The handler finds the
   sensor from the entry's `owner` tag, ignores contacts with the sensor's
   own vehicle (`owners_share_vehicle`), and calls
   `sensor.record_obstacle({normal, hit_point, range})`. The sensor keeps only
   the current frame's contacts: the first contact of a new frame starts a
   fresh list.
3. **Consumption.** Later in the same frame, a bot that thinks runs its
   navigator, whose `navigate_avoidance` calls
   `collision_sensor.compute_repulsion()` on the contacts recorded in step 2;
   contacts left from an earlier frame are discarded.
4. **Next frame's sensor state.** At the end of its update, the bot calls
   `sensor.set_active(...)` (`Bot._schedule_sensor`): the sensor is active only
   if the bot thinks next frame. An inactive sensor's spheres have an empty
   from-collide mask, so the next traversal skips them, saving the traversal
   cost for bots that won't read the contacts. If a frame comes later than
   expected and a bot is due to think while its sensor sat out that frame's
   traversal, the bot turns the sensor on and thinks one frame later, so it
   never thinks without fresh contacts. The player's sensor is never
   switched off.

This is also one frame fresher than events, which Panda3D's event-loop task
delivers at the start of the *next* frame.

## Levels

[`game/levels/`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/game/levels/) has one module per level
holding everything about it: tunable constants, its waves (`WaveSpec`
constants), a `build_<name>_upfront(game)` function for the black-screen
phase (create the player, pick a [scene](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/scenes/) and
build its heavy objects), and a mission body — the level's scripted events,
see [scenario_scripting.md](scenario_scripting.md).

| Level | File | Scene | Premise |
|-------|------|-------|---------|
| Mission 1: Rookies | [`mission1_level.py`](../../src/space_flight/game/levels/mission1_level.py) | `asteroids` | Tutorial: target-filter menu, follow a formation, then race it |
| Mission 2: Smugglers | [`mission2_level.py`](../../src/space_flight/game/levels/mission2_level.py) | `asteroids` | Patrol with a formation, scan passing transports, stop the gun-runner |
| Mission 3: Escort | [`mission3_level.py`](../../src/space_flight/game/levels/mission3_level.py) | `solar_system` | Escort a convoy past an enemy blockade |
| Dev | [`dev_level.py`](../../src/space_flight/game/levels/dev_level.py) | `lava_planet` | Sandbox for the latest feature under development |

`game/levels/__init__.py`'s `LEVELS` registry maps
a level name (`app.launch_context.level_key`) to a `LevelEntry(upfront, mission,
description)`; the level selection menu reads it too. `FlightState` calls
the level's upfront function in `enter()`; `_make_build_generator`
builds the rest of the scene (`scene.build_decomposed()`) during the
animation, loads the exterior models of every wave the level declares
(`_preload_wave_models`: the `WaveSpec` constants of the mission's module,
one model per build step), then creates the level's `Mission` and starts its
body. A model first loaded when its wave spawned stalled the game for a
second or two (the glTF importer's tangents).

## Mission scripting

[`game/scenario/`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/game/scenario/) runs a level's
mission body — a plain Python generator; see
[scenario_scripting.md](scenario_scripting.md) for how to write one.

- **`mission.py`** (`Mission`, `Trigger`): the per-level owner, kept on
  `game.mission`. Each frame, `update()` fires the due reactive rules
  (`Trigger`s registered with `on()`), then steps every running **job** — a
  generator advanced once per frame: the mission body, each wave's spawn,
  each scan, and anything `schedule()`d (distinct from the level-build
  generator in `FlightState`). It also provides the sequencing helpers
  (`wait`, `wait_until`), the clock-based conditions (`after`, `delay`,
  `sustained`), scanning (`scan`, implemented in `actors/scan.py`) and the
  actions (HUD text, subtitled speech — audio is a logging stub for now —
  player waypoints, ending the level).
- **`wave.py`** (`WaveSpec`, `WaveHandle`): a `WaveSpec` is a frozen
  dataclass describing a group of bots; a `WaveHandle` is its live side for
  one run. Spawning schedules a job creating one ship per frame (so a large
  wave never stalls a frame), optionally arranged into a `Formation` (see
  [docs/ai.md](ai.md)) — each ship taking the formation's next free slot, so
  a wave can `join` another's formation even mid-spawn. The handle records
  its members' pawn ids, reads their state live (`pawns`, `alive`,
  `all_destroyed`, `any_destroyed`) and mutates them (`set_targets`,
  `set_team`, `set_waypoints`, `follow`).
- **`conditions.py`**: zero-argument condition factories (`near`,
  `near_actor`, `reached_waypoint`, `damaged`), the `all_of`/`any_of`/`not_`
  combinators, and `pawns_of`, the single resolver turning a wave handle, a
  Player/Bot or a pawn into live pawns.

## `Record`

[`record.py`](../../src/space_flight/game/record.py)'s `Record` is a minimal
offline-analysis logger, enabled by the `RECORD_GAME` flag: `new_time` starts
a row keyed by the current game time, `record` adds a named value to the
current row, and `save` dumps the rows to a timestamped Parquet file under
`target/`. Used by `Player.record_state` (see [docs/actors.md](actors.md)) to
capture flight-dynamics traces for tuning, and by `Bot.record_state` for
bots of a `WaveSpec(record=True)` wave (their tactical decisions).

## Where things live

`FlightState` (`flight_state.py`) is the root object; its
`initialize_game_structure`/`exit` pair is the definitive list of what a
session owns: `GameTimeManager`/`IntervalManager`/`DelayedMethodManager`
(`time_keeping.py`), `FireSmokePool` and `SparkPool` (see [docs/fx.md](fx.md)),
`Destructibles` (see [docs/actors.md](actors.md)), `CollisionSystem`
(`collisions.py`), `Interactions` and `ThinkScheduler` (see
[docs/ai.md](ai.md)), `Integrator` (`integrator.py`), `Mission`
(`scenario/mission.py`) and, with `RECORD_GAME`, `Record` (`record.py`).
