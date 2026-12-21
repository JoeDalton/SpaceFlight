"""
Unit tests for the graphics-settings persistence layer
(:mod:`space_flight.global_architecture.graphics_settings`).

Covers:
- :func:`_deep_merge` — recursive dict overlay
- :meth:`GraphicsSettings.sanitise` — clamping / coercion of every field
- :func:`load_yaml` — YAML loader
- :meth:`GraphicsSettings.load` — defaults + user overlay + sanitise
- :meth:`GraphicsSettings.save` — round-trip to disk
- :func:`_migrate_legacy` — old cloud / reflection keys into ``world``
- :func:`_migrate_render` — the old render scale and anti-aliasing into
  ``world``'s render section
"""

import pytest
import yaml
from world_builder.post import FSR1, RenderSettings
from world_builder.settings import WorldSettings

from space_flight.global_architecture import graphics_settings as gs
from space_flight.global_architecture.graphics_settings import (
    GraphicsSettings,
    _deep_merge,
    _get_render_settings,
    _migrate_legacy,
)
from space_flight.global_architecture.yaml_files import load_yaml

# A fully-populated, valid config matching the YAML schema. Several tests assert
# exact equality against it, so every section sanitise() populates must appear
# here -- otherwise adding a section looks like a test failure.
_VALID = {
    "display": {"mode": "windowed", "windowed_size": [1280, 720]},
    "mirror": {"scale": 1.0, "msaa": 4, "fxaa": False, "fsr": True},
    "compatibility": {"alternate_model_orientation": False},
    "hud": {"fps_counter": False},
    "world": {
        "version": 1,
        "preset": "mid",
        "overrides": {
            "terrain": {"detail_far": 3000.0},
            "render": {"msaa": "8x"},
        },
    },
}

_HIGH = {"version": 1, "preset": "high", "overrides": {}}


def _write_yaml(path, data):
    """Dump *data* to *path* as YAML and return the path."""
    path.write_text(yaml.dump(data))
    return path


# ---------------------------------------------------------------------------
# _deep_merge
# ---------------------------------------------------------------------------


class TestDeepMerge:
    def test_override_replaces_scalar(self):
        assert _deep_merge({"a": 1}, {"a": 2}) == {"a": 2}

    def test_missing_override_key_keeps_base(self):
        assert _deep_merge({"a": 1, "b": 2}, {"a": 9}) == {"a": 9, "b": 2}

    def test_nested_dicts_merged_key_by_key(self):
        base = {"render": {"scale": 1.0, "mirror_scale": 1.0}}
        override = {"render": {"scale": 0.5}}
        assert _deep_merge(base, override) == {
            "render": {"scale": 0.5, "mirror_scale": 1.0}
        }

    def test_empty_override_returns_copy_of_base(self):
        base = {"a": {"b": 1}}
        out = _deep_merge(base, {})
        assert out == base
        # Must be a copy, not the same nested object.
        out["a"]["b"] = 99
        assert base["a"]["b"] == 1

    def test_none_override_treated_as_empty(self):
        assert _deep_merge({"a": 1}, None) == {"a": 1}


# ---------------------------------------------------------------------------
# GraphicsSettings.sanitise
# ---------------------------------------------------------------------------


