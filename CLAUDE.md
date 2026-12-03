# CLAUDE.md - qt-graphkit-linuxcnc

LinuxCNC HAL configurations as qt-graphkit graphs (Phase 4 of the plan in
`../qt-graphkit/docs/plan.md`). Read README.md.

| Path | What | May import |
|---|---|---|
| `qt_graphkit_linuxcnc/ini.py` | LinuxCNC INI files (#INCLUDE, repeated keys) | stdlib only |
| `qt_graphkit_linuxcnc/hal.py` | HAL files -> `HalConfig` (halcmd's commands, substitution, panels) | stdlib, ini, pins, panels |
| `qt_graphkit_linuxcnc/pins.py` | `PinCatalogue`: pin directions/types from a LinuxCNC checkout | stdlib only |
| `qt_graphkit_linuxcnc/panels.py` | GUI panel pins: widget classes + panel files (pyvcp, gladevcp, qtvcp) | stdlib, pins |
| `qt_graphkit_linuxcnc/graph.py` | `HalConfig` -> qt_graphkit `Graph` + `TYPES` | graphkit_core.model |
| `qt_graphkit_linuxcnc/source.py` | `HalSource`: read-only `GraphSource`, named queries | graphkit_core.model/.sources |
| `tests/` | own small HAL snippets; `test_linuxcnc_configs.py` reads a LinuxCNC checkout in place | |

Rules:
- Read-only. Never write to a HAL, never run halcmd against a machine (tools stay out of the
  realtime HAL).
- No Qt imports in this package (the host picks the binding); GUI checks run from
  qt-graphkit-app's venv with `PYTHONPATH` set.
- Never copy LinuxCNC source or sample configs here; reference `LinuxCNC/linuxcnc@commit:path`.
  Test snippets are written for the tests.
- Follow halcmd / inifile.cc behaviour where they define it; record a deviation in README.
- Give the user commands with `2>&1 | tee ~/claude-logs/<name>.log`.
- Run `uv run pytest` and `uv run ruff check . && uv run ruff format --check .` before committing.
