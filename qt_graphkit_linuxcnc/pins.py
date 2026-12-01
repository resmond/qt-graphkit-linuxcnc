"""Pin directions and types from a LinuxCNC source checkout (a ``PinCatalogue``).

HAL files rarely say which pin of a ``net`` writes the signal; the components do. The catalogue
reads their definitions in place (nothing is copied, and nothing is run):

  .comp files (halcompile)  ``pin in|out|io <type> <name>`` and ``param r|rw ...`` per
                            component; names as halcompile makes them (``_`` -> ``-``, a
                            ``#`` block -> a zero-padded index of that width;
                            src/hal/utils/halcompile.g ``to_hal``)
  C / C++ sources           calls that create a pin with ``HAL_IN|HAL_OUT|HAL_IO`` (or
                            halui's ``..._export_pin_IN_bool`` style) and a name with a fixed
                            first part (``joint.%d.motor-pos-cmd``, ``halui.machine.on``,
                            ``IOC0".user-enable-out"`` with ``#define IOC0 "iocontrol.0"``);
                            names starting ``%s.`` (the instance) belong to the component the
                            file is (pid.c -> pid; the hostmot2 driver directory -> hostmot2)
  Python components         ``hal.component("name")`` and ``.newpin("pin", type, dir)`` in both
                            API forms (``hal.HAL_S32, hal.HAL_IN`` / ``hal.Type.SINT, hal.Dir.IN``)

``lookup(pin, instance, module)`` answers ``Pin(direction, type)`` or None when unknown or
ambiguous. Directions: "in", "out", "io" for pins; "r", "rw" for parameters.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TYPES = {
    "bit": "bit",
    "bool": "bit",
    "float": "float",
    "real": "float",
    "s32": "s32",
    "sint": "s32",
    "u32": "u32",
    "uint": "u32",
    "s64": "s64",
    "u64": "u64",
    "port": "port",
}


@dataclass(frozen=True)
class PinInfo:
    direction: str  # in | out | io | r | rw
    type: str  # bit | float | s32 | u32 | s64 | u64 | port | "" (unknown)
    origin: str  # where it is defined, relative to the checkout

    @property
    def is_param(self) -> bool:
        return self.direction in ("r", "rw")


@dataclass
class PinCatalogue:
    root: Path | None = None
    commit: str = ""
    # component (module) name -> [(suffix regex, info)]; suffix = the part after "<instance>."
    by_component: dict[str, list[tuple[re.Pattern, PinInfo]]] = field(default_factory=dict)
    # whole pin names with a fixed first part (C sources): [(name regex, info)]
    by_name: list[tuple[re.Pattern, PinInfo]] = field(default_factory=list)
    skipped: int = 0  # C pin names that could not be placed (no fixed part, no component)
    widgets: Any = None  # panels.WidgetClasses: GUI panel widgets (pyvcp, gladevcp, qtvcp)

    def lookup(self, pin: str, instance: str | None, module: str | None) -> PinInfo | None:
        found: set[PinInfo] = set()
        if instance is not None and pin.startswith(instance + "."):
            suffix = pin[len(instance) + 1 :]
            # the module when known; else the instance's own name (names=, or a userspace part)
            comps = [module] if module else [instance, instance.split(".")[0]]
            if any(c and c.startswith(("hm2_", "hostmot2")) for c in comps):
                comps.append("hostmot2")  # boards (hm2_5i25.0) of the hostmot2 driver
            for comp in dict.fromkeys(c for c in comps if c):
                for rx, info in self.by_component.get(comp, ()):
                    if rx.fullmatch(suffix):
                        found.add(info)
        if not found:
            found = {info for rx, info in self.by_name if rx.fullmatch(pin)}
        directions = {(i.direction, i.type) for i in found}
        if len(directions) != 1:
            return None  # unknown, or ambiguous definitions
        return min(found, key=lambda i: i.origin)

    def __len__(self) -> int:
        return sum(len(v) for v in self.by_component.values()) + len(self.by_name)

    # ---- building ----------------------------------------------------------------------------
    @classmethod
    def from_source(cls, root: str | Path) -> PinCatalogue:
        root = Path(root).expanduser()
        if not (root / "src" / "hal").is_dir():
            raise FileNotFoundError(f"{root} is not a LinuxCNC checkout (no src/hal)")
        cat = cls(root, _commit(root))
        for f in sorted((root / "src").rglob("*.comp")):
            _read_comp(cat, f, root)
        for pattern in ("*.c", "*.cc", "*.cpp"):
            for f in sorted((root / "src").rglob(pattern)):
                _read_c(cat, f, root)
        for base in ("src", "lib/python", "scripts"):
            if (root / base).is_dir():
                for f in sorted((root / base).rglob("*.py")):
                    _read_py(cat, f, root)
        from qt_graphkit_linuxcnc.panels import WidgetClasses  # panels imports this module

        cat.widgets = WidgetClasses.from_source(root)
        return cat


def _commit(root: Path) -> str:
    head = root / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        if ref.startswith("ref: "):
            target = root / ".git" / ref[5:]
            return target.read_text().strip()[:10] if target.is_file() else ""
        return ref[:10]
    except OSError:
        return ""


def to_hal(name: str) -> str:
    """halcompile's ``to_hal``: underscores to dashes, no trailing dash or dot."""
    return name.replace("_", "-").rstrip("-").rstrip(".")


def _name_regex(hal_name: str) -> re.Pattern:
    """A halcompile name with ``#`` blocks as a regex (``out-##`` -> ``out-\\d{2}``)."""
    parts = re.split(r"(#+)", hal_name)
    rx = "".join(rf"\d{{{len(p)}}}" if p.startswith("#") else re.escape(p) for p in parts)
    return re.compile(rx)


