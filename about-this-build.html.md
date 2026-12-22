# About this build

This documentation was built on **2026-12-22 00:44 UTC** from commit b5f81cf on branch main, for **xa 0.1.37** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.37) is behind the latest release on PyPI (0.1.38): `pip install xa` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | b5f81cffa7405c08e21c4c1372f15105a6f94943 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 50937723187                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | b5f81cffa7405c08e21c4c1372f15105a6f94943 (in the history of the built commit) |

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

Latest release: 0.1.38, newer than the documented version (0.1.37).

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout b5f81cffa7405c08e21c4c1372f15105a6f94943
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
