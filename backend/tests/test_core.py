from pathlib import Path

import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.analyzer import analyze_java_project
from app.auth import (
    JWT_ALGORITHM,
    JWT_SECRET_KEY,
    create_access_token,
    decode_access_token,
    hash_password,
    require_roles,
    verify_password,
)
from app.clustering import discover_microservices, simulate_architecture_change
from app.main import app, resolve_project_path, validate_project_id

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
PETCLINIC_PATH = REPOSITORY_ROOT / "sample-monoliths" / "spring-petclinic"


@pytest.fixture(scope="module")
def petclinic_analysis():
    return analyze_java_project(str(PETCLINIC_PATH))


def test_ast_parser_extracts_petclinic_contracts(petclinic_analysis):
    nodes = petclinic_analysis["nodes"]
    by_name = {node["name"]: node for node in nodes}

    assert by_name["Owner"]["table_name"] == "owners"
    assert by_name["Pet"]["table_name"] == "pets"
    assert by_name["PetType"]["table_name"] == "types"
    assert by_name["Visit"]["table_name"] == "visits"
    assert any("GET /owners" in route for route in by_name["OwnerController"]["http_routes"])
    assert "ManyToOne:PetType" in by_name["Pet"]["jpa_relations"]
    assert "OneToMany:Visit" in by_name["Pet"]["jpa_relations"]
    assert by_name["PetClinicRuntimeHints"]["layer"] == "CONFIG"


def test_louvain_excludes_shared_and_infrastructure_nodes():
    nodes = [
        {"name": "BaseEntity", "full_name": "sample.BaseEntity", "package": "sample",
         "layer": "SHARED_BASE", "table_name": "", "http_routes": [], "is_transactional": False},
        {"name": "AppConfig", "full_name": "sample.AppConfig", "package": "sample",
         "layer": "CONFIG", "table_name": "", "http_routes": [], "is_transactional": False},
        {"name": "Owner", "full_name": "sample.Owner", "package": "sample",
         "layer": "ENTITY", "table_name": "owners", "http_routes": [], "is_transactional": False},
        {"name": "OwnerService", "full_name": "sample.OwnerService", "package": "sample",
         "layer": "SERVICE", "table_name": "", "http_routes": [], "is_transactional": False},
    ]
    edges = [
        {"source": "sample.Owner", "target": "sample.OwnerService",
         "relation_type": "DEPENDS_ON", "weight": 1},
        {"source": "sample.Owner", "target": "sample.BaseEntity",
         "relation_type": "EXTENDS_OR_IMPLEMENTS", "weight": 3},
    ]

    plan = discover_microservices(nodes, edges)

    assert plan["shared_kernel"] == ["BaseEntity"]
    assert plan["infrastructure"] == ["AppConfig"]
    clustered_names = {
        cls["name"]
        for service in plan["microservices"]
        for cls in service["classes"]
    }
    assert clustered_names == {"Owner", "OwnerService"}


def test_simulation_merge_removes_cycles_and_risks(petclinic_analysis):
    result = simulate_architecture_change(
        petclinic_analysis["nodes"],
        petclinic_analysis["edges"],
        baseline_resolution=1.0,
        merges=[{"source_service": "ms-3", "target_service": "ms-1"}],
    )

    assert result["impact"]["verdict"] == "ACCEPTABLE"
    assert result["after_metrics"]["circular_dependency_count"] == 0
    assert result["after_metrics"]["risk_count"] == 0


def test_simulation_isolating_visit_controller_is_not_recommended(petclinic_analysis):
    result = simulate_architecture_change(
        petclinic_analysis["nodes"],
        petclinic_analysis["edges"],
        baseline_resolution=1.0,
        class_moves={"VisitController": "ms-4"},
    )

    assert result["impact"]["verdict"] == "NOT_RECOMMENDED"