_COMP_NAME = re.compile(r"^\s*component\s+([A-Za-z0-9_]+)", re.M)
_COMP_DECL = re.compile(
    r"^\s*(pin|param)\s+(in|out|io|rw|r)\s+([A-Za-z0-9_]+)\s+([A-Za-z0-9_.#-]+)", re.M
)


def _read_comp(cat: PinCatalogue, path: Path, root: Path) -> None:
    text = path.read_text(errors="replace")
    m = _COMP_NAME.search(text)
    if not m:
        return
    comp = m.group(1)
    origin = str(path.relative_to(root))
    for _kind, direction, typ, name in _COMP_DECL.findall(text):
        info = PinInfo(direction, TYPES.get(typ, ""), origin)
        entry = (_name_regex(to_hal(name)), info)
        for key in dict.fromkeys((comp, to_hal(comp))):  # instances are named estop-latch.0
            cat.by_component.setdefault(key, []).append(entry)


_STATEMENT_DIR = re.compile(r"\bHAL_(IN|OUT|IO|RO|RW)\b|_(IN|OUT|IO)_([a-z0-9]+)\s*\(")
_CALL_TYPE = re.compile(r"hal_(?:pin|param)_(?:new_)?([a-z0-9]+)")
_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
_FORMAT = re.compile(r"%[-+ #0-9.]*(?:l|ll|h|z)?([diusxXfc])")
_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
_DEFINE = re.compile(r'^\s*#\s*define\s+([A-Za-z_]\w*)\s+"([^"]*)"\s*$', re.M)
GROUPS = {"mesa-hostmot2": "hostmot2"}  # driver directories that are one component


def _format_regex(fmt: str) -> re.Pattern | None:
    """A whole pin name from a printf format with a fixed first part; else None."""
    if not fmt or fmt.startswith("%") or "." not in fmt:
        return None
    return _printf_regex(fmt)


def _printf_regex(fmt: str) -> re.Pattern:
    """printf conversions as regex: %d -> digits, %c -> an axis letter, %s -> one name part."""
    out, pos = [], 0
    for m in _FORMAT.finditer(fmt):
        out.append(re.escape(fmt[pos : m.start()]))
        out.append({"s": r"[^.]+", "c": r"[a-z]"}.get(m.group(1), r"\d+"))
        pos = m.end()
    out.append(re.escape(fmt[pos:]))
    return re.compile("".join(out))


def _expand_strings(stmt: str, defines: dict[str, str]) -> str:
    """``IOC0".x"`` and ``"a" "b"`` as one literal (C string-literal concatenation)."""
    for name, value in defines.items():
        stmt = re.sub(rf'\b{name}\s*(?=")', f'"{value}" ', stmt)
        stmt = re.sub(rf'(?<=")\s*{name}\b', f' "{value}"', stmt)
    return re.sub(r'"\s*"', "", stmt)


def _read_c(cat: PinCatalogue, path: Path, root: Path) -> None:
    text = path.read_text(errors="replace")
    if "HAL_" not in text and "_export_pin_" not in text:
        return
    origin = str(path.relative_to(root))
    defines = dict(_DEFINE.findall(text))
    group = next((g for d, g in GROUPS.items() if d in path.parts), path.stem)
    code = _COMMENT.sub(" ", text)
    code = re.sub(r"^\s*#.*$", "", code, flags=re.M)  # preprocessor lines
    for stmt in code.split(";"):
        if "hal_pin" not in stmt and "hal_param" not in stmt and "export_pin_" not in stmt:
            continue
        stmt = _expand_strings(stmt, defines)
        d = _STATEMENT_DIR.search(stmt)
        if d is None:
            continue
        direction = (d.group(1) or d.group(2)).lower()
        direction = {"ro": "r"}.get(direction, direction)
        is_param = "hal_param" in stmt
        if is_param and direction in ("in", "out", "io"):
            continue
        t = _CALL_TYPE.search(stmt)
        typ = TYPES.get(t.group(1) if t else (d.group(3) or ""), "")
        # the name is the first string after the direction (not a default or an earlier string)
        names = [s for s in _STRING.findall(stmt[d.start() :]) if "." in s and " " not in s]
        if not names:
            continue
        info = PinInfo(direction, typ, origin)
        if names[0].startswith("%s."):  # "<instance>.<suffix>": the file's component
            cat.by_component.setdefault(group, []).append((_printf_regex(names[0][3:]), info))
            continue
        rx = _format_regex(names[0])
        if rx is None:
            cat.skipped += 1
            continue
        cat.by_name.append((rx, info))


_PY_COMPONENT = re.compile(r"""hal\.component\(\s*["']([A-Za-z0-9_.-]+)["']""")
_PY_NEWPIN = re.compile(
    r"""\.newpin\(\s*["']([A-Za-z0-9_.#-]+)["']\s*,\s*hal\.(?:HAL_|Type\.)([A-Z0-9]+)\s*,"""
    r"""\s*hal\.(?:HAL_|Dir\.)(IN|OUT|IO)\b"""
)


def _read_py(cat: PinCatalogue, path: Path, root: Path) -> None:
    text = path.read_text(errors="replace")
    if "newpin" not in text:
        return
    comps = set(_PY_COMPONENT.findall(text))
    if len(comps) != 1:
        return  # no fixed component name (or several): cannot tell whose pins these are
    comp = comps.pop()
    origin = str(path.relative_to(root))
    for name, typ, direction in _PY_NEWPIN.findall(text):
        info = PinInfo(direction.lower(), TYPES.get(typ.lower(), ""), origin)
        cat.by_component.setdefault(comp, []).append((re.compile(re.escape(name)), info))
