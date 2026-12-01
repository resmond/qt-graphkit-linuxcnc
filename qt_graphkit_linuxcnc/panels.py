"""GUI panel pins: pyvcp, gladevcp and qtvcp panels (and qtvcp screens such as qtdragon).

A panel's pins are its widgets': each widget class creates a main pin named after the widget
and maybe more with a suffix (gladevcp ``self.hal_name + "-not"``). Two parts:

``WidgetClasses`` (from a LinuxCNC checkout, read in place): per toolkit, per widget class, the
pins it creates as (suffix, direction, type), base classes included:
  pyvcp     lib/python/pyvcp_widgets.py        main name ``halpin``
  gladevcp  lib/python/gladevcp/*.py           main name ``self.hal_name``
  qtvcp     lib/python/qtvcp/widgets/*.py      main name ``self.HAL_NAME_``
Names are followed through simple assignments (``pname = self.HAL_NAME_``,
``clear_pin = halpin + ".reset"``); anything else is left out.

``panel_pins`` reads a panel file and names the pins: ``<prefix>.<widget name><suffix>``:
  pyvcp     XML: ``<led><halpin>"led-01"</halpin></led>``             (prefix "pyvcp")
  gladevcp  GtkBuilder: ``<object class="HAL_LED" id="led1">``        (prefix: -c, or the file)
  qtvcp     Qt Designer: ``<widget class="LED" name="led1">``         (prefix: -c, or the file)
A widget whose class sets its pin type at run time (qtvcp LED: bit, float or s32) gets its
direction and no type. A qtvcp screen or panel's handler (``<name>_handler.py`` beside the
.ui) adds the pins it creates with literal names (``QHAL.newPin("eoffset-clear",
QHAL.HAL_BOOL, QHAL.HAL_OUT)`` in qtdragon_handler.py).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from qt_graphkit_linuxcnc.pins import TYPES, PinInfo

SOURCES = {
    "pyvcp": ("lib/python", "pyvcp_widgets.py"),
    "gladevcp": ("lib/python/gladevcp", "*.py"),
    "qtvcp": ("lib/python/qtvcp/widgets", "*.py"),
}
MAIN_NAMES = {
    "pyvcp": ("halpin", "self.halpin"),
    "gladevcp": ("self.hal_name",),
    "qtvcp": ("self.HAL_NAME_",),
}

_CLASS = re.compile(r"^class\s+(\w+)\s*(?:\(([^)]*)\))?\s*:", re.M)
_TOP = re.compile(r"^(?:class|def)\s|^[A-Za-z_@]", re.M)
_NEWPIN = re.compile(
    r"newpin\(\s*(.+?)\s*,\s*(?:hal\.)?(?:Type\.|HAL_)([A-Z0-9]+)\s*,"
    r"\s*(?:hal\.)?(?:Dir\.|HAL_)(IN|OUT|IO)\b"
)
_ASSIGN = re.compile(r"^\s*([A-Za-z_][\w.]*)\s*=(?!=)\s*(.+?)\s*$")
_HANDLER_PIN = re.compile(
    r"""new[Pp]in\(\s*["']([\w.#-]+)["']\s*,\s*(?:\w+\.)*(?:Type\.|HAL_)([A-Z0-9]+)\s*,"""
    r"""\s*(?:\w+\.)*(?:Dir\.|HAL_)(IN|OUT|IO)\b"""
)
_CONCAT = re.compile(r"""([\w.]+)\s*\+\s*(["'])(.*?)\2""")


@dataclass
class WidgetClasses:
    # toolkit -> class -> [(suffix, direction, type)], own pins only
    own: dict[str, dict[str, list[tuple[str, str, str]]]] = field(default_factory=dict)
    bases: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    origin: dict[tuple[str, str], str] = field(default_factory=dict)

    @classmethod
    def from_source(cls, root: Path) -> WidgetClasses:
        wc = cls()
        for kit, (folder, pattern) in SOURCES.items():
            base = root / folder
            if base.is_dir():
                for f in sorted(base.glob(pattern)):
                    wc._read(kit, f, root)
        return wc

    def _read(self, kit: str, path: Path, root: Path) -> None:
        text = path.read_text(errors="replace")
        if "newpin" not in text and "class " not in text:
            return
        heads = list(_CLASS.finditer(text))
        for i, m in enumerate(heads):
            start = m.end()
            nxt = _TOP.search(text, text.index("\n", start) + 1 if "\n" in text[start:] else start)
            end = nxt.start() if nxt else len(text)
            if i + 1 < len(heads):
                end = min(end, heads[i + 1].start())
            name = m.group(1)
            bases = [b.strip().split(".")[-1] for b in (m.group(2) or "").split(",") if b.strip()]
            self.bases.setdefault(kit, {})[name] = bases
            self.own.setdefault(kit, {})[name] = _pins_in(text[start:end], MAIN_NAMES[kit])
            self.origin[(kit, name)] = str(path.relative_to(root))

    def pins(self, kit: str, cls_name: str, _seen: frozenset = frozenset()):
        """The pins a widget class creates, its base classes' included."""
        if cls_name in _seen or cls_name not in self.own.get(kit, {}):
            return []
        out = list(self.own[kit][cls_name])
        for b in self.bases[kit].get(cls_name, ()):
            out += self.pins(kit, b, _seen | {cls_name})
        return out

    def __len__(self) -> int:
        return sum(1 for kit in self.own.values() for pins in kit.values() if pins)


def _pins_in(body: str, main_names: tuple[str, ...]) -> list[tuple[str, str, str]]:
    aliases = dict.fromkeys(main_names, "")
    pins = []

    def suffix_of(expr: str) -> str | None:
        expr = expr.strip()
        while expr.startswith("str(") and expr.endswith(")"):
            expr = expr[4:-1].strip()
        if expr in aliases:
            return aliases[expr]
        m = _CONCAT.fullmatch(expr)
        if m and m.group(1) in aliases:
            return aliases[m.group(1)] + m.group(3)
        return None

    for line in body.splitlines():
        for m in _NEWPIN.finditer(line):
            suffix = suffix_of(m.group(1))
            if suffix is not None:
                pins.append((suffix, m.group(3).lower(), TYPES.get(m.group(2).lower(), "")))
        a = _ASSIGN.match(line)
        if a and "newpin" not in a.group(2):
            s = suffix_of(a.group(2))
            if s is not None:
                aliases[a.group(1)] = s
    return pins


# ---- panel files -----------------------------------------------------------------------------
def _widgets(kit: str, tree: ET.ElementTree, classes: WidgetClasses):
    """(class, widget name) for every widget of the toolkit in the panel file."""
    if kit == "pyvcp":
        for el in tree.iter():
            halpin = el.find("halpin")
            if f"pyvcp_{el.tag}" in classes.own.get("pyvcp", {}) and halpin is not None:
                name = (halpin.text or "").strip().strip("\"'")
                if name:
                    yield f"pyvcp_{el.tag}", name
    elif kit == "gladevcp":
        for el in tree.iter("object"):
            if el.get("class") and el.get("id"):
                yield el.get("class"), el.get("id")
    elif kit == "qtvcp":
        for el in tree.iter("widget"):
            if el.get("class") and el.get("name"):
                yield el.get("class"), el.get("name")


def panel_pins(kit: str, path: Path, prefix: str, classes: WidgetClasses) -> dict[str, PinInfo]:
    """Pin name -> direction/type for one panel file (ValueError if it cannot be read)."""
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError) as exc:
        raise ValueError(f"{path.name}: cannot read panel ({exc})") from exc
    found: dict[str, set[tuple[str, str, str]]] = {}
    for cls_name, widget in _widgets(kit, tree, classes):
        origin = classes.origin.get((kit, cls_name), "")
        for suffix, direction, typ in classes.pins(kit, cls_name):
            found.setdefault(f"{prefix}.{widget}{suffix}", set()).add((direction, typ, origin))
    handler = path.with_name(f"{path.stem}_handler.py")
    if kit == "qtvcp" and handler.is_file():
        text = handler.read_text(errors="replace")
        for name, typ, direction in _HANDLER_PIN.findall(text):
            info = (direction.lower(), TYPES.get(typ.lower(), ""), handler.name)
            found.setdefault(f"{prefix}.{name}", set()).add(info)
    out = {}
    for name, defs in found.items():
        directions = {d for d, _, _ in defs}
        if len(directions) != 1:
            continue  # widgets disagree: leave it unknown
        types = {t for _, t, _ in defs}
        origin = min(o for _, _, o in defs)
        out[name] = PinInfo(directions.pop(), types.pop() if len(types) == 1 else "", origin)
    return out