def test_password_hash_and_jwt_round_trip():
    encoded = hash_password("architect123")
    assert encoded.startswith("pbkdf2_sha256$")
    assert encoded != "architect123"
    assert verify_password("architect123", encoded)
    assert not verify_password("wrong-password", encoded)
    assert not verify_password("architect123", "invalid-format")

    user = {
        "username": "architect",
        "full_name": "Lead Architect",
        "role": "ARCHITECT",
    }
    token = create_access_token(user)
    payload = decode_access_token(token)

    assert payload["sub"] == "architect"
    assert payload["full_name"] == "Lead Architect"
    assert payload["role"] == "ARCHITECT"
    assert jwt.get_unverified_header(token)["alg"] == JWT_ALGORITHM
    with pytest.raises(jwt.InvalidTokenError):
        jwt.decode(token, f"{JWT_SECRET_KEY}-wrong", algorithms=[JWT_ALGORITHM])


def test_project_graph_replacement_uses_one_write_transaction(monkeypatch):
    import app.graph_store as graph_store

    class FakeResult:
        def consume(self):
            return None

    class FakeTransaction:
        def __init__(self):
            self.queries = []

        def run(self, query, **params):
            self.queries.append((query, params))
            return FakeResult()

    class FakeDatabase:
        def __init__(self):
            self.transaction_count = 0
            self.transaction = FakeTransaction()

        def run_query(self, query, params=None):
            return []

        def execute_write(self, callback):
            self.transaction_count += 1
            return callback(self.transaction)

    fake_db = FakeDatabase()
    monkeypatch.setattr(graph_store, "db", fake_db)
    graph_store.save_project_graph("demo", [{"full_name": "demo.Node"}], [])

    assert fake_db.transaction_count == 1
    assert len(fake_db.transaction.queries) == 3
    assert "DETACH DELETE" in fake_db.transaction.queries[0][0]
    assert "CREATE (c:JavaClass" in fake_db.transaction.queries[1][0]
    assert "DEPENDS_ON" in fake_db.transaction.queries[2][0]


def test_rbac_dependency_checks_roles():
    architect = {"username": "architect", "role": "ARCHITECT"}
    assert require_roles("ARCHITECT", "ADMIN")(architect) is architect
    with pytest.raises(HTTPException) as error:
        require_roles("ADMIN")({"username": "developer", "role": "DEVELOPER"})
    assert error.value.status_code == 403


def test_rbac_routes_and_decision_author_stamping(monkeypatch):
    from app.auth import get_current_user
    import app.main as main_module

    developer = {
        "username": "developer",
        "full_name": "Backend Developer",
        "role": "DEVELOPER",
    }
    saved_decisions = []
    app.dependency_overrides[get_current_user] = lambda: developer
    monkeypatch.setattr(
        main_module,
        "save_decision",
        lambda project_id, decision: saved_decisions.append((project_id, decision)) or decision,
    )
    try:
        client = TestClient(app)
        assert client.get("/auth/me").json() == developer
        assert client.post(
            "/simulate", json={"project_id": "spring-petclinic", "apply_to_graph": True}
        ).status_code == 403
        assert client.post(
            "/decisions",
            json={
                "project_id": "spring-petclinic",
                "action": "APPROVE_TARGET",
                "author": "forged",
                "target": "target",
            },
        ).status_code == 403

        response = client.post(
            "/decisions",
            json={
                "project_id": "spring-petclinic",
                "action": "COMMENT",
                "author": "forged",
                "target": "target",
                "comment": "Review note",
            },
        )
        assert response.status_code == 200
        _, decision = saved_decisions[0]
        assert decision["author"] == "Backend Developer"
        assert decision["author_role"] == "DEVELOPER"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("project_id", ["../secrets", "folder/name", "bad project", ""])
def test_invalid_project_ids_are_rejected(project_id):
    with pytest.raises(HTTPException) as error:
        validate_project_id(project_id)
    assert error.value.status_code == 400


def test_project_path_must_stay_inside_sample_monoliths():
    with pytest.raises(HTTPException) as error:
        resolve_project_path("spring-petclinic", str(REPOSITORY_ROOT / "README.md"))
    assert error.value.status_code == 400

    resolved = resolve_project_path("spring-petclinic")
    assert resolved == PETCLINIC_PATH.resolve()
