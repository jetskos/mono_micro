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

    # Build weighted undirected graph of business/domain classes only
    G = nx.Graph()
    for n in nodes:
        if n["full_name"] not in excluded_ids:
            G.add_node(n["full_name"], **n)

    for e in edges:
        src, dst = e["source"], e["target"]
        if src in excluded_ids or dst in excluded_ids or src == dst:
            continue
        w = e.get("weight", 1)
        # If bidirectional edges exist (A->B and B->A), sum their weights
        if G.has_edge(src, dst):
            G[src][dst]["weight"] += w
        else:
            G.add_edge(src, dst, weight=w)

    # Pull out isolated classes (no domain edges) into infrastructure/system bucket
    isolated_ids = [nid for nid in list(G.nodes()) if G.degree(nid) == 0]
    G.remove_nodes_from(isolated_ids)

    infrastructure = config_nodes + [node_by_id[nid] for nid in isolated_ids]

    return G, shared_kernel, infrastructure


def _guess_default_name(cluster_nodes: list[dict], index: int) -> str:
    """
    Deterministic fallback name based on primary @Entity or package name
    (will be enriched by our LLM semantic namer in Milestone 3B).
    """
    entities = [n["name"] for n in cluster_nodes if n["layer"] == "ENTITY"]
    if entities:
        # Sort for stable naming, pick up to 2 core entity names
        label = "-".join(sorted(entities)[:2]).lower()
        return f"{label}-service"

    # Fallback to most common last package segment
    pkg_counts: dict[str, int] = {}
    for n in cluster_nodes:
        seg = n["package"].split(".")[-1] if n["package"] else "core"
        pkg_counts[seg] = pkg_counts.get(seg, 0) + 1
    top_pkg = max(pkg_counts, key=pkg_counts.get)
    return f"{top_pkg}-service-{index}"


def discover_microservices(nodes: list[dict], edges: list[dict], resolution: float = 1.0) -> dict:
    """
    Run weighted Louvain community detection and compute Coupling, Cohesion,
    Modularity, and exact Cross-Service API boundaries.
    """
    node_by_id = {n["full_name"]: n for n in nodes}
    G, shared_kernel, infrastructure = _build_domain_graph(nodes, edges)

    if G.number_of_nodes() == 0:
        return {
            "resolution": resolution,
            "metrics": {"modularity": 0.0, "service_count": 0, "cross_service_edges": 0},
            "microservices": [],
            "cross_service_dependencies": [],
            "shared_kernel": [n["name"] for n in shared_kernel],
            "infrastructure": [n["name"] for n in infrastructure],
            "assignments": {},
        }

    # 1. Run deterministic Louvain clustering (seed=42 guarantees reproducible results)
    communities = nx.community.louvain_communities(
        G,
        weight="weight",
        resolution=resolution,
        seed=42,
    )

    # Sort communities largest-first for clean, consistent numbering
    communities = sorted(communities, key=len, reverse=True)

    # 2. Compute global Modularity score (Q)
    modularity = (
        round(nx.community.modularity(G, communities, weight="weight"), 4)
        if G.number_of_edges() > 0
        else 0.0
    )

    # 3. Map each class -> its assigned microservice ID
    class_to_service: dict[str, str] = {}
    microservices: list[dict] = []

    for idx, comm in enumerate(communities, start=1):
        cluster_nodes = [node_by_id[nid] for nid in sorted(comm)]
        service_id = f"ms-{idx}"
        service_name = _guess_default_name(cluster_nodes, idx)

        for n in cluster_nodes:
            class_to_service[n["full_name"]] = service_id

        # Calculate internal vs. external dependency weight for this service
        internal_weight = 0
        external_weight = 0
        for u in comm:
            for v, data in G[u].items():
                if v in comm:
                    internal_weight += data["weight"]
                else:
                    external_weight += data["weight"]
        # Internal edges were counted twice (u->v and v->u) in undirected graph
        internal_weight //= 2
        total_weight = internal_weight + external_weight
        cohesion = round(internal_weight / total_weight, 3) if total_weight > 0 else 1.0

        microservices.append({
            "service_id": service_id,
            "suggested_name": service_name,
            "class_count": len(cluster_nodes),
            "entities": [n["name"] for n in cluster_nodes if n["layer"] == "ENTITY"],
            "controllers": [n["name"] for n in cluster_nodes if n["layer"] == "CONTROLLER"],
            "repositories": [n["name"] for n in cluster_nodes if n["layer"] == "REPOSITORY"],
            "classes": [
                {"name": n["name"], "full_name": n["full_name"], "layer": n["layer"]}
                for n in cluster_nodes
            ],
            "metrics": {
                "cohesion": cohesion,
                "internal_weight": internal_weight,
                "external_coupling_weight": external_weight,
            },
        })

    # 4. Identify exact directed edges that cross microservice boundaries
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
                "relation_type": e["relation_type"],
                "weight": e["weight"],
            })

    # Track non-domain assignments too so Neo4j can tag every node
    all_assignments = dict(class_to_service)
    for n in shared_kernel:
        all_assignments[n["full_name"]] = "shared-kernel"
    for n in infrastructure:
        all_assignments[n["full_name"]] = "infrastructure"

    return {
        "resolution": resolution,
        "metrics": {
            "modularity": modularity,
            "service_count": len(microservices),
            "cross_service_edges": len(cross_service_deps),
        },
        "microservices": microservices,
        "cross_service_dependencies": cross_service_deps,
        "shared_kernel": [n["name"] for n in shared_kernel],
        "infrastructure": [n["name"] for n in infrastructure],
        "assignments": all_assignments,
    }