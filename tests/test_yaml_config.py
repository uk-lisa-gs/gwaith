"""gwaith reads its configuration as strings, without changing how PyYAML reads anything else.

It used to change PyYAML itself, as a side effect of importing gwaith.config. That is
harmless in gwaith's own commands but not in a program which loads gwaith's configuration
as a plugin: asimov was given strings for all of its own YAML.
"""
import subprocess
import sys

import yaml

from gwaith.config.yaml_config import load_yaml_data

TEXT = "rounds: 12\nverbose: false\nf-low: 1e-5\nempty:\nitems: [1, 2]\nnested:\n  x: 3.5\n"


def test_configuration_is_read_as_strings(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(TEXT)
    assert load_yaml_data(path) == {
        "rounds": "12",
        "verbose": "false",
        "f-low": "1e-5",
        "empty": "",
        "items": ["1", "2"],
        "nested": {"x": "3.5"},
    }


def test_an_empty_file_is_an_empty_configuration(tmp_path):
    path = tmp_path / "empty.yaml"
    path.write_text("")
    assert load_yaml_data(path) == {}


def test_other_yaml_is_read_as_yaml_is():
    assert yaml.safe_load("a: 1\nb: false\nc:\nd: 1e-5\n") == {"a": 1, "b": False, "c": None, "d": "1e-5"}


def test_loading_a_configuration_does_not_change_how_pyyaml_reads_anything_else():
    """In a fresh process, so that nothing earlier in this one can have changed it."""
    script = (
        "import tempfile, yaml\n"
        "import gwaith.config\n"
        "from gwaith.config.yaml_config import load_yaml_data\n"
        "with tempfile.NamedTemporaryFile('w', suffix='.yaml', delete=False) as f:\n"
        "    f.write('a: 1\\n')\n"
        "assert load_yaml_data(f.name) == {'a': '1'}\n"
        "assert yaml.safe_load('a: 1\\nb: false\\nc:\\n') == {'a': 1, 'b': False, 'c': None}, 'PyYAML was changed'\n"
    )
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-600:]
