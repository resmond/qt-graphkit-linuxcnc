# qt-graphkit-linuxcnc

LinuxCNC HAL configurations as [qt-graphkit](https://github.com/resmond/qt-graphkit) graphs:
Phase 4 of the qt-graphkit plan ("Graph UI Component: Design and Task List").

This first part reads a configuration **from its files**, the way `halcmd -f` would build it, with
no LinuxCNC installed and nothing executed. A later part reads a running HAL through LinuxCNC's
`hal` module and checks the PyQt5 (2.9) / PyQt6 (master) bindings, in a LinuxCNC VM.

```python
from qt_graphkit_linuxcnc import HalSource

source = HalSource.from_ini(
    "~/linuxcnc/configs/mill/mill.ini",
    hallib="~/src/linuxcnc/lib/hallib",
    pins="~/src/linuxcnc",  # pin directions and types from a LinuxCNC checkout (optional)
)
widget.set_source(source)  # a qt_graphkit GraphWidget
widget.load(named="thread", params={"name": "servo-thread"})
source.config.warnings  # what could not be read, with file:line
```

## The graph

| Node | From | Example id |
|---|---|---|
| Module | `loadrt` / `loadusr` | `mod:pid` (label `loadrt pid`) |
| Component | instances from `count=` / `names=` / `num_chan=`, or inferred from pin names | `inst:pid.0` |
| Pin | pins and parameters the files mention (`net`, `setp`, `linksp`) | `pin:pid.0.Pgain` |
| Signal | `net`, `newsig`, `sets` | `sig:Xpos-cmd` |
| Thread | `addf` targets; motmod's `servo_period_nsec` / `base_period_nsec`; `threads` | `thr:servo-thread` |
| Function | `addf`, in execution order | `fn:pid.0.do-pid-calcs` (label ends in `()`) |

Edges: `LOADS` module→component, `HAS_PIN` component→pin, `DRIVES` pin→signal (the pin writes
it), `FEEDS` signal→pin (the pin reads it), `LINKS` pin→signal (direction not stated, or
`<=>`), `PROVIDES` component→function, `RUNS` thread→function (`order`, 1 = first). Every node
has `defined_at` (`file:line`).

Named queries: `overview` (components and threads, no pins), `everything`, `signal`,
`component`, `thread`, `pin` (each with `name`).

## Pin directions (`pins=`)

HAL ignores the arrows in a `net` line (halcmd removes them before running it); the pins decide.
Given a LinuxCNC source checkout, a `PinCatalogue` reads the components' own definitions in
place (0.4 s, nothing copied): `.comp` files, the pin-creating calls in C/C++ (motion, halui,
iocontrol, hostmot2, pid, ...) and Python components. Pins then carry `direction` and `type`,
every link is drawn writer -> signal -> readers (`known_by: "pin definition"`), and what HAL would
refuse is warned about: two output pins on one signal, mixed pin types. Without a catalogue, or
for pins it does not know, the arrows are the hint (`known_by: "net arrow"`): with `=>` the
first pin writes, with `<=` the last.

GUI panels make pins too, and the configuration says which panels run: `[DISPLAY] PYVCP`,
`GLADEVCP`, `EMBED_TAB_COMMAND`, `DISPLAY = qtvcp <screen>`, and `loadusr gladevcp|qtvcp|pyvcp`
in HAL files. Their widgets' pins come from the panel file (pyvcp XML, GtkBuilder, Qt Designer)
and the toolkit's widget classes in the checkout (base classes included), named as each tool
does: prefix `-c NAME`, else the file's basename (pyvcp: `pyvcp`; AXIS's GLADEVCP: `gladevcp`).
A qtvcp screen's `<name>_handler.py` adds the pins it creates by literal name.

On LinuxCNC 187b6c4's 318 sample configs: 95.8% of pins get a direction, 1.9% of links stay
undirected, and no HAL-refusal warning is raised (they are all working configs). What is left:
pins created under computed names (gmoccapy's message pins, some kinematics modules).

## What files cannot tell

- a component's other pins (only mentioned ones appear): the running HAL has them (the later
  live source);
- Tcl HAL files (`.tcl`) are skipped with a warning.

How lines are read follows LinuxCNC (referenced at `LinuxCNC/linuxcnc@187b6c4`):
`src/hal/utils/halcmd.c` `replace_vars` (`$VAR`, `$(VAR)`, `[SECTION]KEY`, `[SECTION](KEY)`),
`src/emc/ini/inifile.cc` (`#INCLUDE`, continuations), and the `linuxcnc` script's order of
`[HAL]` `HALFILE`, `HALCMD`, `POSTGUI_HALFILE`.

## Development

```bash
uv sync
uv run pytest            # unit tests; plus every sample config of a LinuxCNC checkout
                         # (~/src/linuxcnc or $LINUXCNC_SRC; skipped without one)
uv run ruff check . && uv run ruff format --check .
```

The venv has no Qt binding (qt-graphkit leaves it to the host); to look at a configuration, run
it from qt-graphkit-app's venv with `PYTHONPATH=~/src/qt-graphkit-linuxcnc`.

Read-only by design: tools stay out of a machine's realtime HAL (no `setp`, `net` or halcmd against
a running machine). Licence: LGPL-2.1-or-later. No LinuxCNC source is copied here.
