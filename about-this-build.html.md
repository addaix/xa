# About this build

This documentation was built on **2026-12-24 16:49 UTC** from commit 306459b on branch main, for **xa 0.1.45** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.45) is ahead of the latest release on PyPI (0.1.44): these docs describe unreleased code.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 306459b8dfdd304a727718e5206220779f335cc2 |
| Branch              | main                                     |
| Tags at this commit | 0.1.45                                   |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/xa             |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/xa                                                                     |
| Run          | 51627727552                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | efe2fed4434cbe18ef5ef83d091ec701f1f88983 (in the history of the built commit) |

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

Latest release: 0.1.44, older than the documented version (0.1.45).

## Reproduce

```bash
git clone https://github.com/addaix/xa && cd xa
git checkout 306459b8dfdd304a727718e5206220779f335cc2
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
