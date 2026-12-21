# About this build

This documentation was built on **2026-12-21 20:23 UTC** from commit ecd9657 on branch main, for **xa 0.1.31** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.31) is behind the latest release on PyPI (0.1.32): `pip install xa` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | ecd96571262f6590bfb272132f8cc43fdd0803ef |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 50890568626                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | ecd96571262f6590bfb272132f8cc43fdd0803ef (in the history of the built commit) |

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

Latest release: 0.1.32, newer than the documented version (0.1.31).

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout ecd96571262f6590bfb272132f8cc43fdd0803ef
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
