"""
Unit tests for pure functions and data methods in the input settings menu
(:func:`format_binding` and the non-UI methods of InputSettingsMenuState).
"""

from unittest.mock import MagicMock

import pytest
import yaml

from space_flight import CONFIGURATION_PATH, DEFAULT_CONFIGURATION_PATH
from space_flight.menus.input_settings_menu_state import (
    _BINDINGS_FILE,
    _DEFAULT_BINDINGS_FILE,
    ChangeBindingDialog,
    InputSettingsMenuState,
    format_binding,
)
from space_flight.ui.input_reader import (
    GAMEPAD_AXIS_NAMES,
    JOYSTICK_AXIS_NAMES,
    load_bindings,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def state():
    """Return an InputSettingsMenuState with a mock app (no Panda3D UI)."""
    return InputSettingsMenuState(app=MagicMock())


@pytest.fixture
def cfg():
    """Minimal valid configuration dict matching the YAML structure."""
    return {
        "dead_zones": {"stick": 0.15, "throttle": 0.04},
        "contexts": {
            "flight": {
                "keyboard": {"fire": "space", "boost_on": "b"},
                "gamepad": {"throttle": "right_trigger", "fire": "gamepad_lshoulder"},
                "joystick": {"throttle": "throttle", "fire": "stick_button_1"},
            },
            "radial_menu": {
                "keyboard": {"dir_up": "i"},
                "gamepad": {"axis_x": "right_x"},
            },
        },
    }


# ---------------------------------------------------------------------------
# format_binding
# ---------------------------------------------------------------------------


class TestFormatBinding:
    def test_empty_value_returns_unmapped(self):
        assert format_binding("keyboard", "") == "Unmapped"

    def test_keyboard_button_is_button_prefix(self):
        assert format_binding("keyboard", "space") == "Button: Space"

    def test_keyboard_underscore_replaced_by_space(self):
        assert format_binding("keyboard", "arrow_up") == "Button: Arrow Up"

    def test_keyboard_always_button_even_for_axis_name(self):
        # Keyboard has no axes; axis-name heuristic does not apply.
        assert format_binding("keyboard", "left_x") == "Button: Left X"

    def test_gamepad_known_axis_returns_axis_prefix(self):
        axis = next(iter(GAMEPAD_AXIS_NAMES))
        label = axis.replace("_", " ").title()
        assert format_binding("gamepad", axis) == f"Axis: {label}"

    def test_gamepad_trigger_returns_axis_prefix(self):
        assert format_binding("gamepad", "right_trigger") == "Axis: Right Trigger"

    def test_gamepad_button_returns_button_prefix(self):
        assert (
            format_binding("gamepad", "gamepad_lshoulder")
            == "Button: Gamepad Lshoulder"
        )

    def test_joystick_known_axis_returns_axis_prefix(self):
        axis = next(iter(JOYSTICK_AXIS_NAMES))
        label = axis.replace("_", " ").title()
        assert format_binding("joystick", axis) == f"Axis: {label}"

    def test_joystick_button_returns_button_prefix(self):
        assert format_binding("joystick", "stick_button_1") == "Button: Stick Button 1"

    def test_forced_type_axis_overrides_heuristic(self):
        # "space" is normally a button; forced_type="axis" must win.
        assert format_binding("keyboard", "space", forced_type="axis") == "Axis: Space"

    def test_forced_type_button_overrides_heuristic(self):
        # "left_x" is normally a gamepad axis; forced_type="button" must win.
        assert (
            format_binding("gamepad", "left_x", forced_type="button")
            == "Button: Left X"
        )

    def test_unknown_input_type_falls_back_to_button(self):
        assert format_binding("unknown_device", "left_x") == "Button: Left X"


# ---------------------------------------------------------------------------
# load_bindings
# ---------------------------------------------------------------------------


class TestLoadBindings:
    def test_nested_structure_preserved(self, output_dir):
        f = output_dir / "cfg.yaml"
        f.write_text("dead_zones:\n  stick: 0.15\n  throttle: 0.04\n")
        result = load_bindings(f)
        assert result["dead_zones"]["stick"] == pytest.approx(0.15)

    def test_float_values_parsed_as_float(self, output_dir):
        f = output_dir / "cfg.yaml"
        f.write_text("dead_zones:\n  stick: 0.15\n")
        result = load_bindings(f)
        assert isinstance(result["dead_zones"]["stick"], float)

    def test_drops_obsolete_keys(self, output_dir):
        """
        input_type and global from older files are dropped, so the menu does
        not save them back.
        """
        f = output_dir / "cfg.yaml"
        f.write_text("input_type: gamepad\nglobal:\n  pause: escape\ndead_zones: {}\n")
        no_defaults = output_dir / "defaults.yaml"
        no_defaults.write_text("{}\n")
        assert load_bindings(f, defaults=no_defaults) == {"dead_zones": {}}


# ---------------------------------------------------------------------------
# Shipped bindings files
# ---------------------------------------------------------------------------


class TestBindingsFiles:
    def test_menu_paths_point_to_bindings_files(self):
        assert _BINDINGS_FILE == CONFIGURATION_PATH / "bindings.yaml"
        assert (
            _DEFAULT_BINDINGS_FILE
            == DEFAULT_CONFIGURATION_PATH / "default_bindings.yaml"
        )

    @pytest.mark.parametrize("path", [_DEFAULT_BINDINGS_FILE])
    def test_shipped_file_has_no_obsolete_keys(self, path):
        with open(path) as f:
            raw = yaml.safe_load(f)
        assert "input_type" not in raw
        assert "global" not in raw

    @pytest.mark.parametrize("path", [_DEFAULT_BINDINGS_FILE])
    def test_shipped_file_binds_pause_and_drop_on_keyboard(self, path):
        """
        Escape and Space used to be global bindings; they now live in the
        keyboard bindings.
        """
        contexts = load_bindings(path)["contexts"]
        assert contexts["flight"]["keyboard"]["pause"] == "escape"
        assert contexts["hyperspace"]["keyboard"]["drop_hyperspace"] == "w"

    @pytest.mark.parametrize("path", [_DEFAULT_BINDINGS_FILE])
    @pytest.mark.parametrize("device", ["keyboard", "gamepad", "joystick"])
    def test_loading_screen_drops_out_with_the_warp_key(self, path, device):
        """Jumping and dropping out of hyperspace share one key per device."""
        contexts = load_bindings(path)["contexts"]
        warp_key = contexts["flight"][device]["warp"]
        assert contexts["hyperspace"][device]["drop_hyperspace"] == warp_key

    @pytest.mark.parametrize("path", [_DEFAULT_BINDINGS_FILE])
    @pytest.mark.parametrize("device", ["keyboard", "gamepad", "joystick"])
    def test_warp_key_is_bound_to_nothing_else_in_flight(self, path, device):
        flight = load_bindings(path)["contexts"]["flight"][device]
        warp_key = flight["warp"]
        others = [
            action
            for action, key in flight.items()
            if key == warp_key and action != "warp"
        ]
        assert others == []

    def test_load_bindings_reads_bindings_file(self):
        assert load_bindings() == load_bindings(_BINDINGS_FILE)


# ---------------------------------------------------------------------------
# InputSettingsMenuState.make_row_data
# ---------------------------------------------------------------------------


class TestMakeRowData:
    def test_dead_zone_header_always_present(self, state, cfg):
        state.working_config = cfg
        headers = [r["text"] for r in state.make_row_data() if r["kind"] == "header"]
        assert "Dead Zones" in headers

    def test_dead_zone_rows_one_per_key(self, state, cfg):
        state.working_config = cfg
        dz_rows = [r for r in state.make_row_data() if r["kind"] == "deadzone"]
        assert len(dz_rows) == 2
        labels = {r["label"] for r in dz_rows}
        assert "Stick" in labels
        assert "Throttle" in labels

    def test_keyboard_bindings_included_by_default(self, state, cfg):
        state.working_config = cfg  # edited_device = "keyboard"
        paths = [r["path"] for r in state.make_row_data() if r["kind"] == "binding"]
        assert ("contexts", "flight", "keyboard", "fire") in paths

    def test_gamepad_bindings_included_for_gamepad_tab(self, state, cfg):
        state.edited_device = "gamepad"
        state.working_config = cfg
        paths = [r["path"] for r in state.make_row_data() if r["kind"] == "binding"]
        assert ("contexts", "flight", "gamepad", "fire") in paths

    def test_other_device_bindings_excluded(self, state, cfg):
        state.working_config = cfg  # edited_device = "keyboard"
        paths = [r["path"] for r in state.make_row_data() if r["kind"] == "binding"]
        assert ("contexts", "flight", "gamepad", "fire") not in paths

    def test_context_label_from_context_labels_dict(self, state, cfg):
        state.working_config = cfg
        headers = [r["text"] for r in state.make_row_data() if r["kind"] == "header"]
        assert "Flight Bindings" in headers

    def test_dead_zones_appear_before_binding_rows(self, state, cfg):
        state.working_config = cfg
        rows = state.make_row_data()
        dz_header_idx = next(
            i
            for i, r in enumerate(rows)
            if r.get("kind") == "header" and r.get("text") == "Dead Zones"
        )
        first_binding_idx = next(
            (i for i, r in enumerate(rows) if r.get("kind") == "binding"), len(rows)
        )
        assert dz_header_idx < first_binding_idx

    def test_empty_contexts_produces_no_binding_rows(self, state):
        state.working_config = {"dead_zones": {}, "contexts": {}}
        rows = state.make_row_data()
        assert not any(r["kind"] == "binding" for r in rows)

    def test_deadzone_path_tuple_structure(self, state, cfg):
        state.working_config = cfg
        dz_paths = [r["path"] for r in state.make_row_data() if r["kind"] == "deadzone"]
        assert ("dead_zones", "stick") in dz_paths


# ---------------------------------------------------------------------------
# InputSettingsMenuState.flush_dead_zones
# ---------------------------------------------------------------------------


def mock_entry(text: str):
    """Return a mock that mimics CustomEntry.get() → text."""
    e = MagicMock()
    e.get.return_value = text
    return e


class TestFlushDeadZones:
    def test_float_string_converted_to_float(self, state):
        state.working_config = {"dead_zones": {"stick": 0.15}}
        state.dz_entries = {("dead_zones", "stick"): mock_entry("0.20")}
        state.flush_dead_zones()
        assert state.working_config["dead_zones"]["stick"] == pytest.approx(0.20)
        assert isinstance(state.working_config["dead_zones"]["stick"], float)

    def test_invalid_string_kept_as_string_when_original_is_float(self, state):
        state.working_config = {"dead_zones": {"stick": 0.15}}
        state.dz_entries = {("dead_zones", "stick"): mock_entry("not_a_number")}
        state.flush_dead_zones()
        assert state.working_config["dead_zones"]["stick"] == "not_a_number"

    def test_string_original_kept_as_string(self, state):
        # When the YAML value was already a string, no float conversion is attempted.
        state.working_config = {"dead_zones": {"stick": "0.15"}}
        state.dz_entries = {("dead_zones", "stick"): mock_entry("0.20")}
        state.flush_dead_zones()
        assert state.working_config["dead_zones"]["stick"] == "0.20"
        assert isinstance(state.working_config["dead_zones"]["stick"], str)

    def test_multiple_entries_all_flushed(self, state):
        state.working_config = {"dead_zones": {"stick": 0.15, "throttle": 0.04}}
        state.dz_entries = {
            ("dead_zones", "stick"): mock_entry("0.20"),
            ("dead_zones", "throttle"): mock_entry("0.06"),
        }
        state.flush_dead_zones()
        assert state.working_config["dead_zones"]["stick"] == pytest.approx(0.20)
        assert state.working_config["dead_zones"]["throttle"] == pytest.approx(0.06)

    def test_whitespace_stripped_before_conversion(self, state):
        state.working_config = {"dead_zones": {"stick": 0.15}}
        state.dz_entries = {("dead_zones", "stick"): mock_entry("  0.20  ")}
        state.flush_dead_zones()
        assert state.working_config["dead_zones"]["stick"] == pytest.approx(0.20)

    def test_no_entries_leaves_config_unchanged(self, state):
        state.working_config = {"dead_zones": {"stick": 0.15}}
        state.dz_entries = {}
        state.flush_dead_zones()
        assert state.working_config["dead_zones"]["stick"] == pytest.approx(0.15)


# ---------------------------------------------------------------------------
# InputSettingsMenuState.on_confirmed
# ---------------------------------------------------------------------------


class TestOnConfirmed:
    def test_none_value_leaves_config_unchanged(self, state):
        state.active_dialog = MagicMock()
        state.working_config = {"dead_zones": {"stick": 0.15}}
        state.binding_labels = {}
        state.on_confirmed(("dead_zones", "stick"), None, None)
        assert state.working_config["dead_zones"]["stick"] == 0.15

    def test_active_dialog_cleared_regardless_of_value(self, state):
        state.active_dialog = MagicMock()
        state.working_config = {"dead_zones": {"stick": 0.15}}
        state.binding_labels = {}
        state.on_confirmed(("dead_zones", "stick"), None, None)
        assert state.active_dialog is None

    def test_new_value_updates_config(self, state):
        state.active_dialog = MagicMock()
        state.working_config = {"dead_zones": {"stick": 0.15}}
        state.binding_labels = {}
        state.on_confirmed(("dead_zones", "stick"), "button", "f1")
        assert state.working_config["dead_zones"]["stick"] == "f1"

    def test_deep_nested_path_updated(self, state):
        state.active_dialog = MagicMock()
        state.working_config = {
            "contexts": {"flight": {"keyboard": {"fire": "space"}}},
        }
        state.binding_labels = {}
        path = ("contexts", "flight", "keyboard", "fire")
        state.on_confirmed(path, "button", "f")
        assert state.working_config["contexts"]["flight"]["keyboard"]["fire"] == "f"

    def test_binding_label_updated_when_path_present(self, state):
        state.active_dialog = MagicMock()
        state.working_config = {
            "contexts": {"flight": {"keyboard": {"fire": "space"}}},
        }
        path = ("contexts", "flight", "keyboard", "fire")
        lbl = MagicMock()
        state.binding_labels = {path: lbl}
        state.on_confirmed(path, "button", "f")
        lbl.__setitem__.assert_called_once()
        key, value = lbl.__setitem__.call_args[0]
        assert key == "text"
        assert "Button" in value

    def test_binding_label_not_touched_when_path_absent(self, state):
        state.active_dialog = MagicMock()
        state.working_config = {"dead_zones": {"stick": 0.15}}
        other_lbl = MagicMock()
        state.binding_labels = {("other", "key"): other_lbl}
        state.on_confirmed(("dead_zones", "stick"), "button", "f1")
        other_lbl.__setitem__.assert_not_called()

    def test_axis_binding_label_shows_axis_prefix(self, state):
        state.active_dialog = MagicMock()
        state.edited_device = "gamepad"
        state.working_config = {
            "contexts": {"flight": {"gamepad": {"throttle": "right_trigger"}}},
        }
        path = ("contexts", "flight", "gamepad", "throttle")
        lbl = MagicMock()
        state.binding_labels = {path: lbl}
        state.on_confirmed(path, "axis", "right_trigger")
        _, value = lbl.__setitem__.call_args[0]
        assert "Axis" in value


# ---------------------------------------------------------------------------
# ChangeBindingDialog — keys only reported as raw buttons
# ---------------------------------------------------------------------------


def test_binding_dialog_captures_layout_only_keys_by_character():
    """
    A raw press of a key with no Panda3D button (é on a French keyboard) is
    captured as the character it types; other raw presses are left to the
    regular button events.
    """
    dialog = ChangeBindingDialog.__new__(ChangeBindingDialog)
    dialog.dialog = MagicMock(buttonList=[])
    dialog.newInput = ""
    dialog.newInputType = ""
    dialog.layoutOnlyKeys = {"2": "é"}

    # The general raw event's parameter is the button's name
    dialog.rawButtonPressed("1")
    assert dialog.newInput == ""

    dialog.rawButtonPressed("2")
    assert (dialog.newInputType, dialog.newInput) == ("button", "é")
