"""A scenario's ``add_edge`` on a pair of assets that is already linked.

A ``DiGraph`` holds one edge per ordered pair, so a second typed link has to be
merged into the first. ``build_graph`` always did that for database rows, but
the scenario path called ``G.add_edge`` directly: the new link's service was
ignored and its capacity replaced the old one.
"""

from __future__ import annotations

import copy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import networkx as nx

from app.services.graph_build import build_graph
from app.simulation.cascade import run_cascade
from app.simulation.scenario import apply_scenario_modifications
from app.simulation.semantics import edge_services

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _add_edge(source="S", target="H", edge_type="water_supply", capacity=10.0, **extra):
    return {
        "type": "add_edge",
        "source": source,
        "target": target,
        "edge_type": edge_type,
        "capacity": capacity,
        **extra,
    }


def _linked_graph(*, both_directions: bool = False) -> nx.DiGraph:
    """S feeds H with power, in the shape ``build_graph`` writes."""
    G = nx.DiGraph()
    G.add_nodes_from(["S", "H"])
    pairs = [("S", "H"), ("H", "S")] if both_directions else [("S", "H")]
    for u, v in pairs:
        G.add_edge(
            u, v, weight=2.0, capacity=50.0, edge_type="power_supply", edge_types={"power_supply"}
        )
    return G


def _snapshot(G: nx.DiGraph):
    """Deep, so that a change inside a shared ``edge_types`` set shows up."""
    return copy.deepcopy((dict(G.nodes(data=True)), list(G.edges(data=True))))


def test_second_link_type_is_merged_into_the_existing_edge():
    G_mod = apply_scenario_modifications(_linked_graph(), [_add_edge()])

    edge = G_mod.edges["S", "H"]
    assert edge["edge_types"] == {"power_supply", "water_supply"}
    assert edge["capacity"] == 60.0
    assert edge_services(edge) == {"power", "water"}
    assert not G_mod.has_edge("H", "S"), "a one-way link must not appear in reverse"


def test_bidirectional_link_is_merged_in_both_directions():
    G_mod = apply_scenario_modifications(
        _linked_graph(both_directions=True), [_add_edge(is_bidirectional=True)]
    )

    for u, v in [("S", "H"), ("H", "S")]:
        edge = G_mod.edges[u, v]
        assert edge["edge_types"] == {"power_supply", "water_supply"}, (u, v)
        assert edge["capacity"] == 60.0, (u, v)


def test_bidirectional_link_merges_only_where_an_edge_exists():
    """Each direction is its own edge: one can merge while the other is new."""
    forward = apply_scenario_modifications(_linked_graph(), [_add_edge(is_bidirectional=True)])
    assert forward.edges["S", "H"]["capacity"] == 60.0
    assert forward.edges["H", "S"]["capacity"] == 10.0
    assert edge_services(forward.edges["H", "S"]) == {"water"}

    # The existing edge is now the reverse direction of the modification.
    reverse = apply_scenario_modifications(
        _linked_graph(), [_add_edge(source="H", target="S", is_bidirectional=True)]
    )
    assert reverse.edges["S", "H"]["capacity"] == 60.0
    assert edge_services(reverse.edges["S", "H"]) == {"power", "water"}
    assert reverse.edges["H", "S"]["capacity"] == 10.0
    assert edge_services(reverse.edges["H", "S"]) == {"water"}


def test_input_graph_is_not_mutated():
    """``G.copy()`` shares attribute values, so the type set must be replaced."""
    G = _linked_graph(both_directions=True)
    before = _snapshot(G)
    original_sets = {(u, v): d["edge_types"] for u, v, d in G.edges(data=True)}

    G_mod = apply_scenario_modifications(
        G, [_add_edge(is_bidirectional=True), _add_edge(edge_type="road_link")]
    )

    assert _snapshot(G) == before
    for (u, v), types in original_sets.items():
        assert G_mod.edges[u, v]["edge_types"] is not types, (u, v)


def test_two_modifications_on_an_unlinked_pair_are_merged():
    G = nx.DiGraph()
    G.add_nodes_from(["S", "H"])

    G_mod = apply_scenario_modifications(
        G, [_add_edge(edge_type="power_supply", capacity=50.0), _add_edge()]
    )

    assert G_mod.edges["S", "H"]["capacity"] == 60.0
    assert edge_services(G_mod.edges["S", "H"]) == {"power", "water"}
    assert G.number_of_edges() == 0


def test_edge_with_only_the_singular_type_keeps_it():
    """Graphs built elsewhere carry ``edge_type`` alone."""
    G = nx.DiGraph()
    G.add_edge("S", "H", capacity=50.0, edge_type="power_supply")

    G_mod = apply_scenario_modifications(G, [_add_edge()])

    assert G_mod.edges["S", "H"]["edge_types"] == {"power_supply", "water_supply"}
    assert "edge_types" not in G.edges["S", "H"]


def test_scenario_link_matches_the_same_link_stored_in_the_database():
    """Adding a link by scenario or by a second ``edges`` row is the same network."""

    def node(node_id):
        return SimpleNamespace(
            id=node_id, name=node_id, node_type="hospital", capacity=100.0, current_load=10.0,
            failure_threshold=1.0, population_served=0, status="operational",
        )

    def row(edge_type, weight, capacity):
        return SimpleNamespace(
            source_id="S", target_id="H", edge_type=edge_type, weight=weight, capacity=capacity,
            is_bidirectional=True,
        )

    nodes = [node("S"), node("H")]
    power, water = row("power_supply", 2.0, 50.0), row("water_supply", 3.0, 10.0)

    stored = build_graph(nodes, [power, water])
    by_scenario = apply_scenario_modifications(
        build_graph(nodes, [power]), [_add_edge(weight=3.0, is_bidirectional=True)]
    )

    assert _snapshot(by_scenario) == _snapshot(stored)


def test_cascade_sees_the_service_of_the_added_link():
    """A second water feed keeps a hospital online when its first one fails."""
    G = nx.DiGraph()
    for node_id, node_type in [("S", "utility"), ("WATER", "utility"), ("H", "hospital")]:
        G.add_node(
            node_id, node_type=node_type, current_load=1.0, capacity=1_000.0,
            failure_threshold=1.0, population_served=0,
        )
    for source, edge_type in [("S", "power_supply"), ("WATER", "water_supply")]:
        G.add_edge(source, "H", capacity=50.0, edge_type=edge_type, edge_types={edge_type})

    def failed(graph):
        waves, *_ = run_cascade(graph, ["WATER"], enforce_edge_semantics=True)
        return set(waves[-1]["cumulative_failed_node_ids"])

    assert failed(G) == {"WATER", "H"}
    assert failed(apply_scenario_modifications(G, [_add_edge()])) == {"WATER"}


def test_scenario_module_does_not_load_the_persistence_layer():
    """Sharing the merge must not pull ``app.models`` / ``app.db`` in here."""
    code = (
        "import sys, app.simulation.scenario\n"
        "bad = [m for m in sys.modules if m.startswith(('app.models', 'app.db', 'app.services'))]\n"
        "sys.exit(', '.join(bad) or 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=BACKEND_DIR, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
