import networkx as nx


def _build_domain_graph(nodes: list[dict], edges: list[dict]) -> tuple[nx.Graph, list[dict], list[dict]]:
    """
    Separate classes into:
      1. Shared Kernel (SHARED_BASE @MappedSuperclass classes)
      2. Infrastructure / Isolated System classes (CONFIG or 0 domain edges)
      3. Domain Graph (weighted undirected NetworkX graph for Louvain clustering)
    """
    node_by_id = {n["full_name"]: n for n in nodes}

    shared_kernel = [n for n in nodes if n["layer"] == "SHARED_BASE"]
    shared_ids = {n["full_name"] for n in shared_kernel}

    config_nodes = [n for n in nodes if n["layer"] == "CONFIG"]
    config_ids = {n["full_name"] for n in config_nodes}

    excluded_ids = shared_ids | config_ids

    G = nx.Graph()
    for n in nodes:
        if n["full_name"] not in excluded_ids:
            G.add_node(n["full_name"], **n)

    for e in edges:
        src, dst = e["source"], e["target"]
        if src in excluded_ids or dst in excluded_ids or src == dst:
            continue
        w = e.get("weight", 1)
        if G.has_edge(src, dst):
            G[src][dst]["weight"] += w
        else:
            G.add_edge(src, dst, weight=w)

    isolated_ids = [nid for nid in list(G.nodes()) if G.degree(nid) == 0]
    G.remove_nodes_from(isolated_ids)

    infrastructure = config_nodes + [node_by_id[nid] for nid in isolated_ids]

    return G, shared_kernel, infrastructure


def _guess_default_name(cluster_nodes: list[dict], service_id: str) -> str:
    entities = [n["name"] for n in cluster_nodes if n["layer"] == "ENTITY"]
    if entities:
        label = "-".join(sorted(entities)[:2]).lower()
        return f"{label}-service"

    pkg_counts: dict[str, int] = {}
    for n in cluster_nodes:
        seg = n["package"].split(".")[-1] if n["package"] else "core"
        pkg_counts[seg] = pkg_counts.get(seg, 0) + 1
    top_pkg = max(pkg_counts, key=pkg_counts.get)
    return f"{top_pkg}-{service_id}"


def _detect_risks(
    cross_service_deps: list[dict],
    node_by_id: dict[str, dict],
) -> tuple[list[list[str]], list[dict]]:
    """Detect circular service dependencies, JPA relation splits, and distributed transaction risks."""
    service_digraph = nx.DiGraph()
    for dep in cross_service_deps:
        service_digraph.add_edge(dep["from_service"], dep["to_service"])

    circular_deps = [cycle for cycle in nx.simple_cycles(service_digraph)]
    risks: list[dict] = []

    for cycle in circular_deps:
        chain = " -> ".join(cycle + [cycle[0]])
        risks.append({
            "type": "CIRCULAR_DEPENDENCY",
            "severity": "HIGH",
            "services": cycle,
            "description": f"Circular dependency detected across services: {chain}. Risks creating a distributed monolith.",
            "recommended_pattern": "Event-Driven Decoupling or Merge Candidate Services",
        })

    for dep in cross_service_deps:
        src_node = node_by_id[dep["source_full_name"]]
        dst_node = node_by_id[dep["target_full_name"]]

        if dep["relation_type"] == "JPA_RELATION":
            risks.append({
                "type": "JPA_RELATION_SPLIT",
                "severity": "HIGH",
                "services": [dep["from_service"], dep["to_service"]],
                "description": (
                    f"JPA foreign-key relationship from {src_node['name']} to {dst_node['name']} "
                    f"crosses boundary ({dep['from_service']} -> {dep['to_service']})."
                ),
                "recommended_pattern": "Replace JPA Join with ID Reference + API Composition",
            })

        elif dep["relation_type"] == "USES_DATA":
            if src_node.get("is_transactional") or dst_node.get("is_transactional"):
                risks.append({
                    "type": "DISTRIBUTED_TRANSACTION",
                    "severity": "HIGH",
                    "services": [dep["from_service"], dep["to_service"]],
                    "description": (
                        f"Transactional boundary crossed: {src_node['name']} accesses {dst_node['name']} "
                        f"across {dep['from_service']} -> {dep['to_service']}."
                    ),
                    "recommended_pattern": "Saga Pattern or Transactional Outbox",
                })
            else:
                risks.append({
                    "type": "CROSS_SERVICE_DATA_ACCESS",
                    "severity": "MEDIUM",
                    "services": [dep["from_service"], dep["to_service"]],
                    "description": (
                        f"{src_node['name']} directly references data class {dst_node['name']} "
                        f"in {dep['to_service']}."
                    ),
                    "recommended_pattern": "Expose Read/Write REST API or Async Domain Event",
                })

    return circular_deps, risks


