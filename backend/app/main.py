from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.analyzer import analyze_java_project
from app.database import db
from app.graph_store import load_project_graph, save_project_graph
from app.clustering import discover_microservices
from app.graph_store import load_project_graph, save_cluster_assignments, save_project_graph
from app.llm_service import generate_semantic_recommendations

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