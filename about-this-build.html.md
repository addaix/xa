# About this build

This documentation was built on **2026-12-21 18:41 UTC** from commit f110bf8 on branch main, for **xa 0.1.31** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | f110bf8324928d2bc9ecf4c8607d79fed34e6e7a |
| Branch              | main                                     |
| Tags at this commit | 0.1.31                                   |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 50871644273                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | ac10559912d2e6d9f26674893b2e85042057de4d (in the history of the built commit) |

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

Latest release: 0.1.31, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout f110bf8324928d2bc9ecf4c8607d79fed34e6e7a
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
