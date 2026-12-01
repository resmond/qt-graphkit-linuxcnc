"""Every sample configuration in a LinuxCNC checkout reads without an error.

Uses the reference clone (default ~/src/linuxcnc, or $LINUXCNC_SRC); skipped without it.
Nothing from it is copied here: the test reads it in place.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from qt_graphkit_linuxcnc import HalSource

SRC = Path(os.environ.get("LINUXCNC_SRC", Path.home() / "src" / "linuxcnc"))
INIS = sorted((SRC / "configs").rglob("*.ini")) if (SRC / "configs").is_dir() else []
pytestmark = pytest.mark.skipif(not INIS, reason=f"no LinuxCNC checkout at {SRC}")


def read(ini: Path) -> HalSource:
    return HalSource.from_ini(ini, hallib=SRC / "lib" / "hallib", env={"HOME": "/nonexistent"})


def test_all_sample_configs_read():
    read_any = 0
    for ini in INIS:
        source = read(ini)  # must not raise
        read_any += bool(source.config.files)
    assert read_any > 0.8 * len(INIS) - 60  # the rest are Tcl-only or not machine configs


def test_axis_sim_wiring():
    ini = SRC / "configs" / "sim" / "axis" / "axis_mm.ini"
    if not ini.is_file():
        pytest.skip("axis_mm.ini not in this checkout")
    c = read(ini).config
    assert "servo-thread" in c.threads and c.threads["servo-thread"].period_ns
    assert c.instances["motion"].module == "motmod"
    assert all(f.instance for f in c.functions.values())
    assert not [w for w in c.warnings if "not found" in w]
