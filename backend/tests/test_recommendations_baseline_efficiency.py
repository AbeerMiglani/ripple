"""
Regression: efficiency_gain must compare post-cascade with post-cascade.

Every candidate is scored by the efficiency of its network *after* the
cascade. When the stored run carried no global_efficiency_after (rows written
before the column existed), the engine used the efficiency of the *intact*
network as the baseline instead, so every efficiency_gain came out negative
and the "network efficiency" claim on each card was wrong.
"""

from __future__ import annotations

import uuid

import networkx as nx

from app.models.network import SimulationResult
from app.services.recommendations import get_recommendations
from app.simulation.cascade import calculate_global_efficiency, run_cascade


def _node(G: nx.DiGraph, name: str, capacity: float, load: float, population: int) -> str:
    node_id = str(uuid.uuid4())
    G.add_node(
        node_id,
        name=name,
        display_name=name,
        capacity=capacity,
        current_load=load,
        failure_threshold=1.0,
        population_served=population,
        node_type="power_substation",
        status="operational",
    )
    return node_id


def _overload_chain() -> tuple[nx.DiGraph, str]:
    G = nx.DiGraph()
    a = _node(G, "Source A", 50.0, 20.0, 500)
    b = _node(G, "Substation B", 12.0, 5.0, 1000)
    c = _node(G, "Substation C", 12.0, 5.0, 2000)
    d = _node(G, "Substation D", 6.0, 5.0, 3000)
    for u, v in ((a, b), (a, c), (c, d), (b, d)):
        G.add_edge(u, v, weight=1.0, capacity=100.0, edge_type="depends_on")
    return G, a


def _simulation(G: nx.DiGraph, initial: str, *, store_efficiency: bool) -> tuple[SimulationResult, float]:
    waves, _, eff_after, _, _ = run_cascade(G, [initial], enforce_edge_semantics=True)
    sim = SimulationResult(
        id=uuid.uuid4(),
        network_id=uuid.uuid4(),
        status="completed",
        initial_failures=[initial],
        waves=waves,
        total_failed=sum(len(w["failed_node_ids"]) for w in waves),
        global_efficiency_after=eff_after if store_efficiency else None,
    )
    return sim, eff_after


def test_missing_stored_efficiency_gives_the_same_gains_as_a_stored_one():
    G, a = _overload_chain()
    stored, eff_after = _simulation(G, a, store_efficiency=True)
    missing, _ = _simulation(G, a, store_efficiency=False)
    assert missing.global_efficiency_after is None
    # The two baselines this regression is about really differ here.
    assert calculate_global_efficiency(G) > eff_after

    with_value = get_recommendations(simulation=stored, G_baseline=G, limit=10)
    without_value = get_recommendations(simulation=missing, G_baseline=G, limit=10)

    assert with_value, "fixture must produce at least one recommendation"
    assert [r.efficiency_gain for r in without_value] == [r.efficiency_gain for r in with_value]
    assert [r.failures_prevented for r in without_value] == [r.failures_prevented for r in with_value]
