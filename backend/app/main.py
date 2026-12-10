import io
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from neo4j.exceptions import ConstraintError
from pydantic import BaseModel, Field, field_validator

from app.analyzer import analyze_java_project
from app.auth import (
    authenticate_user,
    create_access_token,
    get_current_user,
    hash_password,
    require_roles,
)
from app.clustering import discover_microservices, simulate_architecture_change
from app.database import db
from app.export_service import build_blueprint_zip
from app.graph_store import (
    create_user,
    delete_project,
    delete_user,
    get_user,
    list_decisions,
    list_project_summaries,
    list_users,
    load_project_graph,
    save_assignments_and_decision,
    save_cluster_assignments,
    save_decision,
    save_project_graph,
    seed_demo_users,
    update_user_role,
)
from app.llm_service import generate_semantic_recommendations
from app.rag_service import answer_architecture_question

logger = logging.getLogger(__name__)
WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_MONOLITHS_ROOT = (WORKSPACE_ROOT / "sample-monoliths").resolve()
DEFAULT_MONOLITH_PATH = SAMPLE_MONOLITHS_ROOT / "spring-petclinic"
PROJECT_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]+$")
ALL_ROLES = ("DEVELOPER", "ARCHITECT", "ADMIN")
ARCHITECT_ROLES = ("ARCHITECT", "ADMIN")
ADMIN_ROLE = ("ADMIN",)
SAFE_USER_FIELDS = ("username", "full_name", "role")

DEMO_USERS = (
    {
        "username": "admin",
        "password": "admin123",
        "role": "ADMIN",
        "full_name": "System Admin",
    },
    {
        "username": "architect",
        "password": "architect123",
        "role": "ARCHITECT",
        "full_name": "Lead Architect",
    },
    {
        "username": "developer",
        "password": "developer123",
        "role": "DEVELOPER",
        "full_name": "Backend Developer",
    },
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_demo_users(
        [
            {
                "username": user["username"],
                "full_name": user["full_name"],
                "role": user["role"],
                "password_hash": hash_password(user["password"]),
            }
            for user in DEMO_USERS
        ]
    )
    yield
    db.close()


app = FastAPI(
    title="Monolith-to-Microservices Platform API",
    version="0.3.0",
    lifespan=lifespan,
)

cors_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def validate_project_id(project_id: str) -> str:
    if not PROJECT_ID_PATTERN.fullmatch(project_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="project_id may contain only letters, numbers, underscores, and hyphens",
        )
    return project_id


def resolve_project_path(project_id: str, project_path: str | None = None) -> Path:
    validate_project_id(project_id)
    if project_path:
        requested_path = Path(project_path)
        if not requested_path.is_absolute():
            requested_path = WORKSPACE_ROOT / requested_path
        target = requested_path.resolve()
    else:
        target = (SAMPLE_MONOLITHS_ROOT / project_id).resolve()
    try:
        target.relative_to(SAMPLE_MONOLITHS_ROOT)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="project_path must resolve inside sample-monoliths",
        ) from None
    return target


def _safe_user(user: dict) -> dict:
    return {key: user[key] for key in SAFE_USER_FIELDS}


def _validate_username(username: str) -> str:
    if not PROJECT_ID_PATTERN.fullmatch(username):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="username may contain only letters, numbers, underscores, and hyphens",
        )
    return username


def _project_ids_in_storage() -> dict[str, dict]:
    return {summary["project_id"]: summary for summary in list_project_summaries()}


class AnalyzeRequest(BaseModel):
    project_id: str = "spring-petclinic"
    project_path: str | None = None

    @field_validator("project_id")
    @classmethod
    def valid_project_id(cls, value: str) -> str:
        if not PROJECT_ID_PATTERN.fullmatch(value):
            raise ValueError("project_id may contain only letters, numbers, underscores, and hyphens")
        return value


