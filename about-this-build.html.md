# About this build

This documentation was built on **2026-12-25 23:29 UTC** from commit 82ca297 on branch main, for **xa 0.1.56** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.56) is behind the latest release on PyPI (0.1.57): `pip install xa` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 82ca2972e22c41ea72bb4d855d063e786c0a7386 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 51864162464                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 82ca2972e22c41ea72bb4d855d063e786c0a7386 (in the history of the built commit) |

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

Latest release: 0.1.57, newer than the documented version (0.1.56).

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout 82ca2972e22c41ea72bb4d855d063e786c0a7386
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
