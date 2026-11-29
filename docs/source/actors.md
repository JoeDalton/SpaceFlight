# Actors

Every controllable or destructible thing in the game — the player's fighter,
enemy bots, capital ships and their turrets, laser shots — is built from a
small set of composable base classes. This page is the guided tour; the
per-class API is in the [code reference](apidocs/index.rst). The
capital-ship family (turrets, shields, tractor beams, ...) is detailed in
[Major-ship subsystems](subsystems.md).

## Mental model

- A **Pawn** is anything that has a position, orientation and velocity and
  can be flown — a fighter or a capital ship (`Ship` subclasses `Pawn`). It
  is the physics/state half of an actor. A bot's controlled object is also
  called its pawn: for turrets and tractor beams that is a mounted
  `SubSystem` exposing the same attributes without inheriting `Pawn`.
- A **Bot** (or the **Player**) is the *controller*: it owns a pawn and,
  every frame, decides how to move it — either from AI (tactician →
  navigator → pilot) or from player input.
- A **Destructible** is anything with health that the central death handler
  tracks and can kill: bots, capital-ship subsystems and the shared shield.
  Ships take damage but are not destructibles: each is cleaned up by its
  owning bot/player as part of that owner's teardown.
- Rendering is kept separate from game logic: a `Ship` (state, physics,
  health) is paired with a `ShipModel` (the 3D model, purely presentation),
  the same split used for shields (`Shield`/`ShieldModel`) and tracking
  mounts (`TrackingMount`/`TurretModel`).

## `Pawn` — the base of anything flyable

[`pawn.py`](../../src/space_flight/actors/pawn.py) is the minimal shared state
of a controllable game element: an id, a team, a `parent` (its controller —
a `Bot` or the `Player`), the kinematic quantities every flying thing needs
(`position`, `speed`, `forward`/`right`/`up`), target-lock state read by the
auto-aim and AI, and the `mobility` / `shield_level` signals the AI reads to
size up a target. It carries no physics or rendering of its own.

## `Ship` — flight physics and state

[`ship.py`](../../src/space_flight/actors/ship.py) is a `Pawn` with a full
flight model. Its 10-variable state (position, orientation quaternion,
linear speed) is integrated by the game's central integrator; rotation rates
are directly-commanded inputs (player or AI), low-pass filtered to emulate
actuator delay. The integrated quaternion drifts off unit norm (badly after a
long time step), so `move_ship_physics` renormalizes it each frame: the physics
body axes are built from the raw quaternion while Panda3D normalizes the one it
renders, so a non-unit one would misalign the cockpit and camera from the
ship's forward axis. Two flight models are supported (`FLIGHT_MODEL`): `"space"`
(thrust only) and `"airplane"` (thrust, lift from angle of attack/side-slip,
and drag — viscous/wave plus lift-induced, the latter quadratic in the
(clipped) lift force).

Key responsibilities:
- **Per-ship-type configuration.** Mass, thrust, turn rates, drag/lift
  coefficients, `lift_inefficiency` (= 1/(π·AR·e), from wing aspect ratio and
  Oswald efficiency) and health come from that ship type's
  [`configuration.yaml`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/datafiles/models/ships/).
- **Throttle-dependent turn rate.** The commanded rates are scaled by
  `turn_rate_scale(throttle)`: a parabola from 50% of the max rates at idle,
  through 100% at 60% throttle (the fitted peak sits at about 56% throttle
  and is clipped to 100%), to 70% at full thrust, then a linear drop to
  10% at max boost (`THROTTLE_BOOST_VALUE`).
- **External forces**, accumulated separately from thrust/drag/lift:
  `impact_force_n` (each hit's force is removed after
  `DAMAGE_FORCE_APPLICATION_DURATION_S`, 0.1 s) and `external_force_n` (e.g.
  a tractor beam's pull, added via `apply_external_force` every frame it
  should act and zeroed by `compute_derivatives`).
