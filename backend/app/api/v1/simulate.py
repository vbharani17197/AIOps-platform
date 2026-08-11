"""Simulation API: trigger synthetic incident scenarios (OPERATOR or higher).

POST /api/v1/simulate  {"scenario": "B", "duration_minutes": 20}
GET  /api/v1/simulate/scenarios
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.v1.auth import require_role
from app.core.db import get_db
from app.models.core import RoleName
from app.observability.generator import SCENARIOS, run_scenario

router = APIRouter(prefix="/simulate", tags=["simulation"])


class SimulateRequest(BaseModel):
    scenario: str | None = Field(
        default=None, description="A–E, or null for baseline-only traffic"
    )
    duration_minutes: int = Field(default=20, ge=1, le=180)
    interval_seconds: int = Field(default=15, ge=5, le=300)
    environment: str = Field(default="production", max_length=32)
    seed: int | None = None


class ScenarioInfo(BaseModel):
    key: str
    name: str
    description: str
    target: str


@router.get("/scenarios", response_model=list[ScenarioInfo])
def list_scenarios(_: object = Depends(require_role(RoleName.VIEWER))):
    return [
        ScenarioInfo(key=s.key, name=s.name, description=s.description, target=s.target)
        for _, s in sorted(SCENARIOS.items())
    ]


@router.post("")
def simulate(
    req: SimulateRequest,
    db: Session = Depends(get_db),
    _: object = Depends(require_role(RoleName.OPERATOR)),
) -> dict:
    if req.scenario is not None and req.scenario not in SCENARIOS:
        raise HTTPException(status_code=422, detail=f"unknown scenario '{req.scenario}'")
    return run_scenario(
        db,
        req.scenario,
        duration_minutes=req.duration_minutes,
        interval_seconds=req.interval_seconds,
        environment=req.environment,
        seed=req.seed,
    )
