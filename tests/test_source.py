"""``HalSource``: the graph, the named queries, read-only."""

from __future__ import annotations

import pytest
from graphkit_core.sources import Capability, GraphEdit, GraphQuery, GraphSource, NotSupported

from qt_graphkit_linuxcnc import HalSource

HAL = """\
loadrt motmod servo_period_nsec=1000000 num_joints=1
loadrt pid count=1
addf motion-controller servo-thread
addf pid.0.do-pid-calcs servo-thread
setp pid.0.Pgain 50
net x-cmd joint.0.motor-pos-cmd => pid.0.command
net x-out pid.0.output => joint.0.motor-pos-fb
net loose pid.0.enable motion.motion-enabled
"""


@pytest.fixture
def source(tmp_path) -> HalSource:
    (tmp_path / "m.hal").write_text(HAL)
    return HalSource.from_files([tmp_path / "m.hal"], env={})


def ids(sub) -> set[str]:
    return {n.id for n in sub.nodes}


def test_protocol_and_read_only(source):
    assert isinstance(source, GraphSource)
    d = source.describe()
    assert d.capabilities == Capability.QUERY
    assert d.name == "HAL: m"
    assert {q.name for q in d.queries} >= {"overview", "signal", "component", "thread", "pin"}
    with pytest.raises(NotSupported):
        source.apply(GraphEdit("pin:pid.0.Pgain", {"value": "1"}))
    with pytest.raises(NotSupported):
        source.subscribe(print)


def test_graph_edges_read_left_to_right(source):
    g = source.graph
    edges = {(e.type, e.source, e.target) for e in g.edges.values()}
    assert ("DRIVES", "pin:joint.0.motor-pos-cmd", "sig:x-cmd") in edges
    assert ("FEEDS", "sig:x-cmd", "pin:pid.0.command") in edges
    assert ("HAS_PIN", "inst:pid.0", "pin:pid.0.command") in edges
    assert ("LOADS", "mod:motmod", "inst:joint.0") in edges
    assert ("PROVIDES", "inst:pid.0", "fn:pid.0.do-pid-calcs") in edges
    assert ("LINKS", "pin:pid.0.enable", "sig:loose") in edges
    runs = {e.target: e.properties["order"] for e in g.edges.values() if e.type == "RUNS"}
    assert runs == {"fn:motion-controller": 1, "fn:pid.0.do-pid-calcs": 2}
    assert g.node("pin:pid.0.Pgain").properties["value"] == "50"
    assert g.node("sig:x-cmd").properties["writer"] == "joint.0.motor-pos-cmd"
    assert g.node("pin:pid.0.Pgain").properties["defined_at"] == "m.hal:5"
    labels = [n.label for n in g.nodes.values()]
    assert len(labels) == len(set(labels))  # NodeGraphQt would rename twins ("pid 1")
    assert g.node("mod:pid").label == "loadrt pid"
    assert g.node("fn:pid.0.do-pid-calcs").label == "pid.0.do-pid-calcs()"


def test_overview_has_no_pins_or_signals(source):
    sub = source.query(GraphQuery(named="overview"))
    assert {n.type for n in sub.nodes} == {"HalModule", "HalInstance", "HalThread", "HalFunction"}
    assert not sub.truncated


def test_signal_query(source):
    sub = source.query(GraphQuery(named="signal", params={"name": "x-cmd"}))
    assert ids(sub) == {
        "sig:x-cmd",
        "pin:joint.0.motor-pos-cmd",
        "pin:pid.0.command",
        "inst:joint.0",
        "inst:pid.0",
    }


def test_component_query(source):
    sub = source.query(GraphQuery(named="component", params={"name": "pid.0"}))
    assert {"inst:pid.0", "pin:pid.0.output", "sig:x-out", "fn:pid.0.do-pid-calcs", "mod:pid"} <= (
        ids(sub)
    )
    assert "pin:joint.0.motor-pos-fb" not in ids(sub)  # two steps from pid.0 through x-out


def test_thread_query(source):
    sub = source.query(GraphQuery(named="thread", params={"name": "servo-thread"}))
    assert ids(sub) == {
        "thr:servo-thread",
        "fn:motion-controller",
        "fn:pid.0.do-pid-calcs",
        "inst:motion",
        "inst:pid.0",
    }


def test_find_by_name_or_id_and_unknown(source):
    assert source.find("HalInstance", "pid.0") == "inst:pid.0"
    assert source.find("HalInstance", "inst:pid.0") == "inst:pid.0"
    with pytest.raises(KeyError):
        source.query(GraphQuery(named="signal", params={"name": "nope"}))
    with pytest.raises(ValueError):
        source.query(GraphQuery(named="signal"))


def test_overview_limit(source):
    sub = source.query(GraphQuery(named="everything", limit=3))
    assert sub.truncated and len(sub.nodes) == 3 and sub.total == len(source.graph)
