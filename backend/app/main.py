from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.analyzer import analyze_java_project
from app.database import db
from app.graph_store import load_project_graph, save_project_graph
from app.clustering import discover_microservices
from app.graph_store import load_project_graph, save_cluster_assignments, save_project_graph
from app.llm_service import generate_semantic_recommendations


from typing import Literal
from app.clustering import discover_microservices, simulate_architecture_change
from app.graph_store import (
    save_project_graph,
    load_project_graph,
    save_cluster_assignments,
    save_decision,
    list_decisions,
)

# Automatically points to mono_micro/sample-monoliths/spring-petclinic
WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MONOLITH_PATH = WORKSPACE_ROOT / "sample-monoliths" / "spring-petclinic"


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    db.close()


app = FastAPI(
    title="Monolith-to-Microservices Platform API",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class AnalyzeRequest(BaseModel):
    project_id: str = "spring-petclinic"
    project_path: str | None = None  # Defaults to sample-monoliths/spring-petclinic


@app.get("/")
def root():
    return {"message": "Migration Platform API is running"}


@app.get("/health")
def health():
    return {
        "api": "ok",
        "neo4j": db.check_status(),
    }


@app.post("/analyze")
def analyze_monolith(req: AnalyzeRequest):
    """Parse a Java monolith with Tree-sitter and store its graph in Neo4j."""
    target_path = req.project_path or str(DEFAULT_MONOLITH_PATH)

    try:
        result = analyze_java_project(target_path)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))

    save_project_graph(req.project_id, result["nodes"], result["edges"])

    return {
        "status": "analyzed_and_saved",
        "project_id": req.project_id,
        "summary": result["summary"],
    }


@app.get("/graph/{project_id}")
def get_project_graph(project_id: str):
    """Return the stored dependency graph from Neo4j (used later by React Flow)."""
    graph = load_project_graph(project_id)
    if not graph["nodes"]:
        raise HTTPException(status_code=404, detail=f"No graph found for '{project_id}'")
    return graph

class ClusterRequest(BaseModel):
    project_id: str = "spring-petclinic"
    resolution: float = 1.0  # Try 1.0 (coarse) vs 1.5 (fine-grained)


@app.post("/cluster")
def cluster_monolith(req: ClusterRequest):
    """Run Louvain clustering on a stored Neo4j graph and return candidate microservices."""
    graph = load_project_graph(req.project_id)
    if not graph["nodes"]:
        raise HTTPException(
            status_code=404,
            detail=f"Project '{req.project_id}' not found. Run POST /analyze first.",
        )

    plan = discover_microservices(graph["nodes"], graph["edges"], resolution=req.resolution)
    save_cluster_assignments(req.project_id, plan["assignments"])

    # Omit the flat lookup map from the API response to keep JSON clean
    plan.pop("assignments", None)
    return {"project_id": req.project_id, **plan}

@app.post("/recommend")
def recommend_migration_plan(req: ClusterRequest):
    """Run Louvain clustering + local LLM (Ollama) semantic naming & migration advice."""
    graph = load_project_graph(req.project_id)
    if not graph["nodes"]:
        raise HTTPException(
            status_code=404,
            detail=f"Project '{req.project_id}' not found. Run POST /analyze first.",
        )

    plan = discover_microservices(graph["nodes"], graph["edges"], resolution=req.resolution)
    save_cluster_assignments(req.project_id, plan["assignments"])
    plan.pop("assignments", None)

    try:
        return generate_semantic_recommendations(req.project_id, plan)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))


class ServiceMerge(BaseModel):
    source_service: str
    target_service: str


class SimulateRequest(BaseModel):
    project_id: str = "spring-petclinic"
    baseline_resolution: float = Field(default=1.0, ge=0.2, le=3.0)
    merges: list[ServiceMerge] = Field(default_factory=list)
    class_moves: dict[str, str] = Field(default_factory=dict)
    apply_to_graph: bool = False


class DecisionRequest(BaseModel):
    project_id: str = "spring-petclinic"
    action: Literal[
        "CONFIRM",
        "REJECT",
        "MOVE_CLASS",
        "MERGE_SERVICES",
        "RENAME_SERVICE",
        "CREATE_SERVICE",
        "APPROVE_TARGET",
    ]
    author: str = "architect"
    target: str
    comment: str = ""
    impact_verdict: str = "N/A"


@app.post("/simulate")
def simulate_decomposition_edit(req: SimulateRequest):
    """Simulate architect edits (merges or class moves) and compute Before vs. After impact."""
    graph = load_project_graph(req.project_id)
    if not graph["nodes"]:
        raise HTTPException(
            status_code=404,
            detail=f"Project '{req.project_id}' not found. Run POST /analyze first.",
        )

    try:
        result = simulate_architecture_change(
            graph["nodes"],
            graph["edges"],
            baseline_resolution=req.baseline_resolution,
            merges=[m.model_dump() for m in req.merges],
            class_moves=req.class_moves,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if req.apply_to_graph:
        save_cluster_assignments(req.project_id, result["assignments"])

    result.pop("assignments", None)
    return {
        "project_id": req.project_id,
        "applied_to_graph": req.apply_to_graph,
        **result,
    }


@app.post("/decisions")
def create_decision(req: DecisionRequest):
    """Record an architect decision and rationale in Neo4j."""
    return save_decision(req.project_id, req.model_dump())


@app.get("/decisions/{project_id}")
def get_decision_history(project_id: str):
    """Return the chronological history of architectural decisions for a project."""
    return {
        "project_id": project_id,
        "decisions": list_decisions(project_id),
    }