class TestSanitise:
    def test_valid_config_passes_through(self):
        assert GraphicsSettings.sanitise(_VALID) == _VALID

    def test_does_not_mutate_input(self):
        src = {"render": {"mirror_scale": 5.0}, "antialiasing": {"msaa": 4}}
        GraphicsSettings.sanitise(src)
        assert src == {"render": {"mirror_scale": 5.0}, "antialiasing": {"msaa": 4}}

    def test_invalid_mode_defaults_to_fullscreen(self):
        out = GraphicsSettings.sanitise({"display": {"mode": "bogus"}})
        assert out["display"]["mode"] == "fullscreen"

    @pytest.mark.parametrize("mode", ["fullscreen", "windowed"])
    def test_valid_modes_preserved(self, mode):
        out = GraphicsSettings.sanitise({"display": {"mode": mode}})
        assert out["display"]["mode"] == mode

    def test_window_size_floored_to_minimums(self):
        out = GraphicsSettings.sanitise({"display": {"windowed_size": [100, 100]}})
        assert out["display"]["windowed_size"] == [640, 480]

    def test_window_size_floats_coerced_to_int(self):
        out = GraphicsSettings.sanitise({"display": {"windowed_size": [1280.0, 720.9]}})
        assert out["display"]["windowed_size"] == [1280, 720]

    def test_window_size_malformed_falls_back(self):
        out = GraphicsSettings.sanitise({"display": {"windowed_size": "nope"}})
        assert out["display"]["windowed_size"] == [1280, 720]

    @pytest.mark.parametrize(
        "raw,expected",
        [(0.1, 0.33), (9.0, 1.0), (0.5, 0.5)],
    )
    def test_mirror_scale_clamped(self, raw, expected):
        out = GraphicsSettings.sanitise({"mirror": {"scale": raw}})
        assert out["mirror"]["scale"] == pytest.approx(expected)

    @pytest.mark.parametrize("msaa", [0, 2, 4, 8, 16])
    def test_valid_mirror_msaa_preserved(self, msaa):
        out = GraphicsSettings.sanitise({"mirror": {"msaa": msaa}})
        assert out["mirror"]["msaa"] == msaa

    @pytest.mark.parametrize("msaa", [1, 3, 32, "x", None])
    def test_invalid_mirror_msaa_is_off(self, msaa):
        out = GraphicsSettings.sanitise({"mirror": {"msaa": msaa}})
        assert out["mirror"]["msaa"] == 0

    @pytest.mark.parametrize("key", ["fxaa", "fsr"])
    @pytest.mark.parametrize(
        "raw,expected", [(True, True), (0, False), ("y", True), (None, False)]
    )
    def test_mirror_switches_coerced_to_bool(self, key, raw, expected):
        out = GraphicsSettings.sanitise({"mirror": {key: raw}})
        assert out["mirror"][key] is expected

    def test_old_mirror_scale_becomes_the_mirrors(self):
        """render.mirror_scale (older files): the mirror section's scale,
        over whatever the defaults had there; render is gone."""
        out = GraphicsSettings.sanitise(
            {"render": {"mirror_scale": 0.75}, "mirror": {"scale": 0.5}}
        )
        assert out["mirror"]["scale"] == 0.75
        assert "render" not in out

    @pytest.mark.parametrize(
        "raw,expected",
        [(True, True), (False, False), (1, True), (0, False), ("y", True)],
    )
    def test_alternate_model_orientation_coerced_to_bool(self, raw, expected):
        out = GraphicsSettings.sanitise(
            {"compatibility": {"alternate_model_orientation": raw}}
        )
        assert out["compatibility"]["alternate_model_orientation"] is expected

    @pytest.mark.parametrize(
        "raw,expected",
        [(True, True), (False, False), (1, True), (0, False), ("y", True)],
    )
    def test_fps_counter_coerced_to_bool(self, raw, expected):
        out = GraphicsSettings.sanitise({"hud": {"fps_counter": raw}})
        assert out["hud"]["fps_counter"] is expected

    @pytest.mark.parametrize("preset", ["low", "mid", "high", "ultra"])
    def test_world_preset_preserved(self, preset):
        world = {"version": 1, "preset": preset, "overrides": {}}
        out = GraphicsSettings.sanitise({"world": world})
        assert out["world"] == world

    def test_world_override_kept(self):
        world = {"version": 1, "preset": "low", "overrides": {"ocean": {"foam": False}}}
        assert GraphicsSettings.sanitise({"world": world})["world"] == world

    @pytest.mark.parametrize("raw", ["insane", None, 3, [], {"preset": "medium"}])
    def test_unreadable_world_is_high(self, raw):
        """WorldBuilder reads it leniently: whatever it cannot use is HIGH, the
        look the presets are authored at."""
        assert GraphicsSettings.sanitise({"world": raw})["world"] == _HIGH

    def test_world_value_out_of_range_clamped(self):
        world = {"preset": "high", "overrides": {"terrain": {"detail_far": 1e9}}}
        out = GraphicsSettings.sanitise({"world": world})
        assert out["world"]["overrides"]["terrain"]["detail_far"] == 10000.0

    def test_unknown_world_knob_dropped(self):
        world = {"preset": "high", "overrides": {"terrain": {"warp_drive": 9}}}
        assert GraphicsSettings.sanitise({"world": world})["world"] == _HIGH

    def test_legacy_keys_dropped(self):
        out = GraphicsSettings.sanitise(
            {"clouds": {"quality": "low"}, "render": {"reflection_scale": 0.3}}
        )
        assert "clouds" not in out
        assert "render" not in out

    def test_empty_config_produces_full_defaults(self):
        out = GraphicsSettings.sanitise({})
        assert out["display"]["mode"] == "fullscreen"
        assert out["mirror"] == {"scale": 1.0, "msaa": 0, "fxaa": False, "fsr": False}
        assert "render" not in out
        assert "antialiasing" not in out
        assert out["compatibility"]["alternate_model_orientation"] is False
        assert out["hud"]["fps_counter"] is True
        assert out["world"] == _HIGH


# ---------------------------------------------------------------------------
# load_yaml
# ---------------------------------------------------------------------------


class TestLoadFile:
    def test_parses_yaml_to_dict(self, output_dir):
        f = _write_yaml(output_dir / "g.yaml", {"render": {"scale": 0.5}})
        assert load_yaml(f) == {"render": {"scale": 0.5}}

    def test_empty_file_returns_empty_dict(self, output_dir):
        f = output_dir / "empty.yaml"
        f.write_text("")
        assert load_yaml(f) == {}


