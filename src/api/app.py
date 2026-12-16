from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import os

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from src.api.routes.collection import router as collection_router
from src.api.routes.fleet import router as fleet_router
from src.api.routes.approvals import router as approvals_router
from src.api.routes.agent import router as agent_router
from src.plan_draft_store import PlanDraftStore


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_ROOT = PROJECT_ROOT / "frontend"

@asynccontextmanager
async def lifespan(application: FastAPI):
    load_dotenv(PROJECT_ROOT / ".env")
    draft_db_path = os.getenv("DAWR_PLAN_DRAFT_DB")
    application.state.plan_draft_store = PlanDraftStore(draft_db_path or None)
    yield


app = FastAPI(
    title="DAWR API",
    description="DAWR local operations workspace with read-only Collection and Fleet APIs and synthetic plan review.",
    version="0.2.0",
    lifespan=lifespan,
)

app.include_router(collection_router, prefix="/api/v1")
app.include_router(fleet_router, prefix="/api/v1")
app.include_router(approvals_router, prefix="/api/v1")
app.include_router(agent_router, prefix="/api/v1")


@app.get("/api/v1/health/live", tags=["system"])
def liveness() -> dict[str, str]:
    """Process liveness only; this endpoint does not claim database readiness."""

    return {"status": "ok", "service": "dawr-api", "version": app.version}


if FRONTEND_ROOT.is_dir():
    app.mount(
        "/static",
        StaticFiles(directory=FRONTEND_ROOT / "static"),
        name="frontend-static",
    )

    @app.get("/", include_in_schema=False)
    def frontend_index() -> FileResponse:
        return FileResponse(FRONTEND_ROOT / "index.html")
