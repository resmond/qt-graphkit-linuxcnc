"""The HAL-file reader on small configurations written for these tests (not LinuxCNC's)."""

from __future__ import annotations

from pathlib import Path

import pytest

from qt_graphkit_linuxcnc.hal import BOTH, READS, UNKNOWN, WRITES, load_files, load_ini
from qt_graphkit_linuxcnc.ini import read_ini

INI = """\
[EMC]
MACHINE = test mill

[EMCMOT]
EMCMOT = motmod
SERVO_PERIOD = 1000000

[KINS]
JOINTS = 2
KINEMATICS = trivkins coordinates=xz

[JOINT_0]
P = 50

[HAL]
HALFILE = main.hal
HALFILE = LIB:lib.hal
HALFILE = extra.tcl
HALCMD = net :late iocontrol.0.tool-number
POSTGUI_HALFILE = postgui.hal
"""

MAIN = """\
# a comment
loadrt [KINS]KINEMATICS
loadrt [EMCMOT]EMCMOT servo_period_nsec=[EMCMOT]SERVO_PERIOD \\
       num_joints=[KINS]JOINTS
loadrt pid count=2
loadrt and2 names=estop_and,door_and
loadrt siggen num_chan=1
loadusr -W hal_manualtoolchange
addf motion-command-handler servo-thread
addf motion-controller servo-thread
addf pid.0.do-pid-calcs servo-thread
addf pid.1.do-pid-calcs servo-thread
addf estop_and servo-thread 1
setp pid.0.Pgain [JOINT_0](P)
net x-cmd joint.0.motor-pos-cmd => pid.0.command   # trailing comment
net x-fb pid.0.feedback <= joint.0.motor-pos-fb
net both-ways pid.1.command <=> pid.1.feedback
net plain estop_and.out iocontrol.0.emc-enable-in
newsig spare float
sets spare 2.5
linksp spare pid.1.enable
source sub/sub.hal
"""


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    (tmp_path / "test.ini").write_text(INI)
    (tmp_path / "main.hal").write_text(MAIN)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "sub.hal").write_text("setp siggen.0.amplitude 3\nunlinkp pid.1.enable\n")
    (tmp_path / "postgui.hal").write_text("net gui-led pyvcp.led <= iocontrol.0.user-enable-out\n")
    (tmp_path / "hallib").mkdir()
    (tmp_path / "hallib" / "lib.hal").write_text("net from-lib halui.machine.is-on\n")
    return tmp_path


def load(config_dir: Path):
    return load_ini(config_dir / "test.ini", env={}, hallib=config_dir / "hallib")


def test_files_in_linuxcnc_order(config_dir):
    c = load(config_dir)
    assert [Path(f).name for f in c.files] == ["main.hal", "sub.hal", "lib.hal", "postgui.hal"]
    assert c.name == "test mill"
    assert any("extra.tcl" in w and "Tcl" in w for w in c.warnings)


def test_ini_substitution_and_continuation(config_dir):
    c = load(config_dir)
    assert c.modules["motmod"].args == "servo_period_nsec=1000000 num_joints=2"
    assert c.modules["trivkins"].args == "coordinates=xz"
    assert c.pins["pid.0.Pgain"].value == "50"  # [SECTION](KEY) form
    assert c.threads["servo-thread"].period_ns == "1000000"


def test_instances_from_load_arguments(config_dir):
    c = load(config_dir)
    assert c.modules["pid"].instances == ["pid.0", "pid.1"]
    assert c.modules["and2"].instances == ["estop_and", "door_and"]
    assert c.modules["siggen"].instances == ["siggen.0"]
    assert not c.instances["pid.0"].inferred
    assert c.instances["hal_manualtoolchange"].module == "hal_manualtoolchange"


def test_instances_inferred_from_names(config_dir):
    c = load(config_dir)
    assert c.instances["joint.0"].inferred and c.instances["joint.0"].module == "motmod"
    assert c.instances["motion"].module == "motmod"  # from motion-controller
    assert c.instances["iocontrol.0"].module is None  # started by the linuxcnc script
    assert c.pins["halui.machine.is-on"].instance == "halui"


def test_net_directions(config_dir):
    c = load(config_dir)
    assert c.signals["x-cmd"].pins == {"joint.0.motor-pos-cmd": WRITES, "pid.0.command": READS}
    assert c.signals["x-fb"].pins == {"pid.0.feedback": READS, "joint.0.motor-pos-fb": WRITES}
    assert set(c.signals["both-ways"].pins.values()) == {BOTH}
    assert set(c.signals["plain"].pins.values()) == {UNKNOWN}
    assert c.signals["gui-led"].pins["iocontrol.0.user-enable-out"] == WRITES