# ---------------------------------------------------------------------------
# GraphicsSettings.load
# ---------------------------------------------------------------------------


class TestLoad:
    def test_user_file_overlays_defaults(self, output_dir, monkeypatch):
        default = _write_yaml(output_dir / "default.yaml", _VALID)
        user = _write_yaml(output_dir / "user.yaml", {"mirror": {"scale": 0.5}})
        monkeypatch.setattr(gs, "DEFAULT_GRAPHICS_FILE", default)
        monkeypatch.setattr(gs, "GRAPHICS_FILE", user)

        cfg = GraphicsSettings().config
        # Overridden by user...
        assert cfg["mirror"]["scale"] == 0.5
        assert cfg["mirror"]["msaa"] == 4
        # ...everything else from defaults.
        assert cfg["world"] == _VALID["world"]
        assert cfg["display"]["mode"] == "windowed"

    def test_missing_user_file_uses_defaults(self, output_dir, monkeypatch):
        default = _write_yaml(output_dir / "default.yaml", _VALID)
        monkeypatch.setattr(gs, "DEFAULT_GRAPHICS_FILE", default)
        monkeypatch.setattr(gs, "GRAPHICS_FILE", output_dir / "does_not_exist.yaml")
        assert GraphicsSettings().config == _VALID

    def test_result_is_sanitised(self, output_dir, monkeypatch):
        default = _write_yaml(output_dir / "default.yaml", _VALID)
        user = _write_yaml(output_dir / "user.yaml", {"mirror": {"scale": 99.0}})
        monkeypatch.setattr(gs, "DEFAULT_GRAPHICS_FILE", default)
        monkeypatch.setattr(gs, "GRAPHICS_FILE", user)
        assert GraphicsSettings().config["mirror"]["scale"] == 1.0

    def test_malformed_user_file_falls_back_to_defaults(self, output_dir, monkeypatch):
        default = _write_yaml(output_dir / "default.yaml", _VALID)
        user = output_dir / "user.yaml"
        user.write_text("{ this: is: not: valid: yaml")
        monkeypatch.setattr(gs, "DEFAULT_GRAPHICS_FILE", default)
        monkeypatch.setattr(gs, "GRAPHICS_FILE", user)
        # Should not raise; defaults are used.
        assert GraphicsSettings().config == _VALID


# ---------------------------------------------------------------------------
# GraphicsSettings.save
# ---------------------------------------------------------------------------


class TestSave:
    def test_writes_sanitised_config_to_disk(self, output_dir, monkeypatch):
        default = _write_yaml(output_dir / "default.yaml", _VALID)
        target = output_dir / "user.yaml"
        monkeypatch.setattr(gs, "DEFAULT_GRAPHICS_FILE", default)
        monkeypatch.setattr(gs, "GRAPHICS_FILE", target)

        settings = GraphicsSettings()
        settings.save({"mirror": {"scale": 99.0}})  # out-of-range -> clamped

        on_disk = yaml.safe_load(target.read_text())
        assert on_disk["mirror"]["scale"] == 1.0
        assert settings.config["mirror"]["scale"] == 1.0

    def test_save_then_load_round_trips(self, output_dir, monkeypatch):
        default = _write_yaml(output_dir / "default.yaml", _VALID)
        target = output_dir / "user.yaml"
        monkeypatch.setattr(gs, "DEFAULT_GRAPHICS_FILE", default)
        monkeypatch.setattr(gs, "GRAPHICS_FILE", target)

        GraphicsSettings().save(_VALID)
        assert GraphicsSettings().config == _VALID


# ---------------------------------------------------------------------------
# Legacy keys
# ---------------------------------------------------------------------------


class TestMigrateLegacy:
    def test_cloud_quality_becomes_the_clouds_preset(self):
        out = _migrate_legacy({"clouds": {"quality": "low"}})
        world = WorldSettings.from_dict(out["world"])
        assert world.section_level("clouds").value == "low"
        assert world.section_level("terrain").value == "high"

    def test_reflection_scale_becomes_the_ocean_knob(self):
        out = _migrate_legacy({"render": {"reflection_scale": 0.3}})
        assert WorldSettings.from_dict(out["world"]).ocean.reflection_scale == 0.3

    def test_file_with_world_untouched(self):
        user = {"clouds": {"quality": "low"}, "world": {"preset": "mid"}}
        assert _migrate_legacy(user) is user

    def test_file_without_legacy_keys_untouched(self):
        user = {"render": {"scale": 0.5}}
        assert _migrate_legacy(user) is user

    def test_load_migrates_an_old_user_file(self, output_dir, monkeypatch):
        """The defaults have a world section, so the user file must be migrated
        before it is merged over them."""
        default = _write_yaml(output_dir / "default.yaml", _VALID)
        user = _write_yaml(output_dir / "user.yaml", {"clouds": {"quality": "ultra"}})
        monkeypatch.setattr(gs, "DEFAULT_GRAPHICS_FILE", default)
        monkeypatch.setattr(gs, "GRAPHICS_FILE", user)

        world = GraphicsSettings().world_settings()
        assert world.section_level("clouds").value == "ultra"
        assert "clouds" not in GraphicsSettings().config