class ClusterRequest(BaseModel):
    project_id: str = "spring-petclinic"
    resolution: float = 1.0

    @field_validator("project_id")
    @classmethod
    def valid_project_id(cls, value: str) -> str:
        if not PROJECT_ID_PATTERN.fullmatch(value):
            raise ValueError("project_id may contain only letters, numbers, underscores, and hyphens")
        return value


class ServiceMerge(BaseModel):
    source_service: str
    target_service: str


class SimulateRequest(BaseModel):
    project_id: str = "spring-petclinic"
    baseline_resolution: float = Field(default=1.0, ge=0.2, le=3.0)
    merges: list[ServiceMerge] = Field(default_factory=list)
    class_moves: dict[str, str] = Field(default_factory=dict)
    apply_to_graph: bool = False
    decision_comment: str | None = None

    @field_validator("project_id")
    @classmethod
    def valid_project_id(cls, value: str) -> str:
        if not PROJECT_ID_PATTERN.fullmatch(value):
            raise ValueError("project_id may contain only letters, numbers, underscores, and hyphens")
        return value


class LoginRequest(BaseModel):
    username: str
    password: str


class CreateUserRequest(BaseModel):
    username: str
    full_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=256)
    role: Literal["ADMIN", "ARCHITECT", "DEVELOPER"]


class UpdateRoleRequest(BaseModel):
    role: Literal["ADMIN", "ARCHITECT", "DEVELOPER"]


class DecisionRequest(BaseModel):
    project_id: str = "spring-petclinic"
    action: Literal[
        "COMMENT",
        "CONFIRM",
        "REJECT",
        "MOVE_CLASS",
        "MERGE_SERVICES",
        "RENAME_SERVICE",
        "CREATE_SERVICE",
        "APPROVE_TARGET",
    ]
    author: str | None = None
    target: str
    comment: str = ""
    impact_verdict: str = "N/A"

    @field_validator("project_id")
    @classmethod
    def valid_project_id(cls, value: str) -> str:
        if not PROJECT_ID_PATTERN.fullmatch(value):
            raise ValueError("project_id may contain only letters, numbers, underscores, and hyphens")
        return value


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    project_id: str = "spring-petclinic"
    question: str = Field(..., min_length=2, max_length=1500)
    history: list[ChatMessage] = Field(default_factory=list)

    @field_validator("project_id")
    @classmethod
    def valid_project_id(cls, value: str) -> str:
        if not PROJECT_ID_PATTERN.fullmatch(value):
            raise ValueError("project_id may contain only letters, numbers, underscores, and hyphens")
        return value


@app.get("/")
def root():
    return {"message": "Migration Platform API is running"}


@app.get("/health")
def health():
    try:
        response = httpx.get(
            f"{os.getenv('OLLAMA_BASE_URL', 'http://localhost:11434').rstrip('/')}/api/tags",
            timeout=2.0,
        )
        response.raise_for_status()
        ollama_status = "connected"
    except (httpx.HTTPError, ValueError) as exc:
        ollama_status = f"error: {type(exc).__name__} - {exc}"
    return {
        "api": "ok",
        "neo4j": db.check_status(),
        "ollama": ollama_status,
    }


