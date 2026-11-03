"""gwaith works without asimov: only gwaith.asimov, which asimov loads, imports it.

The test blocks the import of asimov in a fresh process, so it means the same whether or not
asimov is installed where it is run.
"""
import subprocess
import sys

# Everything the example workflow uses, from the package to the commands.
MODULES = [
    "gwaith",
    "gwaith.config",
    "gwaith.io",
    "gwaith.types",
    "gwaith.utils",
    "gwaith.workflow",
    "gwaith.workflow.exporters",
    "gwaith.subtraction",
    "tools.examples.common",
    "tools.examples.fit_sine",
    "tools.examples.fit_offset",
    "tools.examples.fit_sine_gaussian",
    "tools.examples.estimate_psd",
    "tools.subtraction.subtract_signals",
    "tools.workflow.consolidate_params",
    "tools.workflow.build_global_fit_workflow",
]

BLOCK = """
import sys

class NoAsimov:
    def find_spec(self, name, path=None, target=None):
        if name == "asimov" or name.startswith("asimov."):
            raise ModuleNotFoundError("No module named 'asimov' (blocked by the test)", name=name)

sys.meta_path.insert(0, NoAsimov())
"""


def run(code):
    return subprocess.run(
        [sys.executable, "-c", BLOCK + code], capture_output=True, text=True, timeout=120
    )


def test_gwaith_and_its_tools_import_without_asimov():
    result = run(
        "import importlib\n"
        f"for name in {MODULES!r}:\n"
        "    importlib.import_module(name)\n"
        "loaded = sorted(m for m in sys.modules if m == 'asimov' or m.startswith('asimov.'))\n"
        "assert not loaded, loaded\n"
    )
    assert result.returncode == 0, result.stderr[-800:]


def test_the_asimov_integration_fails_as_an_import_error_so_that_asimov_can_skip_it():
    """asimov warns about a plugin it cannot load and goes on; any other error might not be handled."""
    result = run(
        "try:\n"
        "    import gwaith.asimov\n"
        "except ImportError as error:\n"
        "    print('ImportError:', error)\n"
        "else:\n"
        "    raise SystemExit('gwaith.asimov imported without asimov')\n"
    )
    assert result.returncode == 0, result.stderr[-800:]
    assert "ImportError" in result.stdout
