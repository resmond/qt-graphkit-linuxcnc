"""LinuxCNC INI files: sections of ``KEY = value`` lines, where a key may repeat (HALFILE).

Only what the HAL adapter needs: values in file order, the first value of a key (as LinuxCNC's
``iniFind`` returns), and all values of a key. As LinuxCNC's reader does
(src/emc/ini/inifile.cc): ``#`` or ``;`` at the start of a line is a comment, a trailing
backslash continues a value, and ``#INCLUDE file`` reads another file in place (relative to the
including file, ``~`` expanded, at most 16 deep). Value escapes are not interpreted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

MAX_INCLUDE_DEPTH = 16


@dataclass
class IniFile:
    path: Path
    sections: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    included: list[str] = field(default_factory=list)

    def get(self, section: str, key: str) -> str | None:
        """The first value of ``[section]key``, or None."""
        for k, v in self.sections.get(section, ()):
            if k == key:
                return v
        return None

    def all(self, section: str, key: str) -> list[str]:
        return [v for k, v in self.sections.get(section, ()) if k == key]

    @property
    def directory(self) -> Path:
        return self.path.parent


def read_ini(path: str | Path) -> IniFile:
    path = Path(path).expanduser()
    ini = IniFile(path)
    _parse(ini, path, [path.resolve()], None)
    return ini


def _parse(ini: IniFile, path: Path, stack: list[Path], section: str | None) -> str | None:
    """Read ``path`` into ``ini``; returns the section open at its end (includes continue it)."""
    lines = path.read_text(errors="replace").splitlines()
    n = 0
    while n < len(lines):
        start = n + 1
        line = lines[n].strip()
        n += 1
        while line.endswith("\\") and n < len(lines):  # continuation
            line = line[:-1] + lines[n].strip()
            n += 1
        if not line:
            continue
        where = f"{path.name}:{start}"
        if line.startswith("#INCLUDE"):
            name = line[8:].strip()
            inc = Path(name).expanduser()
            if not inc.is_absolute():
                inc = path.parent / inc
            if not name or not inc.is_file():
                ini.warnings.append(f"{where}: #INCLUDE file not found: {name}")
            elif inc.resolve() in stack or len(stack) >= MAX_INCLUDE_DEPTH:
                ini.warnings.append(f"{where}: #INCLUDE loop or too deep: {name}")
            else:
                ini.included.append(str(inc))
                section = _parse(ini, inc, [*stack, inc.resolve()], section)
            continue
        if line[0] in "#;":
            continue
        if line.startswith("[") and "]" in line:
            section = line[1 : line.index("]")].strip()
            ini.sections.setdefault(section, [])
            continue
        if section is None or "=" not in line:
            continue
        key, _, value = line.partition("=")
        ini.sections[section].append((key.strip(), value.strip()))
    return section
