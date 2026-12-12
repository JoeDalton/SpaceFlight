# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## Unreleased



## [0.8.1] - 2026-12-12

### Changed

- Updated to WB 0.8.1 #207



## [0.8.0] - 2026-12-04

### Added

- Tip vortex trails when turning hard in atmosphere #201
- A simple ship previewer #201
- A new lava planet from WorldBuilder 0.8.0 #205
- A touristic tour with waypoints in FreeFlight #205

### Changed

- Used WorldBuilder's physics helpers #205
- Reorganized data to avoid duplications and hardcoding of config parameters #201
- Ensured compatibility for WorldBuilder 0.8.0
- World files follow WorldBuilder's consistency pass: the sun is its own body file (`is_star: true`, one `radius_m`), every key names its unit (`position_m`, `mass_kg`, `radius_m`, ...), ranges are lists (`range: [lo, hi]`), `terrain:` and `auto_exposure:` keys, "color"; every parameter commented. Keep-outs, the ship viewer and the air density read the new names

### Fixed

- Ship orientation breaking when there is a spike in frame cost #191
- TIE/ln size #201
- 3D SFX of terrain and target hits #192


## [0.7.0] - 2026-11-28

### Added

- Bomb aim assist, shared with laser cannons #160
- Ordnance are shader-based glowing orbs with sparks for flares and trails for missiles #160

### Changed

- Use WorldBuilder's unified reverse-Z camera instead of the old split depth duo #197
- Easier keep-outs from WorldBuilder #197
- Single asteroid field draw per frame #197
- WorldBuilder handles terrain collision form A to Z, under TERRAIN_INTO mask #197
- WorldBuilder handles the world loading gate #197
- level chart from WorldBuilder #197
- Render pipeline is now completed handled by WorldBuilder 0.6.0. AMD FSR1 is implemented as a bonus (compatible with all hardware) #197

### Fixed

- Headless runs of levels work again (WorldBuilder's `load_world` without a
  window: no depth camera, no sea) #189 #197
- Interaction between clouds and translucent objects #197



## [0.6.2] - 2026-11-26

### Fixed

- Fixed linux python-xlib dependency #195



## [0.6.1] - 2026-11-22

### Fixed

- Fixed fullscreen on primary linux + multimonitor #193
- Centerd splashscreen on primary monitor #193
- Fixed test on github macos CI by increasing world loading timeout #193



## [0.6.0] - 2026-11-22

### Added

- Local hyperspace jumps for the player #178
- The wingmen of a formation the player leads follow it through its local hyperspace jumps #184

### Changed

- Build against WorldBuilder 0.5.0 (new world loading interface) #189
- Headless runs of levels are broken until WorldBuilder's `load_world` supports them #189

### Fixed

- Cockpit head feedback into ship's physics #178
- The moon is solid #178



## [0.5.0] - 2026-11-14

### Added

- Free flight level in the Earth-like scene # 177
- Bots take the planet's up as reference #174 #181
- Game objects cast shadows and use the world's lighting #176

### Changed

- Space scenes draw WorldBuilder's sky (stars, sun, nebula) and take their lights from it, instead of skyboxes #176
- Asteroid fields are now procdural, built in WorldBuilder #179
- Crashes into and sparks off a turning rock take its surface's motion into account #176
- Collisions only within 10km #181
- Speed dust in GPU #181 #20
- Models flattened at load #181
- Build against WorldBuilder 0.4.0 #181

### Fixed

- Level reload with render pipeline drew solid black #176

### Removed

- Skyboxes, the old asteroid field and its rock models, and the scenes' `Lighting` #176



## [0.4.0] - 2026-10-23

### Added

- Level 1: ion shots only and teammates warn then ground the player who shoots them #170
- Plug in WorldBuilder: world quality settings, planet terrain and terrain collisions #168

### Fixed

- Fix collision bugs #171



## [0.3.0] - 2026-10-18

### Added

- Add hangar subsystem for carriers / bases #83
- Add mission objectives HUD #152
- Spawned ships must look like they dropped from hyperspace #153
- Add ion weapons and damage #157

### Fixed

- Inhibited screen saver during play #163

### Changed

- Moved ocean and clouds to the new WorldBuilder repo to prepare for procedural planetary terrain #165



## [0.2.0] - 2026-10-09

Second alpha release: play with any input device at any time, navigate the menus
without the mouse, and face bots that fight with missiles and flares.

### Added

- Add missile weapons and flares in bot behaviours #127
- Keyboard/Gamepad/joystick navigation in menus #147

### Changed

- Better radial menu #93
- Parallelized pytest config #118
- Improve bot hunting behaviour #10
- Accept all input sources at the same time #145

### Fixed

- Fixed level 1 waypoints in asteroid #138



## [0.1.0] - 2026-10-04

First alpha release.

### Added

#### Flight and combat
- Flight model with airplane-like and pure-spaceship handling, boost and lift-induced drag.
- Energy management: distribute power between engines, lasers and shields, for the player and the bots.
- Laser cannons, missiles and rockets, with shields, hull damage and hit feedback.
- Collision handling between ships, ordnance and asteroids.
- Target selection with filters through a radial menu, and a scan to reveal hidden enemies.
- Death of the player and end-of-level screen.

#### Ships and AI
- Fighters: X-wing, Y-wing, A-wing, Eta-2, TIE fighter, TIE interceptor and TIE bomber.
- Capital ships and transports with destructible subsystems: engines, hangar, shield generators, targeting system, turrets and tractor beams.
- AI pilots with patrol, hunting, evading, escort and formation behaviours, primary targets, collision avoidance and configurable personalities.

#### Levels
- Three missions, including a tutorial, selectable from a level selection menu.
- Mission scripting in Python.
- Scenes with skyboxes, asteroid fields, planets, volumetric clouds and a reflective ocean.
- Hyperspace loading screen while a level initialises.

#### Presentation
- HUD with target indicator, shield and health readouts, waypoints, rear-view mirror and a toggleable FPS counter.
- Cockpit views with head movement following the ship's motion, and cockpit damage effects.
- Visual effects for lasers, explosions, sparks, fire, smoke and speed dust.
- 3D sound effects with Doppler and engine sounds.

#### Settings and input
- Keyboard, gamepad and joystick/HOTAS support, with in-game rebinding and configurable dead zones.
- Graphics settings menu.
- Gameplay difficulty presets (easy, normal, hard, ace) with adjustable auto-aim, aim deviation, damage multipliers and lead indicator.
- Pause menu.

#### Installation and documentation
- Windows install, launch and update scripts in `MS_Windows_install/`.
- Developer documentation built with Sphinx.
