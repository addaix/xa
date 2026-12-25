# About this build

This documentation was built on **2026-12-25 07:33 UTC** from commit 83b4cfb on branch main, for **xa 0.1.47** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.47) is ahead of the latest release on PyPI (0.1.46): these docs describe unreleased code.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 83b4cfba0505c5ca157e08c9b627ce8dbd949847 |
| Branch              | main                                     |
| Tags at this commit | 0.1.47                                   |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 51747914088                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 6a4371a81c0940c480886e268e8c65a2640f9858 (in the history of the built commit) |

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

Latest release: 0.1.46, older than the documented version (0.1.47).

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout 83b4cfba0505c5ca157e08c9b627ce8dbd949847
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