def _evaluate_partition(
    nodes: list[dict],
    edges: list[dict],
    assignments: dict[str, str],
    resolution: float = 1.0,
) -> dict:
    """Compute Modularity, Cohesion, Coupling, Cycles, and Risks for ANY class-to-service assignment."""
    node_by_id = {n["full_name"]: n for n in nodes}

    shared_kernel: list[dict] = []
    infrastructure: list[dict] = []
    service_groups: dict[str, list[dict]] = {}

    for n in nodes:
        cid = assignments.get(n["full_name"], "infrastructure")
        if cid == "shared-kernel":
            shared_kernel.append(n)
        elif cid == "infrastructure":
            infrastructure.append(n)
        else:
            service_groups.setdefault(cid, []).append(n)

    service_node_ids = {
        n["full_name"] for grp in service_groups.values() for n in grp
    }

    G = nx.Graph()
    for nid in service_node_ids:
        G.add_node(nid)

    for e in edges:
        src, dst = e["source"], e["target"]
        if src in service_node_ids and dst in service_node_ids and src != dst:
            w = e.get("weight", 1)
            if G.has_edge(src, dst):
                G[src][dst]["weight"] += w
            else:
                G.add_edge(src, dst, weight=w)

    ordered_groups = sorted(
        service_groups.items(),
        key=lambda item: (-len(item[1]), item[0]),
    )
    communities = [{n["full_name"] for n in grp} for _, grp in ordered_groups]

    modularity = (
        round(nx.community.modularity(G, communities, weight="weight"), 4)
        if G.number_of_edges() > 0 and communities
        else 0.0
    )

    class_to_service: dict[str, str] = {}
    microservices: list[dict] = []

    for service_id, grp in ordered_groups:
        cluster_nodes = sorted(grp, key=lambda x: x["full_name"])
        comm = {n["full_name"] for n in cluster_nodes}
        service_name = _guess_default_name(cluster_nodes, service_id)

        for n in cluster_nodes:
            class_to_service[n["full_name"]] = service_id

        internal_weight = 0
        external_weight = 0
        for u in comm:
            for v, data in G[u].items():
                if v in comm:
                    internal_weight += data["weight"]
                else:
                    external_weight += data["weight"]
        internal_weight //= 2
        total_weight = internal_weight + external_weight
        cohesion = round(internal_weight / total_weight, 3) if total_weight > 0 else 1.0

        routes = []
        for n in cluster_nodes:
            routes.extend(n.get("http_routes", []))

        tables = sorted({n["table_name"] for n in cluster_nodes if n.get("table_name")})

        microservices.append({
            "service_id": service_id,
            "suggested_name": service_name,
            "class_count": len(cluster_nodes),
            "entities": [n["name"] for n in cluster_nodes if n["layer"] == "ENTITY"],
            "tables_owned": tables,
            "controllers": [n["name"] for n in cluster_nodes if n["layer"] == "CONTROLLER"],
            "repositories": [n["name"] for n in cluster_nodes if n["layer"] == "REPOSITORY"],
            "http_routes": routes,
            "transactional_classes": [n["name"] for n in cluster_nodes if n.get("is_transactional")],
            "classes": [
                {
                    "name": n["name"],
                    "full_name": n["full_name"],
                    "layer": n["layer"],
                    "is_transactional": n.get("is_transactional", False),
                }
                for n in cluster_nodes
            ],
            "metrics": {
                "cohesion": cohesion,
                "internal_weight": internal_weight,
                "external_coupling_weight": external_weight,
            },
        })

    cross_service_deps = []
    for e in edges:
        src_svc = class_to_service.get(e["source"])
        dst_svc = class_to_service.get(e["target"])
        if src_svc and dst_svc and src_svc != dst_svc:
            cross_service_deps.append({
                "from_service": src_svc,
                "to_service": dst_svc,
                "source_class": node_by_id[e["source"]]["name"],
                "target_class": node_by_id[e["target"]]["name"],
                "source_full_name": e["source"],
                "target_full_name": e["target"],
                "relation_type": e["relation_type"],
                "weight": e["weight"],
            })

    circular_deps, risks = _detect_risks(cross_service_deps, node_by_id)
    high_risk_count = sum(1 for r in risks if r["severity"] == "HIGH")
    avg_cohesion = (
        round(sum(s["metrics"]["cohesion"] for s in microservices) / len(microservices), 3)
        if microservices
        else 0.0
    )

    public_cross_deps = [
        {k: v for k, v in d.items() if k not in ("source_full_name", "target_full_name")}
        for d in cross_service_deps
    ]

    all_assignments = dict(class_to_service)
    for n in shared_kernel:
        all_assignments[n["full_name"]] = "shared-kernel"
    for n in infrastructure:
        all_assignments[n["full_name"]] = "infrastructure"

    return {
        "advisory_note": "Candidate microservice decomposition generated from static AST & JPA analysis. Review detected risks before refactoring.",
        "resolution": resolution,
        "metrics": {
            "modularity": modularity,
            "avg_cohesion": avg_cohesion,
            "service_count": len(microservices),
            "cross_service_edges": len(public_cross_deps),
            "circular_dependency_count": len(circular_deps),
            "high_risk_count": high_risk_count,
            "risk_count": len(risks),
        },
        "microservices": microservices,
        "cross_service_dependencies": public_cross_deps,
        "circular_dependencies": circular_deps,
        "risks": risks,
        "shared_kernel": [n["name"] for n in shared_kernel],
        "infrastructure": [n["name"] for n in infrastructure],
        "assignments": all_assignments,
    }


