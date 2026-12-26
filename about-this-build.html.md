# About this build

This documentation was built on **2026-12-26 04:14 UTC** from commit 32e37b7 on branch main, for **xa 0.1.59** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 32e37b770dd8b29d7e1b666bcf7d39f12c5b8deb |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 51895150068                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 32e37b770dd8b29d7e1b666bcf7d39f12c5b8deb (in the history of the built commit) |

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

Latest release: 0.1.59, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout 32e37b770dd8b29d7e1b666bcf7d39f12c5b8deb
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
