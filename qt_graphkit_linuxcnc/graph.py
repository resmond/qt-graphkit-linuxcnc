"""A ``HalConfig`` as a qt-graphkit graph.

Nodes (id = "<kind>:<HAL name>"; labels are the HAL names, except "loadrt pid" for modules
and "pid.0.do-pid-calcs()" for functions, so no two labels collide in the view):
  HalModule    loadrt / loadusr                      mod:pid
  HalInstance  a component instance                  inst:pid.0
  HalPin       a pin or parameter the files mention  pin:pid.0.Pgain
  HalSignal    a signal                              sig:Xpos-cmd
  HalThread    a realtime thread                     thr:servo-thread
  HalFunction  a function added to a thread          fn:pid.0.do-pid-calcs
Edges:
  LOADS     module -> instance
  HAS_PIN   instance -> pin
  DRIVES    pin -> signal   (the pin writes the signal)
  FEEDS     signal -> pin   (the pin reads it)
  LINKS     pin -> signal   (direction unknown, or both ways: an io pin / "<=>")
  DRIVES/FEEDS have "known_by": "net arrow" (the HAL file) or "pin definition" (the catalogue
  built from a LinuxCNC checkout, pins.py); pins carry "direction", "type", "defined_in".
  PROVIDES  instance -> function
  RUNS      thread -> function   (property "order": 1 = runs first)
So data reads left to right: writer pin -> signal -> reader pins.
"""

from __future__ import annotations

from graphkit_core.model import Edge, EdgeType, Graph, Node, NodeType, TypeRegistry

from qt_graphkit_linuxcnc.hal import BOTH, READS, UNKNOWN, WRITES, HalConfig

TYPES = TypeRegistry(
    [
        NodeType("HalModule", "Module", style={"color": "#6b6b6b"}),
        NodeType("HalInstance", "Component", style={"color": "#3a6ea5"}),
        NodeType("HalPin", "Pin", style={"color": "#5a8a3a"}),
        NodeType("HalSignal", "Signal", style={"color": "#a06030"}),
        NodeType("HalThread", "Thread", style={"color": "#8a3a8a"}),
        NodeType("HalFunction", "Function", style={"color": "#3a8a8a"}),
    ],
    [
        EdgeType("LOADS"),
        EdgeType("HAS_PIN"),
        EdgeType("DRIVES"),
        EdgeType("FEEDS"),
        EdgeType("LINKS"),
        EdgeType("PROVIDES"),
        EdgeType("RUNS"),
    ],
)

PREFIX = {
    "HalModule": "mod",
    "HalInstance": "inst",
    "HalPin": "pin",
    "HalSignal": "sig",
    "HalThread": "thr",
    "HalFunction": "fn",
}


def node_id(node_type: str, name: str) -> str:
    return f"{PREFIX[node_type]}:{name}"


def _props(**kv) -> dict:
    return {k: v for k, v in kv.items() if v not in (None, "", [])}


def _ids(node_type: str):
    return lambda name: node_id(node_type, name)


mod, inst, pin = _ids("HalModule"), _ids("HalInstance"), _ids("HalPin")
sig, thr, fn = _ids("HalSignal"), _ids("HalThread"), _ids("HalFunction")


def to_graph(config: HalConfig) -> Graph:
    g = Graph()
    with g.batch():
        for m in config.modules.values():
            g.add_node(
                Node(
                    mod(m.name),
                    "HalModule",
                    f"load{m.kind} {m.name}",  # labels stay distinct: NodeGraphQt renames twins
                    _props(kind=m.kind, args=m.args, defined_at=m.at),
                )
            )
        for i in config.instances.values():
            g.add_node(
                Node(
                    inst(i.name),
                    "HalInstance",
                    i.name,
                    _props(module=i.module, inferred=i.inferred or None, defined_at=i.at),
                )
            )
            if i.module is not None:
                g.add_edge(
                    Edge(f"{mod(i.module)}>{inst(i.name)}", "LOADS", mod(i.module), inst(i.name))
                )
        for p in config.pins.values():
            g.add_node(
                Node(
                    pin(p.name),
                    "HalPin",
                    p.name,
                    _props(
                        direction=p.direction,
                        type=p.type,
                        value=p.value,
                        instance=p.instance,
                        defined_at=p.at,
                        defined_in=p.defined_in,
                    ),
                )
            )
            if p.instance is not None:
                g.add_edge(
                    Edge(
                        f"{inst(p.instance)}>{pin(p.name)}",
                        "HAS_PIN",
                        inst(p.instance),
                        pin(p.name),
                    )
                )
        for s in config.signals.values():
            writers = sorted(p for p, r in s.pins.items() if r == WRITES)
            g.add_node(
                Node(
                    sig(s.name),
                    "HalSignal",
                    s.name,
                    _props(
                        type=s.type,
                        value=s.value,
                        writer=", ".join(writers),
                        pins=len(s.pins),
                        defined_at=s.at,
                    ),
                )
            )
            for p, role in s.pins.items():
                known = {"known_by": "net arrow" if p in s.arrows else "pin definition"}
                if role == WRITES:
                    g.add_edge(
                        Edge(f"{pin(p)}>{sig(s.name)}", "DRIVES", pin(p), sig(s.name), known)
                    )
                elif role == READS:
                    g.add_edge(Edge(f"{sig(s.name)}>{pin(p)}", "FEEDS", sig(s.name), pin(p), known))
                else:
                    g.add_edge(
                        Edge(
                            f"{pin(p)}~{sig(s.name)}",
                            "LINKS",
                            pin(p),
                            sig(s.name),
                            {"direction": "both" if role == BOTH else UNKNOWN},
                        )
                    )
        for t in config.threads.values():
            g.add_node(
                Node(
                    thr(t.name),
                    "HalThread",
                    t.name,
                    _props(period_ns=t.period_ns, functions=len(t.functions), defined_at=t.at),
                )
            )
        for f in config.functions.values():
            t = config.threads[f.thread]
            order = t.functions.index(f.name) + 1
            g.add_node(
                Node(
                    fn(f.name),
                    "HalFunction",
                    f"{f.name}()",  # a one-function component shares its instance's name
                    _props(thread=f.thread, order=order, defined_at=f.at),
                )
            )
            g.add_edge(
                Edge(
                    f"{thr(f.thread)}>{fn(f.name)}",
                    "RUNS",
                    thr(f.thread),
                    fn(f.name),
                    {"order": order},
                )
            )
            if f.instance is not None:
                g.add_edge(
                    Edge(
                        f"{inst(f.instance)}>{fn(f.name)}", "PROVIDES", inst(f.instance), fn(f.name)
                    )
                )
    return g
