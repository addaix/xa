# About this build

This documentation was built on **2026-12-21 23:18 UTC** from commit 36a8a3a on branch main, for **xa 0.1.33** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.33) is behind the latest release on PyPI (0.1.34): `pip install xa` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 36a8a3af4960ee150a5e286b6c8130dd324ed8b8 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 50923372852                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 36a8a3af4960ee150a5e286b6c8130dd324ed8b8 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.26  |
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

Latest release: 0.1.34, newer than the documented version (0.1.33).

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout 36a8a3af4960ee150a5e286b6c8130dd324ed8b8
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
