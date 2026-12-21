"""Creation of the folder holding every user-written file (settings, saves)."""

from pathlib import Path

from space_flight import USER_DATA_PATH


def ensure_user_data(user_data: Path = USER_DATA_PATH) -> None:
    """
    Creates the settings and saves folders under *user_data*.
    """
    (user_data / "settings").mkdir(parents=True, exist_ok=True)
    (user_data / "saves").mkdir(parents=True, exist_ok=True)
