# About this build

This documentation was built on **2026-12-24 16:19 UTC** from commit 28054eb on branch main, for **xa 0.1.41** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.41) is behind the latest release on PyPI (0.1.42): `pip install xa` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 28054eb069d3908e4a97b1e3562713764972a9e3 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 51621944912                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 28054eb069d3908e4a97b1e3562713764972a9e3 (in the history of the built commit) |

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

Latest release: 0.1.42, newer than the documented version (0.1.41).

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout 28054eb069d3908e4a97b1e3562713764972a9e3
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