def discover_microservices(nodes: list[dict], edges: list[dict], resolution: float = 1.0) -> dict:
    """
    Run weighted Louvain community detection and compute Coupling, Cohesion,
    Modularity, Cross-Service API boundaries, Circular Dependencies, and Migration Risks.
    """
    G, shared_kernel, infrastructure = _build_domain_graph(nodes, edges)

    assignments: dict[str, str] = {}
    for n in shared_kernel:
        assignments[n["full_name"]] = "shared-kernel"
    for n in infrastructure:
        assignments[n["full_name"]] = "infrastructure"

    if G.number_of_nodes() > 0:
        communities = nx.community.louvain_communities(
            G, weight="weight", resolution=resolution, seed=42
        )
        communities = sorted(communities, key=len, reverse=True)
        for idx, comm in enumerate(communities, start=1):
            service_id = f"ms-{idx}"
            for nid in comm:
                assignments[nid] = service_id

    return _evaluate_partition(nodes, edges, assignments, resolution=resolution)


def _compute_impact_verdict(before: dict, after: dict) -> dict:
    """Compare Before vs. After metrics and produce an explainable architectural impact verdict."""
    bm = before["metrics"]
    am = after["metrics"]

    delta_cycles = am["circular_dependency_count"] - bm["circular_dependency_count"]
    delta_high_risks = am["high_risk_count"] - bm["high_risk_count"]
    delta_risks = am["risk_count"] - bm["risk_count"]
    delta_edges = am["cross_service_edges"] - bm["cross_service_edges"]
    delta_cohesion = round(am["avg_cohesion"] - bm["avg_cohesion"], 3)
    delta_modularity = round(am["modularity"] - bm["modularity"], 4)

    nano_services = [
        s["service_id"]
        for s in after["microservices"]
        if s["class_count"] == 1 and s["metrics"]["external_coupling_weight"] > 0
    ]

    reasons: list[str] = []
    if delta_cycles < 0:
        reasons.append(f"Eliminated {abs(delta_cycles)} circular dependency cycle(s).")
    elif delta_cycles > 0:
        reasons.append(f"Introduced {delta_cycles} new circular dependency cycle(s).")

    if delta_high_risks < 0:
        reasons.append(f"Resolved {abs(delta_high_risks)} HIGH-severity risk(s) (cycles/JPA splits/transactions).")
    elif delta_high_risks > 0:
        reasons.append(f"Introduced {delta_high_risks} new HIGH-severity migration risk(s).")

    if delta_edges < 0:
        reasons.append(f"Reduced cross-service edges by {abs(delta_edges)} ({bm['cross_service_edges']} -> {am['cross_service_edges']}).")
    elif delta_edges > 0:
        reasons.append(f"Added {delta_edges} cross-service edge(s) ({bm['cross_service_edges']} -> {am['cross_service_edges']}).")

    if delta_cohesion > 0:
        reasons.append(f"Average service cohesion improved ({bm['avg_cohesion']} -> {am['avg_cohesion']}).")
    elif delta_cohesion < 0:
        reasons.append(f"Average service cohesion decreased ({bm['avg_cohesion']} -> {am['avg_cohesion']}).")

    if nano_services:
        reasons.append(f"Created coupled single-class nano-service(s): {', '.join(nano_services)}.")

    # Deterministic verdict hierarchy
    if delta_cycles > 0 or delta_high_risks > 0:
        verdict = "RISKY"
    elif (delta_edges > 0 and delta_cohesion < 0) or (nano_services and delta_risks >= 0):
        verdict = "NOT_RECOMMENDED"
    elif (
        delta_cycles < 0
        or delta_high_risks < 0
        or (delta_risks < 0 and delta_edges <= 0)
        or (delta_edges < 0 and delta_cohesion >= 0)
        or (delta_cohesion > 0.01 and delta_edges <= 0)
    ):
        verdict = "ACCEPTABLE"
    else:
        verdict = "NEEDS_REVIEW"
        if not reasons:
            reasons.append("No measurable structural change in coupling, cohesion, or detected risks.")

    return {
        "verdict": verdict,
        "reasons": reasons,
        "delta": {
            "modularity": delta_modularity,
            "avg_cohesion": delta_cohesion,
            "service_count": am["service_count"] - bm["service_count"],
            "cross_service_edges": delta_edges,
            "circular_dependency_count": delta_cycles,
            "high_risk_count": delta_high_risks,
            "risk_count": delta_risks,
        },
    }


