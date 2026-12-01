"""The pin catalogue, on a miniature checkout written for these tests (not LinuxCNC's source)."""

from __future__ import annotations

from pathlib import Path

import pytest

from qt_graphkit_linuxcnc import HalSource
from qt_graphkit_linuxcnc.hal import BOTH, READS, UNKNOWN, WRITES, load_files
from qt_graphkit_linuxcnc.pins import PinCatalogue, PinInfo, to_hal

COMP = """\
component blend_two "test";
pin in float in_##[2];
pin out float out_value;
pin io bit sync;
param rw float gain = 1.0;
function _;
"""

C_MOTION = """\
#define IOC0 "iocontrol.0"
static int export(int num, char c) {
    CALL_CHECK(hal_pin_new_real(mot_comp_id, HAL_OUT, &(addr->motor_pos_cmd), 0.0,
                                "joint.%d.motor-pos-cmd", num));
    CALL_CHECK(hal_pin_new_bool(mot_comp_id, HAL_IN, &(addr->jog), 0, "axis.%c.jog-enable", c));
    CHK(hal_pin_new_bool(comp_id, HAL_OUT, &io->enable_out, 0, IOC0".user-enable-out"));
    CHK(ui_export_pin_IN_bool(&(d->machine_on), "halui.machine.on"));
}
"""

C_PID = """\
static int export_pid(char *prefix) {
    CHK(hal_pin_new_real(comp_id, HAL_IN, &(addr->command), 0.0, "%s.command", prefix));
    CHK(hal_pin_new_real(comp_id, HAL_OUT, &(addr->output), 0.0, "%s.output", prefix));
}
"""

C_HM2 = """\
r = hal_pin_new_real(id, HAL_IN, &(s->position_cmd), 0.0, "%s.stepgen.%02d.position-cmd",
                     hm2->llio->name, i);
"""

PY_OLD = """\
import hal
h = hal.component("toolprompt")
h.newpin("number", hal.HAL_S32, hal.HAL_IN)
h.newpin("changed", hal.HAL_BIT, hal.HAL_OUT)
"""