- **Warp flight model.** While `warp_target_speed_mps` is set (by a
  [`WarpDrive`](#warpdrive--the-players-local-warp)), `compute_derivatives`
  drops thrust, lift and drag. The velocity relaxes towards that speed
  along the nose, with time constant `WARP_RELAX_TIME_S`, stretched to 1.5
  frames at low frame rates to keep the integrator stable. Impacts and
  external forces still apply, and the state is integrated as usual.
  `_sanitize_state` no longer snaps the speed back to the top speed meanwhile.
- **Damage is ship-type dependent.** `apply_damage` and `ship_handle_health`
  are `NotImplementedError` stubs overridden by each concrete ship type. A hit
  (`take_hit`) carries its [damage type](#damage-types-physical-and-ion); only
  a physical one jolts the ship.
- **Offline engines.** `engines_online()` (always True, but a fighter's
  engines die on an empty engine gauge) gates the brakes and the rotation:
  with its engines offline a ship cannot brake, and keeps its current
  rotation rates whatever the commands — it drifts, spinning as it was.
- Owns its engine sound (interior loop for the player's cockpit, 3D-attached
  exterior loop for everyone else; none if its config has none) and its
  `ShipModel`. While the engines are offline the loop is slowed down and
  muffled (`_on_engines_online_changed`, the place to swap in a dedicated
  sound). Through a hyperspace jump, `roar_engine_sound(True)` runs the loop
  at full thrust (`JUMP_ENGINE_SOUND_THROTTLE`) whatever the throttle, and
  starts it at once if it is not playing yet: the loading screen's jump plays
  before the game runs.
- **Configuration.** Read from `models/ships/<ship_type>/configuration.yaml`
  (`load_ship_configuration`), unless given through the `conf` argument (as
  ordnance does).
- **Hooks for pawns that fly like ships but are not quite ships** (ordnance):
  `_compute_max_speed_mps`, `_build_model`,
  `_build_damage_fx`, `_turn_rate_scale`, and `_compute_attitude_derivative`
  (the orientation derivative and body axes, shared by `compute_derivatives`).

`Ship` has two concrete subclasses:

| Class | File | Role |
|-------|------|------|
| `Fighter` | [`fighter.py`](../../src/space_flight/actors/fighter.py) | Quick, manoeuvrable — forward cannons, auto-aim, its own regenerating shield |
| `MajorShip` | [`major_ship/major_ship.py`](../../src/space_flight/actors/major_ship/major_ship.py) | Slow, heavy — built from mounted subsystems instead of built-in weapons. Base of the two below; the ship config's `ship_class` picks one |
| `EscortShip` | [`major_ship/escort_ship.py`](../../src/space_flight/actors/major_ship/escort_ship.py) | Manoeuvrable major ship (transport, frigate, corvette), with the full AI stack |
| `CapitalShip` | [`major_ship/capital_ship.py`](../../src/space_flight/actors/major_ship/capital_ship.py) | Scripted star destroyer: no tactician, no collision avoidance, always patrols |

### `Fighter`

Adds a self-contained regenerating shield (physical damage drains the shield
before health), a `LaserCannon`, `AutoAim` for target leading, and one
`OrdnanceLauncher` per ordnance entry of its [loadout](#loadouts) (its
config's default, unless one is given to the constructor). Its collision
sphere is sized from `hit_box_radius_m` in its config.

Ion damage (see [damage types](#damage-types-physical-and-ion)) never touches
health: `ION_DAMAGE_FACTOR` times the hit's damage is split equally between
the gauges that are not empty yet — the shield (in hit points), the engines
and the lasers (in energy units, see below). A gauge holding less than its
share just empties.

Its guns are tuned by the [gameplay settings](global_architecture.md#gameplay_settingspy--difficulty)
of its side — the player's for the fighter with the cockpit (`is_cockpit`),
the bots' otherwise: the auto-aim, the cannon's shot deviation, and the
damage multiplier of the cannon and every launcher.

Ordnance is used the same way by the player and the AI, through the
*selected secondary* weapon (`selected_secondary`, a bomb, rocket or missile
launcher): `cycle_secondary` selects the next one in loadout order, looping
over `secondary_cycle()` — spent ones included, they just launch nothing — and
`fire_secondary` launches it, then moves on to the next one with stock left
once it is spent. Selecting another launcher (by cycling or after a spent one)
restarts its reload (`Weapon.restart_reload`). A missile is guided to the
current target only while its launcher's lock holds (`is_missile_locked`, see
[`TargetLock`](ai.md#targetlock)): only the armed missile — selected, with
stock left — works on its lock, the others drop theirs.
Bots select the launcher their tactician chose with `select_secondary`.
Flares have their own trigger, `drop_flare`, from the loadout's flare launcher
(`flare_launcher`): a flare dropped is offered to every missile homing on the
ship (`incoming_missiles`), which it may decoy.

#### Energy management

Each fighter owns an `EnergySystem`
([`energy.py`](../../src/space_flight/actors/energy.py)) feeding three gauges:

| Gauge | Spent by | Bonus over half full |
|-------|----------|----------------------|
| Engines (`energy.engines`, 0–1) | boost, hard manoeuvres (pitch/yaw command above 90% of the current max rate), ion hits | more thrust and turn rate |
| Lasers (`energy.lasers`, 0–1) | each bolt (no firing below one bolt's cost), ion hits | more bolt damage |
| Shields (the fighter's `shield`) | hits | none (it is the shield strength) |

Bonuses ramp linearly from a half-full gauge to a full one. An empty engine
gauge kills the engines (`is_engine_dead`): no thrust, and
[offline engines](#ship--flight-physics-and-state) neither brake nor change
the rotation, until the gauge refills to `ENGINE_RESTART_LEVEL`; boost stays
locked out until `BOOST_REENABLE_ENGINE_LEVEL`. Dead engines spend nothing, so
they always come back. Meanwhile the fighter is *disabled*: it crackles with
ion sparks (not the player's, seen from its cockpit), and the HUD's engine
gauge reads `OFFLINE`.

The power plant refills the gauges at each system's share of its output. With
balanced power (the default, and the only mode bots use for now) the share is
1/3 each, or 1/2 each on ships without shields. The pilot can redirect most of
it to one system (75/7/7, or 80/10 without shields), at a loss of efficiency.
A balanced fighter regenerates its shield at its configured
`shield_regen_rate`; any hit holds regeneration off for `SHIELD_REGEN_DELAY_S`.

Each fighter's configuration sizes its engine and laser gauges and sets their
rates and costs in its `energy` block, in energy units (the scale of damage,
which ion hits drain them by):

```yaml
energy:
  engine_capacity: 400.0  # energy held by a full gauge
  laser_capacity: 400.0
  engine_regen_rate: 60.0  # per second, at full plant power
  laser_regen_rate: 60.0
  boost_drain_rate: 48.0  # per second
  hard_maneuver_drain_rate: 32.0
  laser_shot_cost: 8.0  # per bolt
```

The gauges themselves stay fractions of their capacity. The other tuning
values (shares, bonuses, thresholds) are module-level constants in
`energy.py`.

### `MajorShip` (`EscortShip`, `CapitalShip`)

Has **no built-in weapons or shield of its own**; it assembles itself from
the `sub_systems` declared in its config:
- **Shield generators**, owned directly, feeding a single shared `Shield`
  (no generators means no shield; see [subsystems.md](subsystems.md)).
- **Targeting systems**, likewise owned directly.
- **Hangars** (`_build_hangars`), owned directly, launching fighter bots on
  request (see [subsystems.md](subsystems.md#hangar)).
- **Turrets and tractor beams**, spawned as their own `Bot`s
  (`_spawn_mounted_bots`) whose pawn is mounted on this ship. They die on
  their own once the ship dies (`mounted_on.is_dead`), so
  `MajorShip.clean()` only drops its references to them.

The config's `ship_class` picks the subclass (`make_major_ship`): an
`EscortShip` (`escort`, the default) or a `CapitalShip` (`capital`). The two
differ only in how their bot flies them, which each declares: its
`personality`, whether it `has_tactician`, and whether its navigator does
`collision_avoidance`.

Physical damage goes straight to hull health; ion damage cannot harm the hull.
The shared shield, if any, absorbs hits separately via the collision system
(ion hits drain it `ION_DAMAGE_FACTOR` times harder), and ion hits disable the
subsystems for a while (see [subsystems.md](subsystems.md#ion-hits-disabling-subsystems)).

## `ShipModel` — the presentation half

[`ship_model.py`](../../src/space_flight/actors/ship_model.py) loads the 3D
model (cockpit or exterior) for a given `ship_type`, with a per-type
offset/orientation/scale, and parents it to the ship node. It knows nothing
about physics or health: `Ship` moves that node each frame.

## Weapons and munitions

[`weapons/__init__.py`](../../src/space_flight/weapons/__init__.py) holds the
damage types and two base classes the concrete weapons share:

- **`Weapon`** — the emitter (`parent`/`parent_node`), a reload gate
  (`fire_delay` + `_ready_to_fire`, an atomic check-and-consume so a weapon
  cannot fire faster than its rate; `restart_reload` starts a full reload), and
  the munition-spawn call, which scales each munition's damage by the weapon's
  `damage_multiplier` (a gameplay setting, fixed when the weapon is built).
  Subclasses define the trigger itself.
- **`Munition`** — the whole projectile lifecycle of a laser shot: identity,
  damage, emitter, world velocity, a straight-line coast for its lifetime,
  registration in `game.game_objects`, and a timed self-clean. It exposes the
  interface the collision handlers read (`origin_ship`/`origin_ship_id`/
  `power`/`damage_type`/`speed`, `on_impact()`/`impact_position()`), which
  ordnance exposes too. Subclasses fill in only `_build_visual` and `_attach_collider`, plus an
  optional `_clean_extra`.

**`LaserCannon` / `LaserShot`**
([`weapons/laser_cannon.py`](../../src/space_flight/weapons/laser_cannon.py))
fires a ship's configured cannon positions in round-robin, rate-limited by
`laser_fire_rate`. Each shot goes along the parent's `AutoAim` direction
(`compute_shot_direction`) if it has one, otherwise along its forward vector.
That direction is then deviated at random within the cannon's
`deviation_cone_deg` (a gameplay setting, 0 for exact shots), and the parent's
velocity is added last, so the deviation turns only the bolt's own velocity.
Every laser shot deviates, auto-aimed or not, fighter or turret. A cannon
fires bolts of its `damage_type` (a fighter's loadout's `lasers`): ion
cannons fire ion-blue bolts (`ION_LASER_COLOR`) whatever the ship's
`laser_color`. Each `LaserShot` renders as an analytic capsule impostor (see
[shaders.md](shaders.md)), with a collision segment long enough to bridge
one frame's travel and an optional point light behind the global
`EMIT_LASER_LIGHT` toggle.

### Ordnance: bombs, rockets, missiles, flares

All four share the same code; they differ only by their configuration,
[`datafiles/models/ordnance/<name>/configuration.yaml`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/datafiles/models/ordnance/):
`type` (`bomb`/`rocket`/`missile`/`flare`), `life_time_s`, `damage` and
`damage_type` (`physical` or `ion`: `ion_missile`, `ion_torpedo` and
`ion_bomb` are the blue ion versions of the concussion missile, proton
torpedo and proton bomb), `reload_s`, the launch
(`launch_direction` — `forward`, `down` or `backward` — `speed_mps` relative to
the launching ship, `launch_offset_m`, added along the launch direction to the ship's `ordnance_launcher_position`), the placeholder look and collision
(`visual_radius_m`, `collision_radius_m`, RGBA `color`), for missiles and
rockets the targets they are fired at (`target_mobility`: `agile` or `slow`,
see [the AI's weapon choice](ai.md)) and, for missiles, the turn rates, the
target lock (`lock_delay_s`, `lock_cone_angle_deg`) and how flares decoy them
(`decoy_range_m`, `decoy_cone_angle_deg`, `decoy_chance`).

- **`OrdnanceLauncher`**
  ([`weapons/ordnance_launcher.py`](../../src/space_flight/weapons/ordnance_launcher.py))
  holds a private copy of its ordnance's configuration — its `damage` scaled by
  the launcher's damage multiplier, which the launched ordnance reads — a
  limited `stock` and a reload gate, and is the single source of the
  launch properties: `initial_velocity()` is the ship's velocity plus
  `speed_mps` along the launch direction — read by the bomb-run release solver
  as well. `launch(target_id)` spends one unit only on an actual launch
  (returning the ordnance's controller, None otherwise), and only a missile
  locked on the target (`is_locked`, its `target_lock`) keeps it.
- **Bomb aim assist.** `OrdnanceLauncher.aimed_direction(target_id)` aims a
  **bomb** at its target's lead position, within a cone around its launch
  direction (straight down by default) of at most the `bomb_assist_angle_deg`
  [gameplay setting](global_architecture.md#gameplay_settingspy--difficulty)
  (0 = off). It shares the lead and the cone with the laser cannons' auto-aim
  ([`ai/aim_assist.py`](../../src/space_flight/ai/aim_assist.py), see
  [docs/ai.md](ai.md#autoaim)). Rockets, missiles and flares, and bombs with no
  target, go along their launch direction. `is_target_in_assist_cone` tells
  whether the target is within the cone, for the HUD's cue.
- **`Ordnance`** ([`actors/ordnance.py`](../../src/space_flight/actors/ordnance.py))
  is a `Ship` flying at a constant speed: its velocity is frozen in its body
  axes (no engine, no aerodynamics), so it flies straight unless it turns —
  which only a guided missile does, its velocity turning with it. Its pilot's
  rates still go through `Ship.set_inputs`. Toward the collision handlers it is
  a munition (`origin_ship`, `power`, `on_impact()`...). Its look is a
  coloured sphere (`build_ordnance_sphere`).
- **`OrdnanceController`** (same file) flies it for its life, then removes
  it — at once on impact too, silently (no explosion, no smoke), through the
  `Destructible` death handling. It is not a `Bot`: a missile has no tactician
  (it always engages the target its launcher gave it), and ordnance is not
  registered in `Interactions` (not targetable, and kept off its 64 slots).
  A missile with a target is steered by a
  [`MissileNavigator`](../../src/space_flight/ai/missile/missile_navigator.py)
  (constant-angle pursuit) and a `FighterPilot`
  (`Personality.MISSILE_DEFAULT`); everything else — and a missile whose target
  is lost — flies straight on. While it homes, a missile keeps its target's
  "missile incoming" message up to date (see
  [guided missiles](ai.md#guided-missiles-a-navigator-and-a-pilot-no-tactician)).

Flares are decoys. A flare just dropped is offered to each missile homing on
the ship (`OrdnanceController.offer_decoy`): within the missile's
`decoy_range_m` and `decoy_cone_angle_deg` of its nose, it lures the missile
with probability `decoy_chance`. A lured missile withdraws its target's
warning and homes on the flare, then flies straight on once the flare is
spent. Flares also stop other ordnance hitting them (both are spent), never
each other, and never their own team's ordnance (see [Game](game.md)).

### Damage types: physical and ion

Every hit carries a damage type (`PHYSICAL` or `ION`, from the munition's
`damage_type`), passed by the collision handlers to `take_hit` and on to
`apply_damage`. Ion weapons never harm health or hulls; they drain shields
and energy instead, `ION_DAMAGE_FACTOR` times harder than their damage:

| Target | Ion hit |
|--------|---------|
| Fighter | split between its non-empty shield, engine and laser gauges |
| Capital ship shield bubble | drained |
| Capital ship hull | nothing |
| Subsystem | loaded up, then disabled for a while ([subsystems.md](subsystems.md#ion-hits-disabling-subsystems)) |
| Ordnance | nothing |

`is_ion_vulnerable(target)` tells whether an ion hit would still do
something (the AI uses it, see [ai.md](ai.md)). Ion hits throw electric blue
sparks (`spark_fx.ION`), never the occasional small explosion. The ion
tuning values (`ION_DAMAGE_FACTOR`, and the subsystem ones) are globals of
`weapons/__init__.py`.

### Loadouts

A fighter's weapons are a `Loadout`
([`weapons/loadout.py`](../../src/space_flight/weapons/loadout.py)): the
damage type of its cannons (`lasers`) and its ordnance stocks, in secondary
cycling order. Its configuration holds the default:

```yaml
loadout:
  lasers: physical  # or ion
  ordnance:
    proton_torpedo: 4
    concussion_missile: 4
    flare: 10
```

A level can arm a fighter otherwise, from its default
(`default_loadout(ship_type)`) through `dataclasses.replace` and
`with_ordnance` (which replaces a stock in place, adds new ordnance last, and
removes it for a 0 stock):

```python
ion_x_wing = replace(default_loadout("x-wing"), lasers=ION).with_ordnance(
    proton_torpedo=0, ion_torpedo=4
)
```

and hands it to `Player(loadout=...)`, `spawn_bot(loadout=...)`,
`WaveSpec(loadouts={"x-wing": ion_x_wing})` (by ship model, so mixed waves
work), `Mission.launch(..., loadout=...)` or `Hangar.launch(..., loadout=...)`.
The dev level has an example (`ION_A_WING`).

## `Destructible` and `Destructibles` — central death handling

[`destructibles.py`](../../src/space_flight/actors/destructibles.py) is the
generic "has health, dies, gets cleaned up" contract, independent of the
`Pawn`/`Ship` hierarchy:

- **`Destructible`** registers itself with the game's single
  `Destructibles` tracker on construction. Subclasses implement
  `get_health`, `play_death` and `clean`.
- Death is a **timed phase**. Each object composes a `DyingPhase` (see
  below) and exposes overridable hooks:
  - `begin_death()` — entered once when `get_health()` first hits zero: kick
    off the death animation (spin, cut engines, smoke, drop out of
    targeting, ...).
  - `update_death()` — polled each frame while dying; returns `True` once the
    phase has lasted `death_duration_s` (default `0`: reaped the same frame).
  - `finish_death()` — the terminal effect, defaulting to `play_death`.
- **`Destructibles`** runs once per frame: it moves objects whose health has
  reached zero into a *dying* list (calling `begin_death`), advances every
  dying object (`update_death`), and only when one reports finished does it
  fire `finish_death`, clear its tasks and clean it up. So a killed ship can
  spin out of control for a few seconds — still collidable — before it
  explodes and is removed. Objects already cleaned out-of-band (e.g. a turret
  pawn whose `Bot` cleaned it first) are skipped.
- An object can also leave **without a death**: `Destructibles.depart(obj)`
  takes it out of the living at once and tears it down (tasks cleared, then
  `clean`, with no `finish_death` and no kill) at the start of the next
  frame's pass, so none of its tasks still due this frame runs on a cleaned
  object. `Bot.depart()` uses it for a ship jumping out to hyperspace (see
  [scenario scripting](scenario_scripting.md#hyperspace)), with everything
  mounted on it, and records the pawn's id in `game.departed_ids`.

The dying-phase *timer* is **`DyingPhase`** in
[`utils/state_machine.py`](../../src/space_flight/utils/state_machine.py):
an is-dying flag plus an injected, pause-aware clock, exposing `begin()` /
`elapsed_s()` / `finished(duration_s)`. It carries no policy, so both
`Destructible` and the non-Destructible `Player` compose it. The spin-out
itself lives on `Ship` (`begin_tumble` / `tumble_step`, a √time-ramped
body-rate about a random axis) and its smoke/fire trail in
[`DamageFX`](fx.md). A mounted `SubSystem` cannot tumble: a standalone one
(shield generator, targeting system — its `parent` is the ship it's
`mounted_on`) smokes for `SUBSYSTEM_DEATH_SMOKE_DURATION_S` (0.6 s) before
exploding, while a bot-controlled mount (turret, tractor beam) explodes
immediately.

## `Bot` — the AI controller

[`bot.py`](../../src/space_flight/actors/bot.py) is a `Destructible` that owns
a pawn and drives it via the tactician → navigator → pilot pipeline (see
[AI](ai.md)). The pawn moves every frame, but the bot only *thinks* a few
times a second, on a frame balanced against the other bots (see
[When a bot thinks](ai.md#when-a-bot-thinks)). `bot_type` selects both the
pawn class and the matching AI trio:

| `bot_type` | Pawn | AI trio |
|------------|------|---------|
| `"fighter"` | `Fighter` | `FighterTactician` / `FighterNavigator` / `FighterPilot` |
| `"major_ship"`, config `ship_class: escort` | `EscortShip` | `MajorShipTactician` / `MajorShipNavigator` / `MajorShipPilot` |
| `"major_ship"`, config `ship_class: capital` | `CapitalShip` | No tactician (always patrols) / `PatrolNavigator` (no collision avoidance) / `MajorShipPilot` with `Personality.CAPITAL_SHIP_DEFAULT` |
| `"turret"` | `Turret` (subsystem, mounted via `parent_object`) | `TrackingMountTactician` / `...Navigator` / `...Pilot` |
| `"tractor_beam"` | `TractorBeamProjector` (subsystem) | Same tracking-mount trio, with `Personality.TRACTOR_BEAM_DEFAULT` |

A turret or tractor-beam pawn is a subsystem *mounted on* another ship
(`parent_object`) that has already registered itself with the interaction
system, so `Bot` skips the duplicate registration.

`move_bot_task` differs by `bot_type` only in the navigator/pilot I/O: for
ships, a direction plus desired speed becomes `throttle`/yaw/pitch/roll (with
the navigator's optional up-reference and speed floor); for tracking mounts, a direction
becomes just yaw/pitch, and the navigator runs every frame (only the pilot
waits for a think). While the bot is dying it skips the AI entirely and
drives the pawn's tumble instead.

A ship bot can also escort its leader through a local warp (driven by
[`WarpEscort`](#warpescort--wingmen-following-the-players-warp)):
- `begin_warp_alignment(leader)` flies it along the leader's heading at its
  speed, weapons cold (no tactician, navigator nor triggers);
  `cancel_warp_alignment()` sends it back to the fight.
- `jump_to_warp()` plays the jump-out transit, then *parks* the ship: hidden,
  held at the jump point (`hold_step`), its colliders still muted and
  `in_hyperspace`. Unlike `jump_out`, it does not `depart`: it stays alive, in
  its wave, formation and the interactions.
- `arrive_from_warp(position, orientation, velocity, delay_s)` moves it to a
  new pose and plays the usual drop-in (`begin_hyperspace_arrival`).
- `can_escort_warp` tells whether it can: a live fighter or major ship, not
  leaving the level nor already escorting. `jump_out` on a parked ship
  departs at once.

## `Player` — the human-controlled equivalent of a `Bot`

[`player.py`](../../src/space_flight/actors/player.py) plays the same role as
`Bot` for the user's own ship (always a `Fighter`, with a cockpit model), plus
everything specific to being watched by a human:

- **Camera rig.** A jolt/pivot node hierarchy anchors the camera to the
  ship, driven by a damped spring model (`compute_head_acceleration` /
  `compute_head_position`) so the head reacts to acceleration, impacts and
  roll rate, plus the player's free-look input. While the ship is in the warp
  flight model, only impacts move the head: warp accelerations would throw it
  out of the cockpit.
- **Warp.** The player owns a [`WarpDrive`](#warpdrive--the-players-local-warp),
  fed the warp key's state every frame before the ship moves.
  `flight_commands` applies its cruise throttle and turn-rate cap. A
  [`WarpEscort`](#warpescort--wingmen-following-the-players-warp), fed the
  drive's state right after, brings the player's wingmen along.
- **Targeting.** `open_radial_target_menu` pushes a `RadialMenuState` over
  `TARGET_FILTERS` (All, Enemies, Capital ships, Subsystems, Turrets,
  Fighters, Waypoints, plus an empty slot); the chosen label becomes
  `target_filter` (empty slot or no selection means All). `loop_target(±1)`
  (cycle) and `point_target` (best nearby, forward target) both build
  `target_mask` over `interactions.live_actors` via `update_target_mask`:
  "All" excludes waypoint markers, "Enemies" uses the player's `interact`
  row, "Turrets" matches `isinstance(actor, Turret)`, and the other filters
  match the actor's `category`. Turrets have `category="sub_system"`, so they
  show under both Subsystems and Turrets; an unknown filter matches nothing.
- **Optional AI passenger.** `has_ai=True` gives the player the same
  fighter trio a `Bot` uses, letting the ship fly itself (all current levels
  pass `has_ai=False`).
- **State recording** for offline analysis (`record_state`), gated by the
  `RECORD_GAME` flag.

`Player` is not a `Destructible`: the player's death ends the level rather
than being cleaned up mid-session. It still plays the same spin-out: it
composes a `DyingPhase` and, while dying, hands control (camera included) to
the pawn's tumble until `death_spin_finished()`, when `FlightState` shows the
level-end screen.

## `WarpDrive` — the player's local warp

[`warp_drive.py`](../../src/space_flight/actors/warp_drive.py) jumps the
player's ship across inter-planetary distances while the warp key is held. See
[mission scripting](scenario_scripting.md#player-warp) for the rules as a level
designer sees them.

- **States.** `IDLE → CHARGING → INSIDE → EXITING → IDLE`, timed on game time,
  so pausing freezes them. Each plays a phase of the shared
  [hyperspace overlay](fx.md#hyperspace_overlaypy-the-hyperspace-jump-effect)
  with its see-through `WARP_LOOK`. The tunnel starts fading in one
  `WARP_FADE_DURATION_S` before the charge ends, so it is fully there as the
  ship jumps; the into streaks fly off just before the end.
- **Physics keeps running.** From `INSIDE`, the ship is in the warp flight
  model, pulled to `warp_speed_at_altitude` (in
  [`scenes.py`](../../src/space_flight/scenes/scenes.py)). That speed is
  proportional to the altitude above the nearest body, or fixed in a scene
  without bodies.
  - The approach to a body is overdamped while
    `WARP_SPEED_PER_ALTITUDE · WARP_RELAX_TIME_S < 0.25`.
  - The speed is capped at `WARP_MAX_SPEED_MPS`: a ship that misses a body
    would otherwise speed up without bound until its position overflowed.
  - Below `WARP_AUTO_EXIT_ALTITUDE_M`, the drive drops out on its own.
  - `EXITING` slows the ship to its cruise speed before handing it back to
    the normal flight model.
- **Exposure.** While `INSIDE` and `EXITING`, the ship is `in_hyperspace`, so
  interactions, targeting and missiles ignore it. Every collider is muted
  (`mute_colliders`, shared with the bots' transit) except the hull, which
  hits terrain only (`WARPING_HULL_FROM`, see
  [collision layers](game.md#collisionsystem--layers-routing-and-physical-response)).
  Only the cockpit is heard (`SFX.mute_exterior`, see
  [sound effects](fx.md#sfxpy--3d-sound-effects)).
- **Sound.** The charge starts the shared
  [jump sound](fx.md#hyperspace_soundpy-the-hyperspace-jump-sounds); an abort
  cross-fades it into the abort sound. The engine roars at full thrust from the
  charge until the ship is back in normal flight (or the jump is aborted or
  stopped). The loading screen does the same: `FlightState` roars the engine
  from the start of the level's jump until its reveal.
- **Refusals.** A press too close to a body sets `refused_at_s`, which blinks
  the HUD's engine gauge `WARP_REFUSED_BLINKS` times.

## `WarpEscort` — wingmen following the player's warp

[`warp_escort.py`](../../src/space_flight/actors/warp_escort.py) watches the
`WarpDrive`'s state changes, so the drive knows nothing of bots. Only the
wingmen of a formation the player leads (`formation.ship_ids[0]` is the
player's pawn) escort; no extra bookkeeping of live ships is needed, as dead
ships already leave their formation.

| Drive change | Escorts |
|---|---|
| `IDLE → CHARGING` | the live wingmen able to escort (`can_escort_warp`) are taken, with their slot index, and `begin_warp_alignment` |
| `CHARGING → IDLE` (abort) | `cancel_warp_alignment`, released |
| `→ INSIDE` | `jump_to_warp` |
| `INSIDE`/`EXITING → IDLE` | `arrive_from_warp` on their current slot around the player (reckoned as the formation navigator does), scattered by up to `WARP_ESCORT_SLOT_JITTER × formation.scale_m` per axis, at the player's orientation and velocity, staggered by up to `ARRIVAL_STAGGER_S` |

`Player.begin_death` calls `player_lost()`: wingmen still aligning are
released, those in hyperspace stay there.

## `Trihedron`

[`trihedron.py`](../../src/space_flight/actors/trihedron.py) is a debug
helper that attaches a scaled coordinate-axis gizmo to a node, always drawn
on top. Not part of the gameplay hierarchy.

## Where things live

`Pawn`, `Ship`/`ShipModel`, `Fighter`, `Bot`, `Player` and `Destructible(s)`
live under
[`src/space_flight/actors/`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/actors/) (beside
`scan.py`, the mission scan state, see [Game](game.md));
`Weapon`/`Munition` and the damage types, `LaserCannon`/`LaserShot`,
`OrdnanceLauncher` and `Loadout` under
[`src/space_flight/weapons/`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/weapons/) (the
`Ordnance` pawn and its controller in `actors/ordnance.py`);
`CapitalShip` and everything it is built from under
[`actors/major_ship/`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/actors/major_ship/) (see
[Major-ship subsystems](subsystems.md)).
