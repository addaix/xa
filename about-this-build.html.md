# About this build

This documentation was built on **2026-12-21 23:33 UTC** from commit 7961ce0 on branch main, for **xa 0.1.34** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 7961ce080b11c5c7454475eb413f5857f1f6689f |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 50925983069                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 7961ce080b11c5c7454475eb413f5857f1f6689f (in the history of the built commit) |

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

Latest release: 0.1.34, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout 7961ce080b11c5c7454475eb413f5857f1f6689f
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
