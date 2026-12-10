from app.database import db
from datetime import datetime, timezone
import uuid


def ensure_constraints() -> None:
    """Ensure graph and user uniqueness constraints exist in Neo4j 5."""
    db.run_query(
        """
        CREATE CONSTRAINT java_class_unique IF NOT EXISTS
        FOR (c:JavaClass)
        REQUIRE (c.project_id, c.full_name) IS UNIQUE
        """
    )
    db.run_query(
        """
        CREATE CONSTRAINT user_username_unique IF NOT EXISTS
        FOR (u:User)
        REQUIRE u.username IS UNIQUE
        """
    )


def save_project_graph(project_id: str, nodes: list[dict], edges: list[dict]) -> None:
    """Replace any existing graph for this project_id with the newly parsed AST graph."""
    ensure_constraints()

    def replace_graph(tx):
        tx.run(
            "MATCH (c:JavaClass {project_id: $project_id}) DETACH DELETE c",
            project_id=project_id,
        ).consume()
        tx.run(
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
            project_id=project_id,
            nodes=nodes,
        ).consume()
        tx.run(
            """
            UNWIND $edges AS e
            MATCH (src:JavaClass {project_id: $project_id, full_name: e.source})
            MATCH (dst:JavaClass {project_id: $project_id, full_name: e.target})
            CREATE (src)-[:DEPENDS_ON {
                relation_type: e.relation_type,
                weight: e.weight
            }]->(dst)
            """,
            project_id=project_id,
            edges=edges,
        ).consume()

    db.execute_write(replace_graph)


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


def _write_cluster_assignments(tx, project_id: str, assignments: dict[str, str]) -> None:
    rows = [{"full_name": full_name, "cluster_id": cid} for full_name, cid in assignments.items()]
    tx.run(
        """
        UNWIND $rows AS row
        MATCH (c:JavaClass {project_id: $project_id, full_name: row.full_name})
        SET c.cluster_id = row.cluster_id
        """,
        project_id=project_id,
        rows=rows,
    ).consume()


def save_cluster_assignments(project_id: str, assignments: dict[str, str]) -> None:
    """Tag each JavaClass node in Neo4j with its discovered microservice cluster_id."""
    db.execute_write(
        lambda tx: _write_cluster_assignments(tx, project_id, assignments)
    )


def _write_decision(tx, project_id: str, decision: dict) -> dict:
    record = {
        "decision_id": str(uuid.uuid4())[:8],
        "project_id": project_id,
        "action": decision["action"],
        "author": decision.get("author", "architect"),
        "author_role": decision.get("author_role", "ARCHITECT"),
        "target": decision.get("target", ""),
        "comment": decision.get("comment", ""),
        "impact_verdict": decision.get("impact_verdict", "N/A"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    tx.run(
        """
        CREATE (d:ArchitectureDecision {
            decision_id: $decision_id,
            project_id: $project_id,
            action: $action,
            author: $author,
            author_role: $author_role,
            target: $target,
            comment: $comment,
            impact_verdict: $impact_verdict,
            created_at: $created_at
        })
        """,
        **record,
    ).consume()
    return record


def save_decision(project_id: str, decision: dict) -> dict:
    """Persist an architect decision (confirm, reject, merge, move, approve) in Neo4j."""
    return db.execute_write(lambda tx: _write_decision(tx, project_id, decision))


def save_assignments_and_decision(
    project_id: str, assignments: dict[str, str], decision: dict
) -> dict:
    """Atomically persist a simulation's assignments and its optional decision."""
    def write_both(tx):
        _write_cluster_assignments(tx, project_id, assignments)
        return _write_decision(tx, project_id, decision)

    return db.execute_write(write_both)


def list_decisions(project_id: str) -> list[dict]:
    """Retrieve the chronological decision history for a project."""
    return db.run_query(
        """
        MATCH (d:ArchitectureDecision {project_id: $project_id})
        RETURN d.decision_id AS decision_id,
               d.project_id AS project_id,
               d.action AS action,
               d.author AS author,
               d.author_role AS author_role,
               d.target AS target,
               d.comment AS comment,
               d.impact_verdict AS impact_verdict,
               d.created_at AS created_at
        ORDER BY d.created_at DESC
        """,
        {"project_id": project_id},
    )


def create_user(user: dict) -> dict:
    record = dict(user)
    record.setdefault("created_at", datetime.now(timezone.utc).isoformat())
    db.run_query(
        """
        CREATE (u:User {
            username: $username,
            full_name: $full_name,
            role: $role,
            password_hash: $password_hash,
            created_at: $created_at
        })
        """,
        record,
    )
    return {
        key: record[key]
        for key in ("username", "full_name", "role", "created_at")
    }


def get_user(username: str) -> dict | None:
    rows = db.run_query(
        """
        MATCH (u:User {username: $username})
        RETURN u.username AS username,
               u.full_name AS full_name,
               u.role AS role,
               u.password_hash AS password_hash,
               u.created_at AS created_at
        """,
        {"username": username},
    )
    return rows[0] if rows else None


def list_users() -> list[dict]:
    return db.run_query(
        """
        MATCH (u:User)
        RETURN u.username AS username,
               u.full_name AS full_name,
               u.role AS role,
               u.created_at AS created_at
        ORDER BY u.username
        """
    )


def update_user_role(username: str, role: str) -> dict | None:
    rows = db.run_query(
        """
        MATCH (u:User {username: $username})
        SET u.role = $role
        RETURN u.username AS username, u.full_name AS full_name, u.role AS role
        """,
        {"username": username, "role": role},
    )
    return rows[0] if rows else None


def delete_user(username: str) -> bool:
    rows = db.run_query(
        """
        MATCH (u:User {username: $username})
        WITH u, count(u) AS found
        DETACH DELETE u
        RETURN found
        """,
        {"username": username},
    )
    return bool(rows)


def seed_demo_users(users: list[dict]) -> None:
    ensure_constraints()
    for user in users:
        record = dict(user)
        record.setdefault("created_at", datetime.now(timezone.utc).isoformat())
        db.run_query(
            """
            MERGE (u:User {username: $username})
            ON CREATE SET u.full_name = $full_name,
                          u.role = $role,
                          u.password_hash = $password_hash,
                          u.created_at = $created_at
            """,
            record,
        )


def list_project_summaries() -> list[dict]:
    return db.run_query(
        """
        MATCH (c:JavaClass)
        WITH c.project_id AS project_id,
             count(c) AS class_count,
             count(DISTINCT CASE
                 WHEN c.cluster_id IS NOT NULL
                   AND NOT c.cluster_id IN ['infrastructure', 'shared-kernel']
                 THEN c.cluster_id
                 ELSE null
             END) AS service_count
        RETURN project_id, class_count, service_count
        ORDER BY project_id
        """
    )


def delete_project(project_id: str) -> None:
    def delete_nodes(tx):
        tx.run(
            "MATCH (n) WHERE n.project_id = $project_id DETACH DELETE n",
            project_id=project_id,
        ).consume()

    db.execute_write(delete_nodes)