"""YAML configuration interface for GWAITH."""

import logging
import re
from pathlib import Path
from typing import Any

import yaml


class ConfigLoader(yaml.SafeLoader):
    """A YAML loader which reads every scalar as a string, and a missing value as ``""``.

    gwaith's configuration is all strings (interpolation works on the text, and
    options become words of a command line), so ``1e-5`` or ``false`` must stay as
    they were written.

    This is a loader of its own. It used to be PyYAML's own ``SafeLoader`` which was
    changed, as a side effect of importing this module. That is harmless in gwaith's
    own commands, but not in another program which loads gwaith's configuration, such
    as asimov with the gwaith plugin: it was given strings for all of its own YAML.
    """


# 1. Completely clear the implicit resolvers for everything except what we want
# (which is basically nothing). This prevents anything from being seen as
# something which is not a string.
ConfigLoader.yaml_implicit_resolvers = {}

# 2. Add back ONLY the string resolver as a catch-all
ConfigLoader.add_implicit_resolver("tag:yaml.org,2002:str", re.compile(r".*"), None)

# 3. If the value is missing, give back an empty string rather than None
ConfigLoader.add_constructor("tag:yaml.org,2002:null", lambda loader, node: "")


logger = logging.getLogger("gwaith.config.yaml")


def load_yaml_data(path: str | Path) -> dict[str, Any]:
    """Load a YAML config file into a dictionary of strings."""
    p = Path(path)
    logger.info(f"Loading YAML Config from: {p}")
    with p.open("r", encoding="utf-8") as f:
        data = yaml.load(f, Loader=ConfigLoader) or {}
    return data


def write_yaml_data(data: dict[str, Any], output_path: str | Path) -> None:
    """Write config data to a YAML file."""
    p = Path(output_path)
    logger.info(f"Writing YAML Config to: {p}")
    with p.open("w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, default_flow_style=False)

__all__ = ["load_yaml_data", "write_yaml_data"]
