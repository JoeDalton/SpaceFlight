"""
Loading the configuration file of a model (a ship, a turret, a tractor beam):
datafiles/models/<kind>/<name>/configuration.yaml.
"""

import yaml

from space_flight import DATAFILES_PATH


def load_model_configuration(kind: str, name: str) -> dict:
    """
    Load a model's configuration file, datafiles/models/<kind>/<name>/
    configuration.yaml.

    :param kind: The kind of model, i.e. its models subdirectory ("ships",
        "turrets", "tractor_beams")
    :param name: The model's name, i.e. its configuration directory name
    :return: The configuration dictionary
    """
    filepath = DATAFILES_PATH / f"models/{kind}/{name}/configuration.yaml"
    with open(filepath, "r") as f:
        return yaml.safe_load(f)


def load_ship_configuration(ship_type: str) -> dict:
    """
    Load a ship type's configuration file.

    :param ship_type: The ship type, i.e. its configuration directory name
    :return: The configuration dictionary
    """
    return load_model_configuration("ships", ship_type)