PY_NEW = """\
import hal
h = hal.component("newstyle")
h.newpin("change_button", hal.Type.BOOL, hal.Dir.IN)
"""


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    files = {
        "src/hal/components/blend_two.comp": COMP,
        "src/emc/motion/motion.c": C_MOTION,
        "src/hal/components/pid.c": C_PID,
        "src/hal/drivers/mesa-hostmot2/stepgen.c": C_HM2,
        "src/emc/usr_intf/toolprompt.py": PY_OLD,
        "lib/python/newstyle.py": PY_NEW,
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


@pytest.fixture
def cat(checkout) -> PinCatalogue:
    return PinCatalogue.from_source(checkout)


def info(cat, pin, instance, module=None):
    found = cat.lookup(pin, instance, module)
    return (found.direction, found.type) if found else None


def test_to_hal_like_halcompile():
    assert to_hal("in_##") == "in-##"
    assert to_hal("out_") == "out"


def test_comp_pins_params_and_arrays(cat):
    assert info(cat, "blend-two.0.in-01", "blend-two.0", "blend_two") == ("in", "float")
    assert info(cat, "mix.out-value", "mix", "blend_two") == ("out", "float")  # names=mix
    assert info(cat, "blend-two.0.sync", "blend-two.0") == ("io", "bit")  # by dashed name
    assert info(cat, "blend-two.0.gain", "blend-two.0", "blend_two") == ("rw", "float")
    assert info(cat, "blend-two.0.in-1", "blend-two.0", "blend_two") is None  # ## is 2 digits


def test_c_names_with_formats_macros_and_wrappers(cat):
    assert info(cat, "joint.3.motor-pos-cmd", "joint.3") == ("out", "float")  # call over 2 lines
    assert info(cat, "axis.x.jog-enable", "axis") == ("in", "bit")  # %c
    assert info(cat, "iocontrol.0.user-enable-out", "iocontrol.0") == ("out", "bit")  # IOC0"..."
    assert info(cat, "halui.machine.on", "halui") == ("in", "bit")  # _export_pin_IN_bool


def test_c_instance_prefixed_names_belong_to_the_file_or_driver(cat):
    assert info(cat, "pid.0.output", "pid.0", "pid") == ("out", "float")
    assert info(cat, "hm2_5i25.0.stepgen.00.position-cmd", "hm2_5i25.0", "hm2_pci") == (
        "in",
        "float",
    )
    assert info(cat, "other.0.output", "other.0", "other") is None  # not pid's


def test_python_components_both_apis(cat):
    assert info(cat, "toolprompt.number", "toolprompt", "toolprompt") == ("in", "s32")
    assert info(cat, "newstyle.change_button", "newstyle") == ("in", "bit")  # no _ -> - in Python


def test_ambiguous_definitions_are_unknown():
    cat = PinCatalogue()
    a, b = PinInfo("in", "bit", "a.c"), PinInfo("out", "bit", "b.c")
    import re

    cat.by_name += [(re.compile(r"x\.y"), a), (re.compile(r"x\.\w"), b)]
    assert cat.lookup("x.y", "x", None) is None


def test_known_module_is_not_confused_with_a_same_named_component(checkout):
    # motmod's spindle.0 pins must not match a component called "spindle"
    (checkout / "src/hal/components/spindle.comp").write_text(
        "component spindle;\npin out bit at_speed;\n"
    )
    (checkout / "src/emc/motion/spindle_pins.c").write_text(
        'x(hal_pin_new_bool(id, HAL_IN, &p, 0, "spindle.%d.at-speed", n));\n'
    )
    cat = PinCatalogue.from_source(checkout)
    assert info(cat, "spindle.0.at-speed", "spindle.0", "motmod") == ("in", "bit")
    assert info(cat, "spindle.0.at-speed", "spindle.0", "spindle") == ("out", "bit")


def test_not_a_checkout(tmp_path):
    with pytest.raises(FileNotFoundError):
        PinCatalogue.from_source(tmp_path)


HAL = """\
loadrt pid count=1
net cmd joint.0.motor-pos-cmd pid.0.command
net loop pid.0.output => joint.0.motor-pos-cmd
net two pid.0.output iocontrol.0.user-enable-out
net wrong pid.0.command => halui.machine.on
net io-pin blend-two.0.sync pid.0.command
net hint mystery.0.a => mystery.0.b
"""


def test_roles_from_pin_definitions_and_warnings(tmp_path, cat):
    (tmp_path / "m.hal").write_text(HAL)
    c = load_files([tmp_path / "m.hal"], env={}, pins=cat)
    assert c.signals["cmd"].pins == {"joint.0.motor-pos-cmd": WRITES, "pid.0.command": READS}
    assert c.signals["cmd"].type == "float"
    assert c.signals["io-pin"].pins["blend-two.0.sync"] == BOTH
    assert c.pins["pid.0.output"].defined_in == "src/hal/components/pid.c"
    text = "\n".join(c.warnings)
    assert "signal two has 2 output pins" in text
    assert "signal two mixes pin types ['bit', 'float']" in text
    # HAL ignores arrows: the pins decide, even against the arrow
    assert c.signals["wrong"].pins == {"pid.0.command": READS, "halui.machine.on": READS}
    assert c.signals["loop"].pins["joint.0.motor-pos-cmd"] == WRITES
    assert "signal loop has 2 output pins" in text
    # a pin the catalogue does not know keeps the arrow's hint
    assert c.signals["hint"].pins == {"mystery.0.a": WRITES, "mystery.0.b": READS}


def test_without_a_catalogue_nothing_changes(tmp_path):
    (tmp_path / "m.hal").write_text(HAL)
    c = load_files([tmp_path / "m.hal"], env={})
    assert set(c.signals["cmd"].pins.values()) == {UNKNOWN}
    assert c.pins["pid.0.output"].direction is None


def test_graph_says_how_a_direction_is_known(tmp_path, checkout):
    (tmp_path / "m.hal").write_text(HAL)
    s = HalSource.from_files([tmp_path / "m.hal"], env={}, pins=checkout)  # a path is enough
    edges = {e.id: e for e in s.graph.edges.values()}
    assert edges["pin:joint.0.motor-pos-cmd>sig:cmd"].properties["known_by"] == "pin definition"
    assert edges["pin:pid.0.output>sig:loop"].properties["known_by"] == "pin definition"
    assert edges["pin:mystery.0.a>sig:hint"].properties["known_by"] == "net arrow"
    pin = s.graph.node("pin:pid.0.output").properties
    assert (pin["direction"], pin["type"]) == ("out", "float")


SRC = Path.home() / "src" / "linuxcnc"


@pytest.mark.skipif(not (SRC / "src" / "hal").is_dir(), reason="no LinuxCNC checkout")
def test_real_checkout_axis_sim():
    s = HalSource.from_ini(
        SRC / "configs/sim/axis/axis_mm.ini", hallib=SRC / "lib/hallib", env={}, pins=SRC
    )
    c = s.config
    assert c.pins["joint.0.motor-pos-cmd"].direction == "out"
    roles = [r for sig in c.signals.values() for r in sig.pins.values()]
    assert roles.count(UNKNOWN) <= len(roles) // 10  # nearly every link has a direction
