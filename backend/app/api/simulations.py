from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.config import settings
from app.db.postgres import get_db
from app.models.network import Network, Node, Scenario, SimulationResult
from app.schemas.simulation import SimulationCreate, SimulationResponse, WaveSchema
from app.security import enforce_rate_limit, require_operator, require_viewer
from app.services.recommendation_cache import MAX_RECOMMENDATIONS, cached_recommendations
from app.services.recommendations import MitigationRecommendation
from app.simulation.runner import run_simulation_inline, run_simulation_task

#: Re-exported: these were declared inline here and had already drifted from
#: app.schemas.simulation by two fields. There is now one definition, and this
#: module is still the import site every existing caller and test expects.
__all__ = ["SimulationCreate", "SimulationResponse", "WaveSchema", "router"]

router = APIRouter(
    prefix="/simulations",
    tags=["Simulations"],
    # Rate limit runs before auth: FastAPI resolves dependencies in order and
    # stops at the first exception, so an auth check listed first would let a
    # bad or missing API key 401 before the limiter ever saw the request --
    # unlimited-rate key brute forcing. The limiter has to see every request
    # regardless of whether it turns out to be authenticated.
    dependencies=[Depends(enforce_rate_limit), Depends(require_viewer)],
)
logger = logging.getLogger(__name__)


@router.post("", response_model=SimulationResponse)
def create_simulation(
    req: SimulationCreate,
    db: Session = Depends(get_db),
    _operator=Depends(require_operator),
):
    """Trigger a new cascading failure simulation."""
    net = db.query(Network).filter(Network.id == req.network_id).first()
    if not net:
        raise HTTPException(status_code=404, detail="Network not found")

    requested_ids = {str(node_id) for node_id in req.initial_failures}
    # Look up only the requested ids: an OSM-scale network has tens of
    # thousands of nodes, and loading all of them per request was wasted work.
    known_ids = {
        str(node_id)
        for (node_id,) in db.query(Node.id)
        .filter(Node.network_id == req.network_id, Node.id.in_(list(req.initial_failures)))
        .all()
    }
    if requested_ids - known_ids:
        raise HTTPException(status_code=422, detail="initial_failures contains nodes outside this network")

    if req.scenario_id:
        scenario = (
            db.query(Scenario)
            .filter(Scenario.id == req.scenario_id, Scenario.network_id == req.network_id)
            .first()
        )
        if not scenario:
            raise HTTPException(status_code=404, detail="Scenario not found for this network")
        # The run becomes the scenario's cached result, and /scenarios/compare
        # pairs that result with a baseline by the *scenario's* failures. A run
        # started from different failures would be compared as if it had not
        # been, so the request must replay the scenario's own initial event.
        if requested_ids != {str(node_id) for node_id in scenario.initial_failures}:
            raise HTTPException(
                status_code=422,
                detail="initial_failures must match the scenario's initial_failures",
            )

    sim = SimulationResult(
        network_id=req.network_id,
        scenario_id=req.scenario_id,
        initial_failures=[str(uid) for uid in req.initial_failures],
        status="pending",
    )
    db.add(sim)
    db.commit()
    db.refresh(sim)

    if settings.simulation_execution == "inline":
        # No worker on this host: run it now and answer with the finished
        # (or failed) run. A failure is recorded on the row, not raised.
        run_simulation_inline(
            db,
            simulation_id=str(sim.id),
            network_id=str(req.network_id),
            initial_failures=[str(uid) for uid in req.initial_failures],
            scenario_id=str(req.scenario_id) if req.scenario_id else None,
        )
        db.refresh(sim)
        return sim

    # Dispatch after the durable row exists. A dispatch failure is recorded so
    # callers never poll a permanently pending job.
    try:
        run_simulation_task.delay(
            simulation_id=str(sim.id),
            network_id=str(req.network_id),
            initial_failures=[str(uid) for uid in req.initial_failures],
            scenario_id=str(req.scenario_id) if req.scenario_id else None,
        )
    except Exception:
        logger.exception("failed to dispatch simulation %s", sim.id)
        sim.status = "failed"
        sim.error_message = "Simulation dispatch failed"
        db.commit()
        raise HTTPException(status_code=503, detail="Simulation queue unavailable")

    return sim


@router.get("/{sim_id}", response_model=SimulationResponse)
def get_simulation(sim_id: uuid.UUID, db: Session = Depends(get_db)):
    """Fetch the status and results of a simulation."""
    sim = db.query(SimulationResult).filter(SimulationResult.id == sim_id).first()
    if not sim:
        raise HTTPException(status_code=404, detail="Simulation not found")
    return sim


@router.get(
    "/{sim_id}/recommendations",
    response_model=list[MitigationRecommendation],
    summary="Get Deterministic Mitigation Recommendations",
    description=(
        "Returns a deterministically ranked list of mitigation interventions for a completed simulation. "
        "Each candidate is re-simulated in memory against the Motter-Lai cascade model to verify genuine failure "
        "reduction, population protection, and efficiency gain. Every recommendation includes a ready-to-post "
        "scenario_payload for 1-click execution in the UI."
    ),
)
def get_simulation_recommendations(
    sim_id: uuid.UUID,
    limit: int = Query(default=10, ge=1, le=MAX_RECOMMENDATIONS, description="Max recommendations to return"),
    db: Session = Depends(get_db),
):
    """Fetch mitigation recommendations for a completed simulation."""
    sim = db.query(SimulationResult).filter(SimulationResult.id == sim_id).first()
    if not sim:
        raise HTTPException(status_code=404, detail="Simulation not found")

    if sim.status != "completed":
        raise HTTPException(
            status_code=400,
            detail=f"Simulation status is '{sim.status}'. Recommendations are only available for completed simulations.",
        )

    return cached_recommendations(simulation=sim, db=db, limit=limit)
