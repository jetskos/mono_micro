from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.analyzer import analyze_java_project
from app.database import db
from app.graph_store import load_project_graph, save_project_graph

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