def simulate_architecture_change(
    nodes: list[dict],
    edges: list[dict],
    baseline_resolution: float = 1.0,
    merges: list[dict] | None = None,
    class_moves: dict[str, str] | None = None,
) -> dict:
    """
    Simulate architect edits (service merges and/or class moves) on top of either
    saved cluster_ids or the Louvain baseline, returning a Before vs. After impact report.
    """
    # Use current saved cluster_ids if all nodes are already assigned; otherwise compute Louvain baseline
    has_saved = all(n.get("cluster_id") for n in nodes)
    if has_saved:
        baseline_assignments = {n["full_name"]: n["cluster_id"] for n in nodes}
        before = _evaluate_partition(nodes, edges, baseline_assignments, resolution=baseline_resolution)
    else:
        before = discover_microservices(nodes, edges, resolution=baseline_resolution)

    new_assignments = dict(before["assignments"])
    applied_changes: list[str] = []

    # 1. Apply service merges (e.g., merge ms-3 into ms-1)
    for m in merges or []:
        src_svc = m["source_service"]
        dst_svc = m["target_service"]
        moved_count = 0
        for full_name, cid in list(new_assignments.items()):
            if cid == src_svc:
                new_assignments[full_name] = dst_svc
                moved_count += 1
        if moved_count == 0:
            raise ValueError(f"Service '{src_svc}' has no classes to merge.")
        applied_changes.append(f"Merged service '{src_svc}' ({moved_count} classes) into '{dst_svc}'.")

    # 2. Apply individual class moves (accepts simple name like 'PetController' or full_name)
    by_full = {n["full_name"]: n for n in nodes}
    by_simple: dict[str, list[dict]] = {}
    for n in nodes:
        by_simple.setdefault(n["name"], []).append(n)

    for class_key, target_svc in (class_moves or {}).items():
        if class_key in by_full:
            full_name = class_key
        else:
            matches = by_simple.get(class_key, [])
            if len(matches) == 1:
                full_name = matches[0]["full_name"]
            elif len(matches) > 1:
                raise ValueError(f"Ambiguous class name '{class_key}'. Please use its full_name.")
            else:
                raise ValueError(f"Class '{class_key}' not found in project.")

        old_svc = new_assignments.get(full_name, "unassigned")
        new_assignments[full_name] = target_svc
        applied_changes.append(f"Moved '{by_full[full_name]['name']}' from '{old_svc}' to '{target_svc}'.")

    after = _evaluate_partition(nodes, edges, new_assignments, resolution=baseline_resolution)
    impact = _compute_impact_verdict(before, after)

    return {
        "applied_changes": applied_changes,
        "impact": impact,
        "before_metrics": before["metrics"],
        "after_metrics": after["metrics"],
        "after_plan": {k: v for k, v in after.items() if k != "assignments"},
        "assignments": after["assignments"],
    }