# About this build

This documentation was built on **2026-12-22 00:26 UTC** from commit 8ebdcb9 on branch main, for **xa 0.1.37** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.37) is ahead of the latest release on PyPI (0.1.36): these docs describe unreleased code.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 8ebdcb9d5024cacb876425cd917fbeb86fed8174 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 50934590292                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 6fa6787c16e76698c2b28b9111ee70e7d660d5ca (in the history of the built commit) |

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

Latest release: 0.1.36, older than the documented version (0.1.37).

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout 8ebdcb9d5024cacb876425cd917fbeb86fed8174
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
