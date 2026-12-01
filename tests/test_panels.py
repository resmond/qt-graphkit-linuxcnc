"""GUI panel pins: widget classes and panel files written for these tests (not LinuxCNC's)."""

from __future__ import annotations

from pathlib import Path

import pytest

from qt_graphkit_linuxcnc.hal import READS, WRITES, load_ini, panel_of
from qt_graphkit_linuxcnc.panels import WidgetClasses, panel_pins
from qt_graphkit_linuxcnc.pins import PinCatalogue

PYVCP_WIDGETS = """\
class pyvcp_led(Canvas):
    def __init__(self, master, pycomp, halpin=None, disable_pin=False):
        pycomp.newpin(halpin, Type.BOOL, Dir.IN)
        halpin_disable = halpin + ".disable"
        pycomp.newpin(halpin_disable, Type.BOOL, Dir.IN)

class pyvcp_button(Button):
    def __init__(self, master, pycomp, halpin=None):
        self.halpin = halpin
        pycomp.newpin(self.halpin, Type.BOOL, Dir.OUT)
"""

GLADE_WIDGETS = """\
class _HalToggleBase(_HalWidgetBase):
    def _hal_init(self):
        self.hal_pin = self.hal.newpin(self.hal_name, hal.Type.BOOL, hal.Dir.OUT)
        self.hal_pin_not = self.hal.newpin(self.hal_name + "-not", hal.Type.BOOL, hal.Dir.OUT)

class HAL_CheckButton(Gtk.CheckButton, _HalToggleBase):
    pass

class HAL_LED(Gtk.DrawingArea, _HalWidgetBase):
    def _hal_init(self):
        self.hal_pin = self.hal.newpin(self.hal_name, hal.HAL_BIT, hal.HAL_IN)
"""

QT_WIDGETS = """\
class LED(QWidget, _HalWidgetBase):
    def _hal_init(self):
        pname = self.HAL_NAME_
        if self._mode == 0:
            self.hal_pin = self.HAL_GCOMP_.newpin(pname, hal.Type.BOOL, hal.Dir.IN)
        else:
            self.hal_pin = self.HAL_GCOMP_.newpin(pname, hal.Type.REAL, hal.Dir.IN)
        self.hal_pin_s = self.HAL_GCOMP_.newpin(str(pname + '-s'), hal.Type.SINT, hal.Dir.OUT)
"""

PYVCP_PANEL = """<pyvcp><vbox>
  <led><halpin>"estop-led"</halpin></led>
  <button><halpin>"go"</halpin></button>
  <label><text>"not a pin"</text></label>
</vbox></pyvcp>"""

GLADE_PANEL = """<interface>
  <object class="HAL_CheckButton" id="coolant"/>
  <object class="HAL_LED" id="lamp"/>
  <object class="GtkLabel" id="title"/>
</interface>"""

QT_SCREEN = """<ui><widget class="QMainWindow" name="win">
  <widget class="LED" name="spindle_led"/>
</widget></ui>"""

QT_HANDLER = 'QHAL.newPin("eoffset-clear", QHAL.HAL_BOOL, QHAL.HAL_OUT)\n'

INI = """\
[DISPLAY]
DISPLAY = qtvcp myscreen
PYVCP = panel.xml
GLADEVCP = -u handler.py side.ui
EMBED_TAB_COMMAND = gladevcp -c tabpanel -x {XID} tab.ui
[HAL]
HALFILE = m.hal
"""

