# About this build

This documentation was built on **2026-12-24 06:16 UTC** from commit de133d3 on branch main, for **xa 0.1.38** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.38) is behind the latest release on PyPI (0.1.39): `pip install xa` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | de133d33f70fcf23974ecbc51d705a424a1e76c6 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 51524683027                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | de133d33f70fcf23974ecbc51d705a424a1e76c6 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.32  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                           |
|---------------|---------------------------|
| theme         | auto (Sphinx theme furo)  |
| accent        | #93342a                   |
| api_generator | autosummary               |
| ignore        | tests/, scrap/, examples/ |
| agent_outputs | true                      |
| aggregates    | md                        |
| ai_artifacts  | true                      |

## Package on PyPI

Latest release: 0.1.39, newer than the documented version (0.1.38).

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout de133d33f70fcf23974ecbc51d705a424a1e76c6
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