class TestMigrateRender:
    """The render scale and anti-aliasing older files kept outside world
    (render.scale, antialiasing) go to WorldBuilder's render section."""

    def test_old_keys_become_the_render_section(self):
        out = GraphicsSettings.sanitise(
            {
                "render": {"scale": 0.75, "mirror_scale": 0.5},
                "antialiasing": {"msaa": 4, "fxaa": True},
            }
        )
        assert out["mirror"]["scale"] == 0.5
        assert "render" not in out and "antialiasing" not in out
        world = WorldSettings.from_dict(out["world"])
        assert world.render == RenderSettings(scale=0.75, msaa=4, fxaa=True)

    def test_the_old_defaults_override_nothing(self):
        config = {
            "render": {"scale": 0.77},
            "antialiasing": {"msaa": 8, "fxaa": False},
            "world": dict(_HIGH),
        }
        _get_render_settings(config)
        assert config["world"] == _HIGH

    def test_a_scale_below_worldbuilders_is_clamped(self):
        out = GraphicsSettings.sanitise({"render": {"scale": 0.25}})
        assert WorldSettings.from_dict(out["world"]).render.scale == 0.33

    def test_an_unusable_msaa_keeps_the_worlds(self):
        out = GraphicsSettings.sanitise({"antialiasing": {"msaa": 3}})
        assert WorldSettings.from_dict(out["world"]).render.msaa == 8

    def test_the_world_sections_own_values_win(self):
        world = {
            "preset": "high",
            "overrides": {"render": {"msaa": "8x", "upscaler": "FSR 1"}},
        }
        out = GraphicsSettings.sanitise(
            {"render": {"scale": 0.67}, "antialiasing": {"msaa": 2}, "world": world}
        )
        render = WorldSettings.from_dict(out["world"]).render
        assert render == RenderSettings(scale=0.67, msaa=8, upscaler=FSR1)

    def test_load_migrates_an_old_user_file(self, output_dir, monkeypatch):
        """Merged over defaults with a world section (and no old keys), as the
        shipped ones: no render override there."""
        default = _write_yaml(output_dir / "default.yaml", {**_VALID, "world": _HIGH})
        user = _write_yaml(
            output_dir / "user.yaml",
            {"render": {"scale": 0.5}, "antialiasing": {"fxaa": True}},
        )
        monkeypatch.setattr(gs, "DEFAULT_GRAPHICS_FILE", default)
        monkeypatch.setattr(gs, "GRAPHICS_FILE", user)
        render = GraphicsSettings().world_settings().render
        assert render == RenderSettings(scale=0.5, fxaa=True)


def test_mirror_render_settings_take_the_mirror_section(output_dir, monkeypatch):
    """The mirror's own MSAA, FXAA and FSR 1, the main view's sharpness."""
    config = {
        **_VALID,
        "mirror": {"scale": 0.5, "msaa": 8, "fxaa": True, "fsr": True},
        "world": {"preset": "high", "overrides": {"render": {"sharpness": 0.4}}},
    }
    monkeypatch.setattr(
        gs, "DEFAULT_GRAPHICS_FILE", _write_yaml(output_dir / "d", config)
    )
    monkeypatch.setattr(gs, "GRAPHICS_FILE", output_dir / "does_not_exist.yaml")
    render = GraphicsSettings().mirror_render_settings()
    assert render == RenderSettings(msaa=8, fxaa=True, upscaler=FSR1, sharpness=0.4)


def test_world_settings_reads_the_world_section(output_dir, monkeypatch):
    monkeypatch.setattr(
        gs, "DEFAULT_GRAPHICS_FILE", _write_yaml(output_dir / "d", _VALID)
    )
    monkeypatch.setattr(gs, "GRAPHICS_FILE", output_dir / "does_not_exist.yaml")
    world = GraphicsSettings().world_settings()
    assert world.level.value == "mid"
    assert world.terrain.detail_far == 3000.0


def test_shipped_defaults_are_world_settings_as_saved():
    """The default file's world section reads back unchanged: no knob or
    preset WorldBuilder no longer knows."""
    defaults = gs.load_yaml(gs.DEFAULT_GRAPHICS_FILE)
    assert GraphicsSettings.sanitise(defaults)["world"] == defaults["world"]
