"""``HalSource``: a LinuxCNC HAL configuration, read from its files, as a read-only
``GraphSource``.

The files are read once (``load_ini`` / ``load_files``); queries run on the resulting graph
(``InMemorySource``), so expanding is instant. Read-only, by design: the P0 HAL-to-Device
boundary contract (cadcam-kg targets/linuxcnc/docs/P0-hal-to-device.md) keeps tools out of a
running machine's HAL, and these are files anyway. No live changes yet (a later source reads a
running HAL through LinuxCNC's ``hal`` module).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from qt_graphkit.model import Subgraph
from qt_graphkit.sources import (
    Capability,
    GraphEdit,
    GraphQuery,
    InMemorySource,
    NotSupported,
    QuerySpec,
    SourceDescription,
)

from qt_graphkit_linuxcnc.graph import PREFIX, TYPES, node_id, to_graph
from qt_graphkit_linuxcnc.hal import HalConfig, load_files, load_ini
from qt_graphkit_linuxcnc.pins import PinCatalogue

Pins = PinCatalogue | str | Path | None  # a catalogue, or a LinuxCNC checkout to build one from


def catalogue(pins: Pins) -> PinCatalogue | None:
    if pins is None or isinstance(pins, PinCatalogue):
        return pins
    return PinCatalogue.from_source(pins)


WIRING = frozenset({"HAS_PIN", "DRIVES", "FEEDS", "LINKS"})

QUERIES = (
    QuerySpec(
        "overview",
        "Overview (components and threads)",
        (),
        "Modules, component instances, threads and their functions; no pins or signals.",
    ),
    QuerySpec("everything", "Everything", (), "Every node, up to the limit."),
    QuerySpec(
        "signal",
        "Signal",
        ("name",),
        "A signal, the pins that write and read it, and their components.",
    ),
    QuerySpec(
        "component",
        "Component",
        ("name",),
        "A component instance (e.g. pid.0), its pins, the signals on them, and its functions.",
    ),
    QuerySpec(
        "thread",
        "Thread",
        ("name",),
        "A thread (e.g. servo-thread), its functions in order, and the components providing them.",
    ),
    QuerySpec(
        "pin",
        "Pin",
        ("name",),
        "A pin, its component, and the signal it is on with the signal's other pins.",
    ),
)

OVERVIEW_TYPES = frozenset({"HalModule", "HalInstance", "HalThread", "HalFunction"})


class HalSource:
    def __init__(self, config: HalConfig, name: str | None = None) -> None:
        self.config = config
        self.graph = to_graph(config)
        self._memory = InMemorySource(self.graph, TYPES, name=f"HAL: {name or config.name}")
        self._description = replace(
            self._memory.describe(), capabilities=Capability.QUERY, queries=QUERIES, editable={}
        )

    @classmethod
    def from_ini(
        cls,
        path: str | Path,
        hallib: str | Path | None = None,
        env: Mapping[str, str] | None = None,
        pins: Pins = None,
    ) -> HalSource:
        """``pins``: pin directions and types from a LinuxCNC checkout (or a built catalogue)."""
        return cls(load_ini(path, env, hallib, catalogue(pins)))

    @classmethod
    def from_files(
        cls,
        paths,
        hallib: str | Path | None = None,
        env: Mapping[str, str] | None = None,
        name: str = "",
        pins: Pins = None,
    ) -> HalSource:
        config = load_files(paths, None, env, hallib, catalogue(pins))
        config.name = name or Path(next(iter(config.files), "HAL")).stem
        return cls(config)

    @property
    def warnings(self) -> list[str]:
        """What the reader could not read, with ``file:line`` (hosts may show these)."""
        return self.config.warnings

    # ---- protocol ----------------------------------------------------------------------
    def describe(self) -> SourceDescription:
        return self._description

    def subscribe(self, listener):
        raise NotSupported("a HAL configuration read from files does not change")

    def apply(self, edit: GraphEdit) -> None:
        raise NotSupported("HAL configurations are read-only here")

    def query(self, q: GraphQuery) -> Subgraph:
        if q.named is None:
            return self._memory.query(q)
        if q.named in ("overview", "everything"):
            nodes = [
                n
                for n in self.graph.nodes.values()
                if q.named == "everything" or n.type in OVERVIEW_TYPES
            ]
            nodes = [n for n in nodes if n.id not in q.shown]
            picked = {n.id for n in nodes[: q.limit]}
            edges = tuple(
                e
                for e in self.graph.edges.values()
                if e.source in picked | q.shown and e.target in picked | q.shown
            )
            truncated = len(nodes) > q.limit
            note = f"limit {q.limit} reached; {len(nodes)} nodes" if truncated else ""
            return Subgraph(
                tuple(self.graph.node(i) for i in picked), edges, truncated, note, len(nodes)
            )
        spec = self._description.query_spec(q.named)
        missing = [p for p in spec.params if p not in q.params]
        if missing:
            raise ValueError(f"query {q.named!r} needs {missing}")
        kind = {
            "signal": "HalSignal",
            "component": "HalInstance",
            "thread": "HalThread",
            "pin": "HalPin",
        }[q.named]
        seed = self.find(kind, q.params["name"])
        depth, edge_types = {
            "signal": (2, WIRING),
            "component": (2, WIRING | {"PROVIDES", "LOADS"}),
            "thread": (2, frozenset({"RUNS", "PROVIDES"})),
            "pin": (2, WIRING),
        }[q.named]
        return self._memory.query(
            GraphQuery(
                seeds=(seed,),
                depth=depth,
                edge_types=frozenset(edge_types),
                limit=q.limit,
                shown=q.shown,
            )
        )

    # ---- helpers -----------------------------------------------------------------------
    def find(self, node_type: str, name: str) -> str:
        """A node id from a HAL name (``pid.0``) or an id (``inst:pid.0``)."""
        name = name.strip()
        if name in self.graph and self.graph.node(name).type == node_type:
            return name
        nid = node_id(node_type, name)
        if nid in self.graph:
            return nid
        raise KeyError(f"no {PREFIX[node_type]} {name!r} in {self.config.name}")
