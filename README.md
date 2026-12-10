![GWAITH logo](logo/gwaith_name.png)

[![Unit tests](https://github.com/uk-lisa-gs/GWAITH/actions/workflows/pytest.yml/badge.svg)](https://github.com/uk-lisa-gs/GWAITH/actions/workflows/pytest.yml)
[![Code Coverage](https://qlty.sh/gh/uk-lisa-gs/projects/gwaith/coverage.svg)](https://qlty.sh/gh/uk-lisa-gs/projects/gwaith)
[![Maintainability](https://qlty.sh/gh/uk-lisa-gs/projects/gwaith/maintainability.svg)](https://qlty.sh/gh/uk-lisa-gs/projects/gwaith)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License](https://img.shields.io/github/license/uk-lisa-gs/gwaith)](LICENSE)

Gwaith (Gravitational Wave Analysis Infrastructure and Task Handler, pronounced /ɡwai̯θ/, g-why-th, Welsh for 'work') provides tools for gravitational-wave analysis pipelines.

## Running a fit through asimov

gwaith can hand the scheduling, monitoring and retrying of a global fit to
[asimov](https://github.com/etive-io/asimov). The integration is optional: gwaith itself never
imports asimov, and `import gwaith` works without it.

```bash
pip install "gwaith[asimov]"
```

See [examples/README.md](examples/README.md#run-the-example-through-asimov) for a worked example.

| gwaith | asimov | Platforms | Status |
| ------ | ------ | --------- | ------ |
| `main` | `main` (0.9 development) | Linux | Tested in CI (`asimov` workflow; allowed to fail while asimov 0.9 is in development) |
| `main` | 0.9 release | Linux | Not yet testable: 0.9 is not on PyPI. Until it is, install asimov from GitHub: `pip install "asimov @ git+https://github.com/etive-io/asimov"` and then `pip install --no-deps -e .` |
| any | 0.8 and earlier | n/a | Not supported: there are no strategy plugins |

Notes:

- **Linux only for now.** asimov depends on `htcondor`, which publishes wheels for Linux only.
  Core gwaith is not affected.
- **Licences.** gwaith's own dependencies are permissive. asimov currently requires
  `python-gitlab` (LGPL-3.0-or-later), so `gwaith[asimov]` pulls in one LGPL package.