@app.post("/auth/login")
def login(req: LoginRequest):
    user = authenticate_user(req.username, req.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {
        "access_token": create_access_token(user),
        "token_type": "bearer",
        "user": user,
    }


@app.get("/auth/me")
def read_current_user(user: Annotated[dict, Depends(get_current_user)]):
    return _safe_user(user)


@app.get("/users")
def get_users(_: Annotated[dict, Depends(require_roles(*ADMIN_ROLE))]):
    return list_users()


@app.post("/users", status_code=status.HTTP_201_CREATED)
def add_user(
    req: CreateUserRequest,
    _: Annotated[dict, Depends(require_roles(*ADMIN_ROLE))],
):
    _validate_username(req.username)
    if get_user(req.username):
        raise HTTPException(status_code=409, detail="Username already exists")
    try:
        return create_user(
            {
                "username": req.username,
                "full_name": req.full_name,
                "role": req.role,
                "password_hash": hash_password(req.password),
            }
        )
    except ConstraintError:
        raise HTTPException(status_code=409, detail="Username already exists") from None


@app.patch("/users/{username}/role")
def change_user_role(
    username: str,
    req: UpdateRoleRequest,
    current_user: Annotated[dict, Depends(require_roles(*ADMIN_ROLE))],
):
    _validate_username(username)
    if username == current_user["username"] and req.role != "ADMIN":
        raise HTTPException(
            status_code=400,
            detail="An administrator cannot remove their own administrator role",
        )
    updated = update_user_role(username, req.role)
    if updated is None:
        raise HTTPException(status_code=404, detail="User not found")
    return updated


@app.delete("/users/{username}")
def remove_user(
    username: str,
    current_user: Annotated[dict, Depends(require_roles(*ADMIN_ROLE))],
):
    _validate_username(username)
    if username == current_user["username"] and current_user["role"] == "ADMIN":
        raise HTTPException(status_code=400, detail="Cannot delete your own admin account")
    if not delete_user(username):
        raise HTTPException(status_code=404, detail="User not found")
    return {"status": "deleted", "username": username}


@app.get("/projects")
def get_projects(_: Annotated[dict, Depends(require_roles(*ALL_ROLES))]):
    stored = _project_ids_in_storage()
    projects = []
    if SAMPLE_MONOLITHS_ROOT.exists():
        for path in sorted(SAMPLE_MONOLITHS_ROOT.iterdir()):
            if not path.is_dir() or not PROJECT_ID_PATTERN.fullmatch(path.name):
                continue
            summary = stored.get(path.name)
            projects.append(
                {
                    "project_id": path.name,
                    "analyzed": summary is not None,
                    "class_count": summary["class_count"] if summary else 0,
                    "service_count": summary["service_count"] if summary else 0,
                }
            )
    return {"projects": projects}


@app.delete("/projects/{project_id}")
def remove_project(
    project_id: str,
    _: Annotated[dict, Depends(require_roles(*ADMIN_ROLE))],
):
    delete_project(validate_project_id(project_id))
    return {"status": "deleted", "project_id": project_id}


@app.post("/analyze")
def analyze_monolith(
    req: AnalyzeRequest,
    _: Annotated[dict, Depends(require_roles(*ARCHITECT_ROLES))],
):
    """Parse a Java monolith inside sample-monoliths and atomically replace its graph."""
    target_path = resolve_project_path(req.project_id, req.project_path)
    try:
        result = analyze_java_project(str(target_path))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    save_project_graph(req.project_id, result["nodes"], result["edges"])
    return {
        "status": "analyzed_and_saved",
        "project_id": req.project_id,
        "summary": result["summary"],
    }


@app.get("/graph/{project_id}")
def get_project_graph(
    project_id: str,
    _: Annotated[dict, Depends(require_roles(*ALL_ROLES))],
):
    graph = load_project_graph(validate_project_id(project_id))
    if not graph["nodes"]:
        raise HTTPException(status_code=404, detail=f"No graph found for '{project_id}'")
    return graph


@app.post("/cluster")
def cluster_monolith(
    req: ClusterRequest,
    _: Annotated[dict, Depends(require_roles(*ARCHITECT_ROLES))],
):
    graph = load_project_graph(req.project_id)
    if not graph["nodes"]:
        raise HTTPException(
            status_code=404,
            detail=f"Project '{req.project_id}' not found. Run POST /analyze first.",
        )
    plan = discover_microservices(graph["nodes"], graph["edges"], resolution=req.resolution)
    save_cluster_assignments(req.project_id, plan["assignments"])
    plan.pop("assignments", None)
    return {"project_id": req.project_id, **plan}


@app.post("/recommend")
def recommend_migration_plan(
    req: ClusterRequest,
    _: Annotated[dict, Depends(require_roles(*ALL_ROLES))],
):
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
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/simulate")
def simulate_decomposition_edit(
    req: SimulateRequest,
    current_user: Annotated[dict, Depends(get_current_user)],
):
    if current_user["role"] not in ALL_ROLES:
        raise HTTPException(status_code=403, detail="Insufficient role")
    if req.apply_to_graph and current_user["role"] not in ARCHITECT_ROLES:
        raise HTTPException(status_code=403, detail="Insufficient role to apply simulation")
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
            merges=[merge.model_dump() for merge in req.merges],
            class_moves=req.class_moves,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if req.apply_to_graph:
        if req.decision_comment is not None:
            action = "MERGE_SERVICES" if req.merges else "MOVE_CLASS"
            save_assignments_and_decision(
                req.project_id,
                result["assignments"],
                {
                    "action": action,
                    "author": current_user["full_name"],
                    "author_role": current_user["role"],
                    "target": "; ".join(result["applied_changes"]),
                    "comment": req.decision_comment,
                    "impact_verdict": result["impact"]["verdict"],
                },
            )
        else:
            save_cluster_assignments(req.project_id, result["assignments"])
    result.pop("assignments", None)
    return {
        "project_id": req.project_id,
        "applied_to_graph": req.apply_to_graph,
        **result,
    }


@app.post("/decisions")
def create_decision(
    req: DecisionRequest,
    current_user: Annotated[dict, Depends(get_current_user)],
):
    if current_user["role"] not in ALL_ROLES:
        raise HTTPException(status_code=403, detail="Insufficient role")
    if req.action != "COMMENT" and current_user["role"] not in ARCHITECT_ROLES:
        raise HTTPException(status_code=403, detail="Insufficient role for formal decisions")
    decision = req.model_dump(exclude={"author"})
    decision["author"] = current_user["full_name"]
    decision["author_role"] = current_user["role"]
    return save_decision(req.project_id, decision)


@app.get("/decisions/{project_id}")
def get_decision_history(
    project_id: str,
    _: Annotated[dict, Depends(require_roles(*ALL_ROLES))],
):
    return {
        "project_id": validate_project_id(project_id),
        "decisions": list_decisions(project_id),
    }


@app.post("/chat")
def chat_with_monolith(
    req: ChatRequest,
    _: Annotated[dict, Depends(require_roles(*ALL_ROLES))],
):
    graph = load_project_graph(req.project_id)
    if not graph["nodes"]:
        raise HTTPException(
            status_code=404,
            detail=f"Project '{req.project_id}' not found. Run POST /analyze first.",
        )
    current_state = simulate_architecture_change(
        graph["nodes"], graph["edges"], baseline_resolution=1.0
    )
    decisions = list_decisions(req.project_id)
    try:
        return answer_architecture_question(
            project_id=req.project_id,
            question=req.question,
            active_plan=current_state["after_plan"],
            decisions=decisions,
            history=[message.model_dump() for message in req.history],
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/export/{project_id}")
def export_migration_blueprint(
    project_id: str,
    _: Annotated[dict, Depends(require_roles(*ALL_ROLES))],
):
    project_id = validate_project_id(project_id)
    graph = load_project_graph(project_id)
    if not graph["nodes"]:
        raise HTTPException(
            status_code=404,
            detail=f"Project '{project_id}' not found. Run POST /analyze first.",
        )
    current_state = simulate_architecture_change(
        graph["nodes"], graph["edges"], baseline_resolution=1.0
    )
    zip_bytes = build_blueprint_zip(
        project_id=project_id,
        active_plan=current_state["after_plan"],
        decisions=list_decisions(project_id),
    )
    return StreamingResponse(
        io.BytesIO(zip_bytes),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{project_id}-migration-blueprint.zip"'
        },
    )
