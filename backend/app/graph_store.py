from app.database import db


def save_project_graph(project_id: str, nodes: list[dict], edges: list[dict]) -> None:
    """
    Store a project's dependency graph in Neo4j.
    Deletes any previous version of the same project_id first to avoid duplicates.
    """
    # 1. Clear old graph for this project (safe re-runs)
    db.run_query(
        "MATCH (c:JavaClass {project_id: $project_id}) DETACH DELETE c",
        {"project_id": project_id},
    )

    # 2. Batch-create all JavaClass nodes
    db.run_query(
        """
        UNWIND $nodes AS n
        CREATE (:JavaClass {
            project_id: $project_id,
            name: n.name,
            package: n.package,
            full_name: n.full_name,
            file_path: n.file_path,
            kind: n.kind,
            layer: n.layer,
            annotations: n.annotations,
            methods: n.methods
        })
        """,
        {"project_id": project_id, "nodes": nodes},
    )

    # 3. Batch-create all weighted dependency relationships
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
               c.annotations AS annotations,
               c.methods AS methods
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