"""Read a LinuxCNC HAL configuration from its files: what ``halcmd -f`` would build, without
LinuxCNC (no realtime, no ``hal`` module; nothing is executed).

What a configuration is made of (halcmd's commands, LinuxCNC 2.9 / master):
  loadrt comp [args]          a realtime module; instances from count= / names= / num_chan=
  loadusr [-W|-Wn name] prog  a userspace component
  net sig [pin [=>|<=|<=>] pin ...]   connect pins through a signal (halcmd drops the
                              arrows before running it, src/hal/utils/halcmd.c A_REMOVE_ARROWS:
                              the pins' own directions decide; arrows are only a hint here)
  linksp sig pin / linkps pin sig / unlinkp pin   older forms of net, and unlinking
  newsig sig type / delsig sig / sets sig value   signals
  setp pin-or-param value     a value (pins and parameters are both "pins" here)
  addf funct thread [pos]     a function into a thread, in order
  source file                 another HAL file
Lines are substituted as halcmd does (src/hal/utils/halcmd.c, replace_vars): ``$VAR``,
``$(VAR)``, ``[SECTION]KEY``, ``[SECTION](KEY)``; a trailing backslash continues a line and
``#`` starts a comment.

The pins of a component are only those the files mention. Their directions and types come
from a ``PinCatalogue`` (built from a LinuxCNC source checkout, ``pins.py``) when one is given:
every pin it knows gets its real direction (arrows notwithstanding: HAL ignores them), and
what HAL would refuse is warned about (two output pins on a signal, mixed pin types). Without
a catalogue, or for pins it does not know, the arrows are the hint: with ``=>`` the first pin
writes, with ``<=`` the last. Each item records where it was
defined (``file:line``).

From an INI file, ``load_ini`` reads [HAL] HALFILE (in order), HALCMD, then POSTGUI_HALFILE,
as the ``linuxcnc`` script does. ``LIB:name`` resolves in ``hallib`` (LinuxCNC's lib/hallib).
Tcl HAL files (``.tcl``) are skipped with a warning.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from qt_graphkit_linuxcnc.ini import IniFile, read_ini
from qt_graphkit_linuxcnc.pins import PinCatalogue

ARROWS = ("=>", "<=", "<=>")
WRITES, READS, BOTH, UNKNOWN = "writes", "reads", "both", "unknown"

# Instances that LinuxCNC's parts create under names other than the module's: the module
# a pin prefix belongs to (motion's pins come from motmod; halui and iocontrol are started by
# the linuxcnc script, not by a HAL file).
PREFIX_MODULE = {
    "motion": "motmod",
    "joint": "motmod",
    "axis": "motmod",
    "spindle": "motmod",
}


@dataclass
class Module:
    name: str
    kind: str  # "rt" | "usr"
    args: str
    at: str
    instances: list[str] = field(default_factory=list)


@dataclass
class Instance:
    name: str
    module: str | None
    inferred: bool  # True: known from pin/function names only
    at: str


@dataclass
class Pin:
    name: str
    instance: str | None
    value: str | None = None  # from setp
    at: str = ""
    direction: str | None = None  # in | out | io (pins), r | rw (parameters): the catalogue
    type: str | None = None  # bit | float | s32 | u32 | s64 | u64 | port: the catalogue
    defined_in: str | None = None  # the LinuxCNC source file that creates it


@dataclass
class Signal:
    name: str
    type: str | None = None  # from newsig
    value: str | None = None  # from sets
    at: str = ""
    pins: dict[str, str] = field(default_factory=dict)  # pin name -> WRITES/READS/BOTH/UNKNOWN
    arrows: set[str] = field(default_factory=set)  # pins whose role only the arrows gave


@dataclass
class Function:
    name: str
    instance: str | None
    thread: str
    at: str


@dataclass
class Thread:
    name: str
    period_ns: str | None = None
    at: str = ""
    functions: list[str] = field(default_factory=list)  # in execution order


@dataclass
class Panel:
    """A GUI panel or screen whose widgets make pins (pyvcp, gladevcp, qtvcp)."""

    kit: str  # pyvcp | gladevcp | qtvcp
    name: str  # a file (led.xml, panel.ui) or a qtvcp screen/panel name (qtdragon)
    prefix: str  # the HAL component name: pins are <prefix>.<widget>
    base: Path | None  # where a relative file is
    at: str
    screen: bool = False  # a qtvcp screen (DISPLAY = qtvcp <name>), not a panel


PANEL_KITS = ("pyvcp", "gladevcp", "qtvcp")
VALUE_OPTIONS = {"-c", "-g", "-H", "-u", "-U", "-x", "-t", "-o", "-i", "-p", "-q", "-m"}


def panel_of(words: list[str], at: str, base: Path | None, default_prefix: str | None = None):
    """A Panel from a command line (``gladevcp -c x -x {XID} f.ui``, ``halcmd loadusr -Wn n
    qtvcp sim_panel``); None if it runs no panel program. The component name is -c, else (as
    gladevcp and qtvcp do) the file's basename; pyvcp's is "pyvcp"."""
    kit_at = next((i for i, w in enumerate(words) if Path(w).name in PANEL_KITS), None)
    if kit_at is None:
        return None
    kit, args = Path(words[kit_at]).name, words[kit_at + 1 :]
    prefix, positional, i = None, [], 0
    while i < len(args):
        if args[i] in VALUE_OPTIONS:
            if args[i] == "-c" and i + 1 < len(args):
                prefix = args[i + 1]
            i += 2
            continue
        if not args[i].startswith("-"):
            positional.append(args[i])
        i += 1
    if not positional:
        return None
    name = positional[-1]
    default = "pyvcp" if kit == "pyvcp" else (default_prefix or Path(name).stem)
    return Panel(kit, name, prefix or default, base, at)


@dataclass
class HalConfig:
    name: str = ""
    files: list[str] = field(default_factory=list)  # in the order read
    modules: dict[str, Module] = field(default_factory=dict)
    instances: dict[str, Instance] = field(default_factory=dict)
    pins: dict[str, Pin] = field(default_factory=dict)
    signals: dict[str, Signal] = field(default_factory=dict)
    threads: dict[str, Thread] = field(default_factory=dict)
    functions: dict[str, Function] = field(default_factory=dict)
    panels: list[Panel] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    # ---- owners --------------------------------------------------------------------------
    def owner_of(self, name: str, at: str) -> str | None:
        """The instance a pin or function belongs to: the longest known instance name that
        prefixes it, else inferred from the name (``joint.0.x`` -> ``joint.0``, ``halui.x`` ->
        ``halui``). None for a name without a dot (e.g. motion-controller)."""
        if name in self.instances:  # a one-function component names it after the instance
            return name
        parts = name.split(".")
        for n in range(len(parts) - 1, 0, -1):
            prefix = ".".join(parts[:n])
            if prefix in self.instances:
                return prefix
        if len(parts) < 2:
            root = name.split("-")[0]  # motion-controller, motion-command-handler
            if root != name and (root in self.instances or root in PREFIX_MODULE):
                self._add_instance(root, self._module_for(root), inferred=True, at=at)
                return root
            return None
        if len(parts) == 2 and parts[1].isdigit():
            prefix = name  # "comp.N": a one-function component's function is its instance's name
        else:
            n = 2 if len(parts) >= 3 and parts[1].isdigit() else 1
            prefix = ".".join(parts[:n])
        self._add_instance(prefix, self._module_for(parts[0]), inferred=True, at=at)
        return prefix

    def _module_for(self, root: str) -> str | None:
        if root in self.modules:
            return root
        for (
            m
        ) in self.modules:  # halcompile names instances with dashes: estop_latch -> estop-latch.0
            if m.replace("_", "-") == root:
                return m
        module = PREFIX_MODULE.get(root)
        if module in self.modules:
            return module
        # hostmot2 boards (hm2_5i25.0) come from hm2_pci / hm2_eth / ... modules. No looser
        # prefix match: raster-programmer (a Python part) is not the raster module.
        if root.startswith("hm2_"):
            return next((m for m in self.modules if m.startswith("hm2_")), None)
        return None

    def _add_instance(self, name: str, module: str | None, inferred: bool, at: str) -> None:
        if name in self.instances:
            return
        self.instances[name] = Instance(name, module, inferred, at)
        if module is not None and name not in self.modules[module].instances:
            self.modules[module].instances.append(name)

    def pin(self, name: str, at: str) -> Pin:
        if name not in self.pins:
            self.pins[name] = Pin(name, self.owner_of(name, at), at=at)
        return self.pins[name]

    def signal(self, name: str, at: str) -> Signal:
        if name not in self.signals:
            self.signals[name] = Signal(name, at=at)
        return self.signals[name]

    def thread(self, name: str, at: str, period_ns: str | None = None) -> Thread:
        if name not in self.threads:
            self.threads[name] = Thread(name, period_ns, at)
        elif period_ns and not self.threads[name].period_ns:
            self.threads[name].period_ns = period_ns
        return self.threads[name]


# ---- pin directions -------------------------------------------------------------------------
ROLE_OF = {"out": WRITES, "in": READS, "io": BOTH}


def apply_pins(config: HalConfig, catalogue: PinCatalogue) -> None:
    """Directions and types from the catalogue (GUI panels' widgets first); roles for nets
    without arrows; warnings for what HAL would refuse."""
    panel = _panel_pins(config, catalogue)
    for pin in config.pins.values():
        inst = config.instances.get(pin.instance) if pin.instance else None
        info = panel.get(pin.name) or catalogue.lookup(
            pin.name, pin.instance, inst.module if inst else None
        )
        if info is not None:
            pin.direction, pin.type, pin.defined_in = info.direction, info.type or None, info.origin
    for sig in config.signals.values():
        for name in list(sig.pins):
            known = ROLE_OF.get(config.pins[name].direction or "")
            if known is not None:  # the pin decides, as in HAL; the arrow was only a hint
                sig.pins[name] = known
                sig.arrows.discard(name)
        writers = [p for p, r in sig.pins.items() if config.pins[p].direction == "out"]
        if len(writers) > 1:
            config.warnings.append(
                f"{sig.at}: signal {sig.name} has {len(writers)} output pins: {', '.join(writers)}"
            )
        types = {config.pins[p].type for p in sig.pins} - {None}
        if len(types) > 1:
            config.warnings.append(f"{sig.at}: signal {sig.name} mixes pin types {sorted(types)}")
        elif types and sig.type is None:
            sig.type = types.pop()


def find_panel(panel: Panel, root: Path | None) -> Path | None:
    """The panel's file: as given (relative to its config), else a qtvcp screen or panel by
    name in the config's qtvcp/ folder or the checkout's share/qtvcp/."""
    name = Path(panel.name).expanduser()
    candidates = [name] if name.is_absolute() else []
    if panel.base is not None and not name.is_absolute():
        candidates.append(panel.base / name)
    if panel.kit == "qtvcp" and name.suffix in ("", ".ui"):
        stem = name.stem  # "sim_panel" or "sim_panel.ui": share/qtvcp/panels/sim_panel/
        kinds = ("screens", "panels") if panel.screen else ("panels", "screens")
        for base in (panel.base, root / "share" if root else None):
            if base is not None:
                candidates += [base / "qtvcp" / k / stem / f"{stem}.ui" for k in kinds]
                candidates.append(base / f"{stem}.ui")
    return next((c for c in candidates if c.is_file()), None)


def _panel_pins(config: HalConfig, catalogue: PinCatalogue) -> dict:
    from qt_graphkit_linuxcnc.panels import panel_pins

    out: dict = {}
    if catalogue.widgets is None:
        return out
    for panel in config.panels:
        path = find_panel(panel, catalogue.root)
        if path is None:
            config.warnings.append(f"{panel.at}: {panel.kit} panel not found: {panel.name}")
            continue
        try:
            out.update(panel_pins(panel.kit, path, panel.prefix, catalogue.widgets))
        except ValueError as exc:
            config.warnings.append(f"{panel.at}: {exc}")
    return out


# ---- substitution and lines ------------------------------------------------------------
_VAR = re.compile(
    r"\$\((?P<penv>[^)]*)\)|\$(?P<env>[A-Za-z_][A-Za-z0-9_]*)"
    r"|\[(?P<sec>[^\]]+)\]\((?P<pkey>[^)]*)\)|\[(?P<sec2>[^\]]+)\](?P<key>[^\s\[]+)"
)


def substitute(line: str, ini: IniFile | None, env: Mapping[str, str], warn) -> str:
    def repl(m: re.Match) -> str:
        if m.group("penv") is not None or m.group("env") is not None:
            name = m.group("penv") if m.group("penv") is not None else m.group("env")
            if name in env:
                return env[name]
            warn(f"environment variable {name!r} not set")
            return m.group(0)
        section = m.group("sec") or m.group("sec2")
        key = m.group("pkey") if m.group("pkey") is not None else m.group("key")
        value = ini.get(section, key) if ini is not None else None
        if value is None:
            warn(f"INI value [{section}]{key} not found")
            return m.group(0)
        return value

    return _VAR.sub(repl, line)


def logical_lines(text: str) -> Iterable[tuple[int, str]]:
    """(first line number, text) with comments removed and backslash continuations joined."""
    buf, start = "", 0
    for n, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"(^|\s)#.*$", "", raw).rstrip()
        if not buf:
            start = n
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        buf += line
        if buf.strip():
            yield start, buf.strip()
        buf = ""
    if buf.strip():
        yield start, buf.strip()


def split(line: str) -> list[str]:
    try:
        return shlex.split(line, posix=True)
    except ValueError:
        return line.split()


# ---- the reader --------------------------------------------------------------------------
class HalReader:
    def __init__(
        self,
        ini: IniFile | None = None,
        env: Mapping[str, str] | None = None,
        hallib: str | Path | None = None,
        config: HalConfig | None = None,
    ) -> None:
        self.ini = ini
        self.env = dict(os.environ if env is None else env)
        if ini is not None:
            self.env.setdefault("INI_FILE_NAME", str(ini.path))
            self.env.setdefault("CONFIG_DIR", str(ini.directory))
        self.hallib = Path(hallib).expanduser() if hallib else None
        self.config = config or HalConfig()
        self._depth = 0
        self._base: Path | None = ini.directory if ini is not None else None

    # files ----------------------------------------------------------------------------------
    def resolve(self, name: str, base: Path | None) -> Path | None:
        if name.startswith("LIB:"):
            path = self.hallib / name[4:] if self.hallib else None
            return path if path is not None and path.is_file() else None
        p = Path(name).expanduser()
        candidates = [p] if p.is_absolute() else []
        if not p.is_absolute():
            candidates += [d / p for d in (base, self.ini.directory if self.ini else None) if d]
            candidates += [self.hallib / p] if self.hallib else []
        return next((c for c in candidates if c.is_file()), None)

    def read_file(self, name: str | Path, base: Path | None = None) -> None:
        if str(name).endswith(".tcl"):
            self.config.warnings.append(f"{Path(str(name)).name}: Tcl HAL file skipped (not read)")
            return
        path = self.resolve(str(name), base)
        if path is None:
            self.config.warnings.append(f"HAL file not found: {name}")
            return
        if self._depth > 16:
            self.config.warnings.append(f"{path.name}: sourced too deeply, skipped")
            return
        self.config.files.append(str(path))
        self._depth += 1
        outer, self._base = self._base, path.parent
        try:
            for n, line in logical_lines(path.read_text(errors="replace")):
                self.command(line, f"{path.name}:{n}", path.parent)
        finally:
            self._depth -= 1
            self._base = outer

    # commands -------------------------------------------------------------------------------
    def command(self, line: str, at: str, base: Path | None = None) -> None:
        def warn(msg: str) -> None:
            self.config.warnings.append(f"{at}: {msg}")

        words = split(substitute(line, self.ini, self.env, warn))
        if not words:
            return
        cmd, args = words[0], words[1:]
        handler = getattr(self, f"_cmd_{cmd}", None)
        if handler is None:
            if cmd not in (
                "show",
                "start",
                "stop",
                "waitusr",
                "help",
                "echo",
                "unecho",
                "list",
                "save",
                "status",
                "lock",
                "unlock",
                "ptype",
                "stype",
                "gettype",
                "getp",
                "gets",
                "print",
                "loadusr_wait",
            ):
                warn(f"unknown command {cmd!r}")
            return
        try:
            if cmd == "source":
                handler(args, at, base)
            else:
                handler(args, at)
        except (IndexError, ValueError) as exc:
            warn(f"{cmd}: cannot read {' '.join(args)!r} ({exc})")

    def _cmd_loadrt(self, args: list[str], at: str) -> None:
        c = self.config
        name = args[0]
        params = dict(a.split("=", 1) for a in args[1:] if "=" in a)
        module = c.modules.get(name) or Module(name, "rt", " ".join(args[1:]), at)
        c.modules[name] = module
        if "names" in params:
            names = [n for n in params["names"].split(",") if n]
        elif "count" in params:
            names = [f"{name}.{i}" for i in range(int(params["count"]))]
        elif "num_chan" in params:
            names = [f"{name}.{i}" for i in range(int(params["num_chan"].split(",")[0]))]
        else:
            names = []  # known later from the pins and functions it provides
        for n in names:
            c._add_instance(n, name, inferred=False, at=at)
        if name == "motmod":
            for key, thread in (
                ("base_period_nsec", "base-thread"),
                ("servo_period_nsec", "servo-thread"),
            ):
                if params.get(key, "0") not in ("0", ""):
                    c.thread(thread, at, params[key])
        if name == "threads":
            for i in range(1, 4):
                if f"name{i}" in params:
                    c.thread(params[f"name{i}"], at, params.get(f"period{i}"))

    def _cmd_loadusr(self, args: list[str], at: str) -> None:
        name = None
        rest = list(args)
        while rest and rest[0].startswith("-"):
            opt = rest.pop(0)
            if opt in ("-Wn", "-n") and rest:
                name = rest.pop(0)
        if not rest:
            raise ValueError("no program")
        program = Path(rest[0]).name
        if program in PANEL_KITS:
            panel = panel_of(rest, at, self._base)
            if panel is not None:
                self.config.panels.append(panel)
        name = name or program
        c = self.config
        c.modules.setdefault(program, Module(program, "usr", " ".join(rest[1:]), at))
        c._add_instance(name, program, inferred=False, at=at)

    def _cmd_net(self, args: list[str], at: str) -> None:
        sig = self.config.signal(args[0], at)
        items = args[1:]
        pins = [t for t in items if t not in ARROWS]
        # a hint only (HAL ignores arrows): "a => b c" a writes; "a <= b <= c" c writes
        if "=>" in items and pins:
            roles = {p: WRITES if i == 0 else READS for i, p in enumerate(pins)}
        elif "<=" in items and pins:
            roles = {p: WRITES if i == len(pins) - 1 else READS for i, p in enumerate(pins)}
        elif "<=>" in items:
            roles = dict.fromkeys(pins, BOTH)
        else:
            roles = dict.fromkeys(pins, UNKNOWN)
        for p, role in roles.items():
            self.config.pin(p, at)
            sig.pins[p] = role
            if role != UNKNOWN:
                sig.arrows.add(p)

    def _cmd_linksp(self, args: list[str], at: str) -> None:
        args = [a for a in args if a not in ARROWS]  # as halcmd: "linksp sig <= pin"
        self.config.pin(args[1], at)
        self.config.signal(args[0], at).pins[args[1]] = UNKNOWN

    def _cmd_linkps(self, args: list[str], at: str) -> None:
        args = [a for a in args if a not in ARROWS]
        self._cmd_linksp([args[1], args[0]], at)

    def _cmd_unlinkp(self, args: list[str], at: str) -> None:
        for sig in self.config.signals.values():
            sig.pins.pop(args[0], None)
            sig.arrows.discard(args[0])

    def _cmd_newsig(self, args: list[str], at: str) -> None:
        sig = self.config.signal(args[0], at)
        sig.type = args[1] if len(args) > 1 else None

    def _cmd_delsig(self, args: list[str], at: str) -> None:
        if args[0] == "all":
            self.config.signals.clear()
        else:
            self.config.signals.pop(args[0], None)

    def _cmd_sets(self, args: list[str], at: str) -> None:
        self.config.signal(args[0], at).value = args[1]

    def _cmd_setp(self, args: list[str], at: str) -> None:
        self.config.pin(args[0], at).value = args[1]

    def _cmd_addf(self, args: list[str], at: str) -> None:
        name, thread_name = args[0], args[1]
        c = self.config
        thread = c.thread(thread_name, at)
        if name in thread.functions:
            thread.functions.remove(name)
        pos = int(args[2]) if len(args) > 2 else -1
        if pos > 0:
            thread.functions.insert(pos - 1, name)
        elif pos == -1 or pos == 0:
            thread.functions.append(name)
        else:  # negative: counted from the end
            thread.functions.insert(len(thread.functions) + pos + 1, name)
        c.functions[name] = Function(name, c.owner_of(name, at), thread_name, at)

    def _cmd_source(self, args: list[str], at: str, base: Path | None) -> None:
        self.read_file(args[0], base)


def load_files(
    paths: Iterable[str | Path],
    ini: IniFile | None = None,
    env: Mapping[str, str] | None = None,
    hallib: str | Path | None = None,
    pins: PinCatalogue | None = None,
) -> HalConfig:
    reader = HalReader(ini, env, hallib)
    for p in paths:
        reader.read_file(p)
    if pins is not None:
        apply_pins(reader.config, pins)
    return reader.config


def load_ini(
    path: str | Path,
    env: Mapping[str, str] | None = None,
    hallib: str | Path | None = None,
    pins: PinCatalogue | None = None,
) -> HalConfig:
    """The HAL configuration an INI file describes: HALFILEs, HALCMDs, then POSTGUI_HALFILEs;
    with ``pins``, pin directions and types from a LinuxCNC checkout (``PinCatalogue``)."""
    ini = read_ini(path)
    reader = HalReader(ini, env, hallib)
    reader.config.name = ini.get("EMC", "MACHINE") or ini.path.stem
    reader.config.warnings.extend(ini.warnings)
    panels = reader.config.panels
    where = f"{ini.path.name}:[DISPLAY]"
    for f in ini.all("DISPLAY", "PYVCP"):
        panels.append(Panel("pyvcp", f.strip(), "pyvcp", ini.directory, where))
    for value in ini.all("DISPLAY", "GLADEVCP"):  # AXIS runs it as "gladevcp -c gladevcp ..."
        panel = panel_of(["gladevcp", *split(value)], where, ini.directory, "gladevcp")
        panels.extend([panel] if panel else [])
    for value in ini.all("DISPLAY", "EMBED_TAB_COMMAND"):
        panel = panel_of(split(value), where, ini.directory)
        panels.extend([panel] if panel else [])
    display = split(ini.get("DISPLAY", "DISPLAY") or "")
    if display[:1] == ["qtvcp"]:
        screen = panel_of(display, where, ini.directory)
        if screen is not None:
            screen.screen = True
            panels.append(screen)
    for f in ini.all("HAL", "HALFILE"):
        reader.read_file(f.split()[0], ini.directory)
    for n, cmd in enumerate(ini.all("HAL", "HALCMD"), 1):
        reader.command(cmd, f"{ini.path.name}:HALCMD {n}")
    for f in ini.all("HAL", "POSTGUI_HALFILE"):
        reader.read_file(f.split()[0], ini.directory)
    if pins is not None:
        apply_pins(reader.config, pins)
    return reader.config
