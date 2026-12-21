# Global architecture

`global_architecture` is the application shell: the root Panda3D app, its
stack-based state machine, and the app-lifetime services (assets, graphics
and gameplay settings) that outlive any single game session — as opposed to
[`game/`](game.md), which is scoped to one `FlightState` session. Everything
here lives in
[`src/space_flight/global_architecture/`](https://github.com/JoeDalton/SpaceFlight/tree/main/src/space_flight/global_architecture/);
the per-class API is in the [code reference](apidocs/index.rst).

## Mental model

- **`SpaceFlightSimulator`** is the single root `ShowBase`: it builds every
  app-lifetime subsystem once and pushes the first state.
- **`StateManager`** runs a stack of `BaseState`s (splash, menus, loading,
  flight, pause...). Only the top is fully active; the app navigates by
  pushing and popping, not by direct transitions.
- **`AssetManager`** caches expensive resources (models, textures, sounds)
  app-wide by path.
- **`GraphicsSettings`** / **`GraphicsManager`** own *how* the scene is
  rendered (window mode; the render scale and anti-aliasing are the world's
  settings); `game/` owns *what* is
  rendered.
- **`GameplaySettings`** owns the difficulty: a preset, or custom values for
  auto-aim, shot deviation and damage, read when a level is built.

## `simulator.py` — the app root and its state machine

[`simulator.py`](../../src/space_flight/global_architecture/simulator.py) has
two classes:

- **`StateManager`**: `push()` instantiates and enters a state, pausing the
  current top first unless the new state declares `PAUSES_BELOW = False`;
  `pop()` exits the top and resumes the new top; `replace()` is pop-then-push;
  `clear()` exits everything below the top and keeps only the top (used to
  return to the main menu from deep in a level). Every concrete state class is
  a class attribute (`GAME_STATE`, `HYPERSPACE_LOADING_STATE`, the menu
  states...), so modules reference `StateManager.GAME_STATE` instead of
  importing state modules that push each other — avoiding import cycles.
- **`SpaceFlightSimulator`** builds, in order, `GraphicsSettings` →
  `GameplaySettings` → `GraphicsManager` → `StateManager` → `InputContextStack` and input reader
  (see [`ui/input_context.py`](../../src/space_flight/ui/input_context.py)) →
  `AssetManager` → `MenuModels` → `SFX` (see [docs/fx.md](fx.md)), then pushes
  `SplashState`. Before the splash, it acquires an `IdleInhibitor` (see
  below), released at exit. `input_task` (task sort `-100`, before other tasks) polls the
  reader and dispatches through the context stack every frame, whatever state
  is active. With `headless=True` there is no input reader, no `input_task`,
  no idle inhibitor and no splash: the stack stays empty for
  [`headless/harness.py`](../../src/space_flight/headless/harness.py) to push
  a headless `FlightState` itself. With `interactive=False` the app renders
  as usual (a window or an offscreen buffer) but has no input reader, no idle
  inhibitor and no splash either: scripted runs such as
  [`scripts/bench_mission3.py`](../../scripts/bench_mission3.py) push a
  drawn `FlightState` themselves (see [performance.md](performance.md)).

Two module-level `loadPrcFileData` calls configure Panda3D: one silences
ffmpeg (`notify-level-ffmpeg error`), the other disables the on-disk model
cache (`model-cache-dir`), and with it the compiled-shader cache, because it
was implicated in glTF models failing to load on some systems.

## `idle_inhibitor.py` — keeping the screen saver off

Panda3D never asks the desktop to hold off the screen saver, and gamepads and
flight sticks are read straight from the OS input layer, which the desktop's
idle timer does not count as activity: flying with a stick alone would blank
the screen after the idle delay.
[`idle_inhibitor.py`](../../src/space_flight/global_architecture/idle_inhibitor.py)'s
`IdleInhibitor` holds an inhibition between `acquire()` and `release()`:

- **Linux**: `org.freedesktop.ScreenSaver.Inhibit` on the D-Bus session bus,
  through [jeepney](https://jeepney.readthedocs.io/) (a Linux-only
  dependency). The desktop drops it when the connection closes, so a crash
  cannot leave it stuck. Check it with `gnome-session-inhibit --list` while
  the game runs.
- **Windows**: `SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED)`.
- **macOS**: a `caffeinate -d -w <pid>` child process, which also exits on its
  own when the game does.

Both methods are idempotent and never raise: a failure is logged as a warning
and the game runs without the inhibition.

## `base_state.py` — the state contract

[`base_state.py`](../../src/space_flight/global_architecture/base_state.py)'s
`BaseState`: `enter()` (build UI, start tasks) and `exit()` (tear them down)
are abstract; `pause()`/`resume()` default to no-ops. `PAUSES_BELOW` (default
`True`) is `False` only for overlays that must let the state below keep
ticking: the hyperspace loading screen, which builds the level underneath it
(see [docs/game.md](game.md)), and the radial target-filter menu (see
[docs/menus.md](menus.md)). `force_render()` renders two frames synchronously;
most states call it at the end of `exit()` so the outgoing scene doesn't hang
on screen while the next state's heavy assets load.

## `asset_manager.py` and `asset_pools.py` — caching by path

[`asset_manager.py`](../../src/space_flight/global_architecture/asset_manager.py)'s
`AssetManager.get_asset()` returns the cached asset for a path, loading it on
first request, so every caller shares one instance. `COMMON_ASSETS_TO_LOAD`
is preloaded at boot whatever the level (its inline comments say why some
heavy assets, like capital ship glTFs, their turret and the cloud atlas, are
on it: to avoid mid-level load stalls); `load_game_assets`/`load_assets_task` load it one
asset per frame during the splash screen, updating its progress bar.

`COMMON_ASSETS_TO_LOAD` is a dict keyed by path (the cache's key). Each entry
gives the asset's `"type"` (`"model"`, `"texture"`, `"sound"` or
`"3d_sound"`), a `"pattern"` for a directory (default `""`) and, for a model,
`"flatten"` (default `True`):
- **Flattened models.** `load_single_asset(..., flatten=True)` runs
  `flatten_strong()` on a model once it is loaded: node transforms are baked
  into the vertices and geoms sharing a state are merged (a cr-90 goes from
  57 geoms to 14). A ship is drawn in several passes every frame, so that is
  far fewer draw calls (see [performance.md](performance.md)).
- **Models whose nodes are used** must say `"flatten": False`: flattening
  removes their inner nodes. That is the turret, whose `heading_axis` and
  `cannon_axis` nodes swivel, and the menus' `.egg` maps, whose parts are
  found by name.
- **On demand.** `get_asset(..., flatten=None)` takes the path's flag from
  `COMMON_ASSETS_TO_LOAD`, `True` for a path not listed. A model is cached
  as it was first loaded.

`instantiate_3d_model_to_node` is how actors attach a model: it attaches a
Panda3D *instance* of the cached model under the caller's node, not a copy.
`copy_3d_model_to_node` attaches a copy instead, with nodes of its own, for a
model whose parts move per copy (a turret's joints). It never flattens.

[`asset_pools.py`](../../src/space_flight/global_architecture/asset_pools.py)
holds the non-model asset kinds:

- **`TexturePool`** loads one texture file, or every file matching a glob in a
  directory; `get_texture()` returns a random one (all current callers pass a
  single file).
- **`SoundPool`** preloads `SOUND_POOL_LENGTH` (1000) instances of a sound —
  or, for a directory, random picks among the matching files — so copies can
  overlap without cutting each other off. `get_sound()` hands out an instance
  not `in_use` (optionally with a randomised pitch) and raises if the whole
  pool is busy; `release_sound()` stops it and frees the slot. `is_3d` picks
  positional (`Audio3DManager`) or plain loading. `SFX` (see
  [docs/fx.md](fx.md)) fetches its per-category pools through `AssetManager`
  and is the gameplay-facing sound API.

## `graphics_settings.py` and `graphics_manager.py` — how the scene renders

The settings own *what the sanitised configuration says*; the manager owns
*making the engine reflect it*.

[`graphics_settings.py`](../../src/space_flight/global_architecture/graphics_settings.py)'s
`GraphicsSettings` loads `user_data/settings/graphics.yaml` layered over the
read-only `datafiles/default_configuration/default_graphics.yaml`
(`_deep_merge`). The [input bindings](ui.md) are layered too: `load_bindings`
reads `user_data/settings/bindings.yaml` over
`datafiles/default_configuration/default_bindings.yaml`, so an action the
user's file lacks (e.g. one added since it was saved) gets its default key.
`sanitise()` then clamps every field to something the renderer can act on (valid display mode,
minimum window size, mirror resolution in `[0.25, 1.0]`, ...), so a malformed or hand-edited file degrades to defaults instead of
crashing. `save()` re-sanitises and writes the user file.

The user files live in `user_data/settings/`, a gitignored folder at the
repository root that `ensure_user_data()` creates at startup (with
`user_data/saves/` for the campaign saves).

The `world` section is WorldBuilder's: its quality settings for the terrain,
air, sky, clouds and ocean, as `WorldSettings.to_dict()` writes them (a preset
and the knobs that differ from it). `sanitise()` reads it back through
`WorldSettings.from_dict`, which clamps or drops what it cannot use, and the
graphics menu builds its World rows from `WorldSettings.schema()`, so the game
names none of these knobs (see
[WorldBuilder's quality page](https://github.com/JoeDalton/WorldBuilder/blob/main/docs/source/quality.md)).
Older files' `clouds.quality` and `render.reflection_scale` are carried into it
on load (`_migrate_legacy`).

Render scale, anti-aliasing and upscaling are WorldBuilder's too: the `world`
section's `render` knobs (`scale`, `msaa`, `fxaa`, `upscaler` bilinear or
FSR 1, `sharpness`). The world's depth camera draws the view at the render
size, with the samples, and shows it through WorldBuilder's post chain (see
[WorldBuilder's render pipeline page](https://github.com/JoeDalton/WorldBuilder/blob/main/docs/source/render_pipeline.md)).
Older files' `render.scale` and `antialiasing` are carried into it
(`_migrate_render`); a knob the `world` section already sets keeps its value
there. The graphics menu shows them first:
- **Display:** the mode, then WorldBuilder's display knobs (the frame cap).
- **Render:**
  - the render scale, as a drop-down over WorldBuilder's `SCALE_PRESETS`
    (Native, AMD's FSR 1 modes, Ultra Performance 33%; a saved scale that
    matches none is shown as Custom);
  - the upscaler, as an FSR 1 checkbox;
  - the other knobs as WorldBuilder describes them.

The `mirror` section is the rear-view mirror's own: its resolution (`scale`,
a share of its card's size on screen, the same preset drop-down), `msaa`,
`fxaa` and `fsr`, shown in the menu after the view's
(`GraphicsSettings.mirror_render_settings` hands them to WorldBuilder's post
chain, with the view's FSR sharpness). Older files' `render.mirror_scale` is
carried into its `scale`.

Not every setting goes through `GraphicsManager`: the setting belongs to the
thing that acts on it. Scenes build their WorldBuilder objects with
`graphics_settings.world_settings().settings_for(...)`.

[`graphics_manager.py`](../../src/space_flight/global_architecture/graphics_manager.py)'s
`GraphicsManager` applies the sanitised config to the live engine:

- **Window mode** — `open_game_window()` closes the splash window and opens
  the real one with the saved fullscreen/windowed size (once, from
  `SplashState.exit`); `apply_window_settings()` re-applies them to the open
  window at runtime (graphics settings menu, on save).
- **Render scale / anti-aliasing** are not its: the world loads with them
  (the `render` section above), on each level load. Only the 3D view goes
  through the scene buffer: the 2D layers (HUD, menus) are drawn into the
  window at its resolution, so lowering the render scale never blurs UI
  text.

## `gameplay_settings.py` — difficulty

[`gameplay_settings.py`](../../src/space_flight/global_architecture/gameplay_settings.py)'s
`GameplaySettings` holds the difficulty, as `app.gameplay_settings`. Two files
make it up:

- **`datafiles/default_configuration/gameplay_presets.yaml`** (read-only) holds the presets —
  easy, normal, hard, ace, in the order the menu lists them — each setting
  every value. `normal` reproduces the untuned game, and is the only source
  of defaults: the fallback for anything missing or invalid. `load_presets()`
  reads them (exposed as `GameplaySettings.presets`) and raises if one lacks
  a value or has an invalid one: the file is read-only, so there is nothing
  to fall back on.
- **`user_data/settings/gameplay.yaml`** (the user file) holds `preset: <name>`
  only, or `preset: custom` followed by its own values. A named preset always
  takes its values from the presets file, so re-tuning a preset reaches every
  player who picked it; custom values missing from the file come from
  `normal`.

`resolve()` turns either form into the full settings, `config`: the preset's
name under `preset`, and its values. `save()` writes only the name, unless
custom. `sanitise(config, fallback)` clamps each numeric value to its
`(minimum, maximum)` in the `LIMITS` table (e.g. the assist angle stays above
0, as auto-aim divides by its tangent), coerces the `FLAGS` to booleans, and
takes the fallback's value for any missing or wrong-typed one; `resolve()`
passes the `normal` preset. The gameplay settings menu's sliders span the same
`LIMITS` (see [docs/menus.md](menus.md#settings-screens)).

Each side — the player, and the bots (fighters, turrets, capital ships) — has:

| Setting | Read by | Effect |
|---------|---------|--------|
| `auto_aim.enabled`, `lock_delay_s`, `lock_angle_deg`, `assist_angle_deg` | `Fighter`, `Turret` → `AutoAim` (see [docs/ai.md](ai.md#autoaim)) | whether and how shots lead a locked target |
| `deviation_deg` | `Fighter`, `Turret` → `LaserCannon` (see [docs/actors.md](actors.md#weapons-and-munitions)) | half-angle of the random cone around each laser shot |
| `bomb_assist_angle_deg` | `Fighter` → `OrdnanceLauncher` (see [docs/actors.md](actors.md)) | bomb aim assist: the most a dropped bomb's course is bent from straight down toward its intercept with the target (0 = none) |
| `damage_multiplier` | `Fighter`, `Turret` → their weapons | scales the damage of their bolts and ordnance |

plus, for the player only, `collision_damage_multiplier` (read by
`CollisionSystem`, see [docs/game.md](game.md)) and `lead_indicator` (read by
`AimHUD`, see [docs/ui.md](ui.md)).

Game code reads the settings through `gameplay_config(game)` (or
`auto_aim_params(game, side)`, the auto-aim ones as `AutoAim.configure`
arguments), which falls back to the `normal` preset when the app has no
settings (test doubles, light headless stubs). They are read once, when the
level's ships, HUD and collision system are built: changes made in the menus —
even from the pause menu — apply from the next mission.