def test_signals_values_links_and_unlink(config_dir):
    c = load(config_dir)
    spare = c.signals["spare"]
    assert (spare.type, spare.value) == ("float", "2.5")
    assert spare.pins == {}  # linksp, then unlinkp in sub.hal
    assert ":late" in c.signals  # HALCMD from the INI
    assert c.pins["siggen.0.amplitude"].value == "3"


def test_thread_order_and_owners(config_dir):
    c = load(config_dir)
    assert c.threads["servo-thread"].functions == [
        "estop_and",  # addf ... 1 puts it first
        "motion-command-handler",
        "motion-controller",
        "pid.0.do-pid-calcs",
        "pid.1.do-pid-calcs",
    ]
    assert c.functions["estop_and"].instance == "estop_and"
    assert c.functions["pid.1.do-pid-calcs"].instance == "pid.1"
    assert c.functions["motion-controller"].instance == "motion"


def test_where_each_item_is_defined(config_dir):
    c = load(config_dir)
    assert c.modules["motmod"].at == "main.hal:3"  # the first line of a continued command
    assert c.signals["x-cmd"].at == "main.hal:15"
    assert c.signals[":late"].at == "test.ini:HALCMD 1"


def test_missing_values_and_files_warn(tmp_path):
    (tmp_path / "a.hal").write_text("setp x.y [NOPE]KEY\nsetp x.z $UNSET\nsource gone.hal\nfrob\n")
    c = load_files([tmp_path / "a.hal"], env={})
    text = "\n".join(c.warnings)
    assert "[NOPE]KEY not found" in text
    assert "'UNSET' not set" in text
    assert "not found: gone.hal" in text
    assert "unknown command 'frob'" in text
    assert c.pins["x.y"].value == "[NOPE]KEY"  # kept as written


def test_environment_forms(tmp_path):
    (tmp_path / "a.hal").write_text("setp a.b $(DIR)/x\nsetp a.c $DIR\n")
    c = load_files([tmp_path / "a.hal"], env={"DIR": "/cfg"})
    assert (c.pins["a.b"].value, c.pins["a.c"].value) == ("/cfg/x", "/cfg")


def test_ini_include_and_continuation(tmp_path):
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc" / "more.inc").write_text("[EXTRA]\nB = 2\n")
    (tmp_path / "m.ini").write_text(
        "[EXTRA]\nA = one \\\n  two\n#INCLUDE inc/more.inc\nC = 3\n"
        "[HAL]\nHALFILE = a\nHALFILE = b\n"
    )
    ini = read_ini(tmp_path / "m.ini")
    assert ini.get("EXTRA", "A") == "one two"
    assert (ini.get("EXTRA", "B"), ini.get("EXTRA", "C")) == ("2", "3")
    assert ini.all("HAL", "HALFILE") == ["a", "b"]


def test_home_relative_paths(config_dir, monkeypatch):
    monkeypatch.setenv("HOME", str(config_dir))
    c = load_ini("~/test.ini", env={}, hallib="~/hallib")
    assert [Path(f).name for f in c.files][-2:] == ["lib.hal", "postgui.hal"]


def test_function_named_like_its_instance(tmp_path):
    # halcompile: a one-function component's function is the instance name (estop-latch.0)
    (tmp_path / "a.hal").write_text(
        "loadrt estop_latch\naddf estop-latch.0 servo-thread\nnet ok estop-latch.0.ok-out\n"
    )
    c = load_files([tmp_path / "a.hal"], env={})
    assert c.functions["estop-latch.0"].instance == "estop-latch.0"
    assert c.pins["estop-latch.0.ok-out"].instance == "estop-latch.0"
    assert c.instances["estop-latch.0"].module == "estop_latch"


def test_arrow_hints_chains_and_link_arrows(tmp_path):
    (tmp_path / "a.hal").write_text(
        "net s1 a.0.x <= b.0.y <= c.0.z\n"  # data flows right to left: c writes
        "net s2 d.0.x => e.0.y => f.0.z\n"  # d writes
        "linkps g.0.out => s3\n"  # halcmd drops the arrow: linkps pin sig
        "linksp s3 <= h.0.in\n"
    )
    c = load_files([tmp_path / "a.hal"], env={})
    assert c.signals["s1"].pins == {"a.0.x": READS, "b.0.y": READS, "c.0.z": WRITES}
    assert c.signals["s2"].pins == {"d.0.x": WRITES, "e.0.y": READS, "f.0.z": READS}
    assert set(c.signals["s3"].pins) == {"g.0.out", "h.0.in"}
    assert "=>" not in c.signals and "<=" not in c.signals


def test_no_module_by_loose_prefix(tmp_path):
    (tmp_path / "a.hal").write_text(
        "loadrt raster\nloadrt hm2_pci\nnet a raster-programmer.run\nnet b hm2_5i25.0.led\n"
    )
    c = load_files([tmp_path / "a.hal"], env={})
    assert c.instances["raster-programmer"].module is None  # a Python part, not raster
    assert c.instances["hm2_5i25.0"].module == "hm2_pci"