HAL = """\
loadusr -Wn sim_panel qtvcp -a -o rates=.1 sim_panel
net estop pyvcp.estop-led iocontrol.0.user-enable-out
net go pyvcp.go motion.enable
net cool gladevcp.coolant iocontrol.0.coolant-flood
net tab tabpanel.lamp-x
net lamp tabpanel.lamp
net led myscreen.spindle_led-s
net eo myscreen.eoffset-clear
"""


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    files = {
        "src/hal/README": "",
        "lib/python/pyvcp_widgets.py": PYVCP_WIDGETS,
        "lib/python/gladevcp/hal_widgets.py": GLADE_WIDGETS,
        "lib/python/qtvcp/widgets/led_widget.py": QT_WIDGETS,
        "share/qtvcp/screens/myscreen/myscreen.ui": QT_SCREEN,
        "share/qtvcp/screens/myscreen/myscreen_handler.py": QT_HANDLER,
        "share/qtvcp/panels/sim_panel/sim_panel.ui": QT_SCREEN,
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    d = tmp_path / "config"
    d.mkdir()
    (d / "m.ini").write_text(INI)
    (d / "m.hal").write_text(HAL)
    (d / "panel.xml").write_text(PYVCP_PANEL)
    (d / "side.ui").write_text(GLADE_PANEL)
    (d / "tab.ui").write_text(GLADE_PANEL)
    return d


def test_widget_classes_follow_names_and_bases(checkout):
    wc = WidgetClasses.from_source(checkout)
    assert sorted(wc.pins("pyvcp", "pyvcp_led")) == [("", "in", "bit"), (".disable", "in", "bit")]
    assert wc.pins("pyvcp", "pyvcp_button") == [("", "out", "bit")]  # via self.halpin
    assert sorted(wc.pins("gladevcp", "HAL_CheckButton")) == [  # from _HalToggleBase
        ("", "out", "bit"),
        ("-not", "out", "bit"),
    ]
    assert ("-s", "out", "s32") in wc.pins("qtvcp", "LED")  # pname = self.HAL_NAME_; str(...)


def test_panel_files(checkout, config_dir):
    wc = WidgetClasses.from_source(checkout)
    py = panel_pins("pyvcp", config_dir / "panel.xml", "pyvcp", wc)
    assert set(py) == {"pyvcp.estop-led", "pyvcp.estop-led.disable", "pyvcp.go"}
    assert py["pyvcp.go"].direction == "out"
    gl = panel_pins("gladevcp", config_dir / "side.ui", "gladevcp", wc)
    assert set(gl) == {"gladevcp.coolant", "gladevcp.coolant-not", "gladevcp.lamp"}
    qt = panel_pins("qtvcp", checkout / "share/qtvcp/screens/myscreen/myscreen.ui", "ms", wc)
    assert (qt["ms.spindle_led"].direction, qt["ms.spindle_led"].type) == ("in", "")  # bit|float
    assert qt["ms.eoffset-clear"].direction == "out"  # from the screen's handler


@pytest.mark.parametrize(
    "words,prefix,name",
    [
        (["gladevcp", "-x", "{XID}", "tab.ui"], "tab", "tab.ui"),  # gladevcp: the file's name
        (["gladevcp", "-c", "p", "-H", "p.hal", "tab.ui"], "p", "tab.ui"),
        (
            ["halcmd", "loadusr", "-Wn", "n", "qtvcp", "-o", "a=1", "sim_panel"],
            "sim_panel",
            "sim_panel",
        ),
        (["pyvcp", "-c", "x", "f.xml"], "x", "f.xml"),
        (["pyvcp", "f.xml"], "pyvcp", "f.xml"),
        (["axis"], None, None),
    ],
)
def test_panel_command_lines(words, prefix, name):
    panel = panel_of(words, "here", None)
    assert (panel.prefix, panel.name) == (prefix, name) if prefix else panel is None


def test_panel_pins_direct_the_config(checkout, config_dir):
    c = load_ini(config_dir / "m.ini", env={}, pins=PinCatalogue.from_source(checkout))
    kits = {(p.kit, p.prefix, p.screen) for p in c.panels}
    assert kits == {
        ("qtvcp", "myscreen", True),
        ("pyvcp", "pyvcp", False),
        ("gladevcp", "gladevcp", False),  # AXIS's GLADEVCP: "gladevcp" unless -c
        ("gladevcp", "tabpanel", False),
        ("qtvcp", "sim_panel", False),  # loadusr in a HAL file
    }
    assert c.signals["estop"].pins["pyvcp.estop-led"] == READS
    assert c.signals["go"].pins["pyvcp.go"] == WRITES
    assert c.signals["cool"].pins["gladevcp.coolant"] == WRITES
    assert c.signals["lamp"].pins["tabpanel.lamp"] == READS
    assert c.signals["led"].pins["myscreen.spindle_led-s"] == WRITES
    assert c.signals["eo"].pins["myscreen.eoffset-clear"] == WRITES
    assert c.pins["tabpanel.lamp-x"].direction is None  # no such widget pin
    assert c.pins["pyvcp.go"].defined_in == "lib/python/pyvcp_widgets.py"
    assert not [w for w in c.warnings if "panel" in w]


def test_missing_panel_is_a_warning(checkout, tmp_path):
    (tmp_path / "m.ini").write_text("[DISPLAY]\nPYVCP = gone.xml\n[HAL]\n")
    c = load_ini(tmp_path / "m.ini", env={}, pins=PinCatalogue.from_source(checkout))
    assert any("pyvcp panel not found: gone.xml" in w for w in c.warnings)
