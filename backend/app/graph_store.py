from app.database import db
from datetime import datetime, timezone
import uuid


def ensure_constraints() -> None:
    """Ensure a composite uniqueness constraint & automatic index exists in Neo4j 5."""
    db.run_query(
        """
        CREATE CONSTRAINT java_class_unique IF NOT EXISTS
        FOR (c:JavaClass)
        REQUIRE (c.project_id, c.full_name) IS UNIQUE
        """
    )


def save_project_graph(project_id: str, nodes: list[dict], edges: list[dict]) -> None:
    """Replace any existing graph for this project_id with the newly parsed AST graph."""
    ensure_constraints()

    # 1. Clear previous analysis for this project
    db.run_query(
        "MATCH (c:JavaClass {project_id: $project_id}) DETACH DELETE c",
        {"project_id": project_id},
    )

    # 2. Batch-insert all class nodes
    db.run_query(
        """
        UNWIND $nodes AS n
        CREATE (c:JavaClass {
            project_id: $project_id,
            name: n.name,
            package: n.package,
            full_name: n.full_name,
            file_path: n.file_path,
            kind: n.kind,
            layer: n.layer,
            annotations: n.annotations,
            methods: n.methods,
            table_name: n.table_name,
            is_transactional: n.is_transactional,
            http_routes: n.http_routes,
            jpa_relations: n.jpa_relations
        })
        """,
        {"project_id": project_id, "nodes": nodes},
    )

    # 3. Batch-insert all weighted dependency edges
    db.run_query(
        """
        UNWIND $edges AS e
        MATCH (src:JavaClass {project_id: $project_id, full_name: e.source})
        MATCH (dst:JavaClass {project_id: $project_id, full_name: e.target})
        CREATE (src)-[:DEPENDS_ON {
            relation_type: e.relation_type,
            weight: e.weight
        }]->(dst)
        """,
        {"project_id": project_id, "edges": edges},
    )


def load_project_graph(project_id: str) -> dict:
    """Read a project's nodes and edges back out of Neo4j as clean JSON."""
    node_rows = db.run_query(
        """
        MATCH (c:JavaClass {project_id: $project_id})
        RETURN c.name AS name,
               c.package AS package,
               c.full_name AS full_name,
               c.file_path AS file_path,
               c.kind AS kind,
               c.layer AS layer,
               coalesce(c.annotations, []) AS annotations,
               coalesce(c.methods, []) AS methods,
               coalesce(c.table_name, '') AS table_name,
               coalesce(c.is_transactional, false) AS is_transactional,
               coalesce(c.http_routes, []) AS http_routes,
               coalesce(c.jpa_relations, []) AS jpa_relations,
               c.cluster_id AS cluster_id
        ORDER BY c.package, c.name
        """,
        {"project_id": project_id},
    )

    edge_rows = db.run_query(
        """
        MATCH (src:JavaClass {project_id: $project_id})-[r:DEPENDS_ON]->(dst:JavaClass {project_id: $project_id})
        RETURN src.full_name AS source,
               dst.full_name AS target,
               r.relation_type AS relation_type,
               r.weight AS weight
        """,
        {"project_id": project_id},
    )

    return {
        "project_id": project_id,
        "nodes": node_rows,
        "edges": edge_rows,
    }


def save_cluster_assignments(project_id: str, assignments: dict[str, str]) -> None:
    """Tag each JavaClass node in Neo4j with its discovered microservice cluster_id."""
    rows = [{"full_name": full_name, "cluster_id": cid} for full_name, cid in assignments.items()]
    db.run_query(
        """
        UNWIND $rows AS row
        MATCH (c:JavaClass {project_id: $project_id, full_name: row.full_name})
        SET c.cluster_id = row.cluster_id
        """,
        {"project_id": project_id, "rows": rows},
    )

def save_decision(project_id: str, decision: dict) -> dict:
    """Persist an architect decision (confirm, reject, merge, move, approve) in Neo4j."""
    record = {
        "decision_id": str(uuid.uuid4())[:8],
        "project_id": project_id,
        "action": decision["action"],
        "author": decision.get("author", "architect"),
        "target": decision.get("target", ""),
        "comment": decision.get("comment", ""),
        "impact_verdict": decision.get("impact_verdict", "N/A"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    db.run_query(
        """
        CREATE (d:ArchitectureDecision {
            decision_id: $decision_id,
            project_id: $project_id,
            action: $action,
            author: $author,
            target: $target,
            comment: $comment,
            impact_verdict: $impact_verdict,
            created_at: $created_at
        })
        """,
        record,
    )
    return record


def list_decisions(project_id: str) -> list[dict]:
    """Retrieve the chronological decision history for a project."""
    return db.run_query(
        """
        MATCH (d:ArchitectureDecision {project_id: $project_id})
        RETURN d.decision_id AS decision_id,
               d.project_id AS project_id,
               d.action AS action,
               d.author AS author,
               d.target AS target,
               d.comment AS comment,
               d.impact_verdict AS impact_verdict,
               d.created_at AS created_at
        ORDER BY d.created_at DESC
        """,
        {"project_id": project_id},
    )