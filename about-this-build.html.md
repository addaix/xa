# About this build

This documentation was built on **2026-12-21 00:19 UTC** from commit aeb9ffd on branch main, for **xa 0.1.27** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.27) is behind the latest release on PyPI (0.1.28): `pip install xa` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | aeb9ffd2de7dfe65f7bf3187f793092f3d786a7f |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 50699917483                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | aeb9ffd2de7dfe65f7bf3187f793092f3d786a7f (in the history of the built commit) |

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

Latest release: 0.1.28, newer than the documented version (0.1.27).

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout aeb9ffd2de7dfe65f7bf3187f793092f3d786a7f
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
