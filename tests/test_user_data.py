from space_flight import CONFIGURATION_PATH, SAVES_PATH, USER_DATA_PATH
from space_flight.global_architecture.user_data import ensure_user_data


def test_creates_settings_and_saves_dirs(output_dir):
    ud = output_dir / "ud"
    ensure_user_data(ud)
    assert (ud / "settings").is_dir()
    assert (ud / "saves").is_dir()


def test_paths_point_into_user_data():
    assert CONFIGURATION_PATH == USER_DATA_PATH / "settings"
    assert SAVES_PATH == USER_DATA_PATH / "saves"
