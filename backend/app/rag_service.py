import json
import os
import re
import httpx
from dotenv import load_dotenv
from app.llm_service import READINESS_RANK, _compute_readiness

load_dotenv()

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:3b")


MIGRATION_PATTERNS: list[dict] = [
    {
        "id": "strangler-fig",
        "title": "Strangler Fig Pattern",
        "category": "Incremental Extraction",
        "risk_triggers": [],
        "keywords": [
            "strangler", "extract", "first", "order", "ready", "gateway",
            "route", "routing", "incremental", "migration", "start",
        ],
        "when_to_use": (
            "Best for cohesive, zero-coupling services (cohesion == 1.0, READY readiness) "
            "that own isolated tables and HTTP endpoints."
        ),
        "spring_boot_guidance": (
            "Place Spring Cloud Gateway in front of the monolith, deploy the extracted Spring Boot "
            "service with its own schema/tables, and progressively shift matching HTTP routes from "
            "the monolith to the new service."
        ),
    },
    {
        "id": "database-per-service",
        "title": "Database-per-Service & ID Reference Decoupling",
        "category": "Data Architecture",
        "risk_triggers": ["JPA_RELATION_SPLIT"],
        "keywords": [
            "jpa", "foreign", "key", "join", "manytoone", "onetomany", "manytomany",
            "entity", "table", "database", "schema", "sql", "pettype", "split", "id",
        ],
        "when_to_use": (
            "Required when a JPA entity relationship (@ManyToOne, @OneToMany, @ManyToMany) crosses "
            "a microservice boundary (JPA_RELATION_SPLIT)."
        ),
        "spring_boot_guidance": (
            "Replace direct @ManyToOne / @OneToMany entity object references with scalar foreign IDs "
            "(e.g., private Integer petTypeId;), remove cross-service SQL foreign key constraints, "
            "and fetch or cache reference data via REST or domain events."
        ),
    },
    {
        "id": "api-composition",
        "title": "API Composition / Backend-for-Frontend (BFF)",
        "category": "Cross-Service Queries",
        "risk_triggers": ["CROSS_SERVICE_DATA_ACCESS", "JPA_RELATION_SPLIT"],
        "keywords": [
            "controller", "repository", "read", "query", "join", "compose", "rest",
            "client", "feign", "webclient", "data", "access", "ownerrepository",
        ],
        "when_to_use": (
            "Use when a controller in one service directly reads entities or repositories owned "
            "by another service (CROSS_SERVICE_DATA_ACCESS)."
        ),
        "spring_boot_guidance": (
            "Remove the foreign Repository injection, expose focused read endpoints on the owning "
            "service, and aggregate DTO responses via Spring WebClient / RestClient or an API "
            "Gateway / BFF layer."
        ),
    },
    {
        "id": "event-driven-decoupling",
        "title": "Event-Driven Decoupling or Service Merge",
        "category": "Dependency Breaking",
        "risk_triggers": ["CIRCULAR_DEPENDENCY"],
        "keywords": [
            "cycle", "circular", "loop", "bidirectional", "merge", "coupling",
            "distributed", "monolith", "event", "kafka", "rabbitmq", "async",
        ],
        "when_to_use": (
            "Use when two or more candidate services form a circular dependency (A -> B -> A), "
            "risking a distributed monolith."
        ),
        "spring_boot_guidance": (
            "Option 1 (Preferred for tightly coupled sub-domains): Merge the two candidate services "
            "into one bounded context and verify via Before/After simulation. "
            "Option 2 (If domains must stay separate): Invert one call direction using asynchronous "
            "domain events (Spring Kafka / RabbitMQ) or move the misplaced controller to the owning service."
        ),
    },
    {
        "id": "saga-pattern",
        "title": "Saga Pattern (Choreography / Orchestration)",
        "category": "Distributed Transactions",
        "risk_triggers": ["DISTRIBUTED_TRANSACTION"],
        "keywords": [
            "transaction", "transactional", "acid", "rollback", "compensating",
            "saga", "consistency", "eventual", "write", "commit",
        ],
        "when_to_use": (
            "Required when a @Transactional workflow mutates data across two different microservices "
            "(DISTRIBUTED_TRANSACTION)."
        ),
        "spring_boot_guidance": (
            "Replace single-database ACID transactions with a sequence of local transactions. "
            "Each service commits locally and emits an event (or responds to a Saga orchestrator), "
            "defining compensating actions if a downstream step fails."
        ),
    },
    {
        "id": "transactional-outbox",
        "title": "Transactional Outbox Pattern",
        "category": "Reliable Messaging",
        "risk_triggers": ["DISTRIBUTED_TRANSACTION", "CROSS_SERVICE_DATA_ACCESS"],
        "keywords": [
            "outbox", "dual", "broker", "kafka", "event", "reliable", "debezium",
            "cdc", "publish", "transaction", "transactional",
        ],
        "when_to_use": (
            "Use whenever a service must both update its local database and reliably publish an "
            "event to other microservices without dual-write inconsistencies."
        ),
        "spring_boot_guidance": (
            "Insert the domain event into an `outbox_events` table inside the same local @Transactional "
            "database commit, then relay records asynchronously via a scheduled poller or Debezium CDC."
        ),
    },
    {
        "id": "shared-kernel",
        "title": "Shared Kernel Artifact",
        "category": "Code Reuse",
        "risk_triggers": [],
        "keywords": [
            "shared", "kernel", "mappedsuperclass", "baseentity", "namedentity",
            "person", "inheritance", "extends", "library", "common", "jar", "maven",
        ],
        "when_to_use": (
            "Use for @MappedSuperclass base classes or common value objects inherited by entities "
            "in multiple microservices."
        ),
        "spring_boot_guidance": (
            "Extract minimal base classes (such as BaseEntity or NamedEntity) into a tightly versioned "
            "Maven/Gradle library, or duplicate simple fields per service to preserve full deployment "
            "autonomy."
        ),
    },
    {
        "id": "anti-corruption-layer",
        "title": "Anti-Corruption Layer (ACL)",
        "category": "Boundary Protection",
        "risk_triggers": ["CROSS_SERVICE_DATA_ACCESS"],
        "keywords": [
            "acl", "anti", "corruption", "adapter", "translator", "legacy",
            "dto", "contract", "boundary", "refactor", "clean",
        ],
        "when_to_use": (
            "Use when a newly extracted microservice must still talk to legacy monolith endpoints "
            "without leaking legacy entity structures into the new bounded context."
        ),
        "spring_boot_guidance": (
            "Introduce a dedicated adapter/client package inside the new service that translates "
            "legacy monolith payloads into clean internal domain DTOs."
        ),
    },
]


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def retrieve_migration_patterns(
    question: str,
    active_plan: dict,
    top_k: int = 3,
) -> list[dict]:
    """Retrieve the most relevant migration patterns using query tokens + active graph risks."""
    query_tokens = _tokenize(question)
    active_risk_types = {r.get("type") for r in active_plan.get("risks", [])}

    scored: list[tuple[float, dict]] = []
    for pattern in MIGRATION_PATTERNS:
        score = 0.0

        keyword_set = set(pattern["keywords"])
        title_tokens = _tokenize(pattern["title"])
        body_tokens = _tokenize(
            f"{pattern['when_to_use']} {pattern['spring_boot_guidance']}"
        )

        # Direct keyword & title matches carry highest weight
        score += 3.0 * len(query_tokens & keyword_set)
        score += 4.0 * len(query_tokens & title_tokens)
        score += 1.0 * len(query_tokens & body_tokens)

        # Boost patterns that directly solve active risks in the current graph
        matching_risks = active_risk_types & set(pattern["risk_triggers"])
        if matching_risks:
            score += 2.0 * len(matching_risks)

        # If graph has a READY service (cohesion 1.0) and user asks what to extract/start with
        if pattern["id"] == "strangler-fig" and any(
            s["metrics"]["cohesion"] == 1.0
            for s in active_plan.get("microservices", [])
        ):
            if query_tokens & {"first", "start", "extract", "order", "plan", "migrate", "ready"}:
                score += 4.0

        scored.append((score, pattern))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [p for _, p in scored[:top_k]]


def _build_copilot_graph_context(
    project_id: str,
    active_plan: dict,
    decisions: list[dict],
) -> dict:
    """Compact live snapshot of the project's Neo4j decomposition for GraphRAG grounding."""
    services = []
    for svc in active_plan.get("microservices", []):
        services.append({
            "service_id": svc["service_id"],
            "name": svc["suggested_name"],
            "cohesion": svc["metrics"]["cohesion"],
            "external_coupling": svc["metrics"]["external_coupling_weight"],
            "entities": svc.get("entities", []),
            "tables_owned": svc.get("tables_owned", []),
            "controllers": svc.get("controllers", []),
            "repositories": svc.get("repositories", []),
            "http_routes": svc.get("http_routes", []),
            "transactional_classes": svc.get("transactional_classes", []),
            "classes": [c["name"] for c in svc.get("classes", [])],
        })

    return {
        "project_id": project_id,
        "metrics": active_plan.get("metrics", {}),
        "microservices": services,
        "cross_service_dependencies": active_plan.get("cross_service_dependencies", []),
        "circular_dependencies": active_plan.get("circular_dependencies", []),
        "risks": active_plan.get("risks", []),
        "shared_kernel": active_plan.get("shared_kernel", []),
        "infrastructure": active_plan.get("infrastructure", []),
        "recent_architect_decisions": [
            {
                "action": d["action"],
                "target": d["target"],
                "verdict": d["impact_verdict"],
                "comment": d["comment"],
            }
            for d in decisions[:5]
        ],
    }


def answer_architecture_question(
    project_id: str,
    question: str,
    active_plan: dict,
    decisions: list[dict],
    history: list[dict] | None = None,
) -> dict:
    """Answer an architect's question grounded in live Neo4j graph data + retrieved migration patterns."""
    retrieved = retrieve_migration_patterns(question, active_plan, top_k=3)
    graph_context = _build_copilot_graph_context(project_id, active_plan, decisions)

    patterns_block = "\n\n".join(
        f"### Pattern: {p['title']} ({p['category']})\n"
        f"- When to use: {p['when_to_use']}\n"
        f"- Spring Boot guidance: {p['spring_boot_guidance']}"
        for p in retrieved
    )

    system_prompt = (
        "You are Mono-Micro Copilot, a senior Java Spring Boot microservices architect. "
        "Answer the user's question concisely, practically, and accurately using ONLY the live "
        "monolith graph JSON and the retrieved migration patterns below.\n"
        "Strict grounding rules:\n"
        "1. Always cite real service IDs (e.g., ms-1, ms-2), Java class names, SQL tables, "
        "and metrics from the live graph JSON.\n"
        "2. Do NOT invent Java classes, services, tables, or risks that are not in the JSON.\n"
        "3. Reference the retrieved migration pattern names where relevant and give concrete "
        "Spring Boot refactoring steps.\n"
        "4. Reply in the same language as the user's question (English or French).\n\n"
        "5. When asked which service to extract first, ALWAYS follow `recommended_extraction_order` "
"and prioritize services with `extraction_readiness: READY` using the Strangler Fig pattern.\n\n"
        f"=== LIVE NEO4J ARCHITECTURE GRAPH ===\n{json.dumps(graph_context, indent=2)}\n\n"
        f"=== RETRIEVED MIGRATION PATTERNS ===\n{patterns_block}"
    )

    messages = [{"role": "system", "content": system_prompt}]
    for msg in (history or [])[-4:]:
        role = msg.get("role")
        content = msg.get("content", "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})

    messages.append({"role": "user", "content": question})

    payload = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "options": {
            "temperature": 0.2,
            "num_ctx": 4096,
        },
        "messages": messages,
    }

    try:
        response = httpx.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json=payload,
            timeout=120.0,
        )
        response.raise_for_status()
    except httpx.ConnectError as exc:
        raise RuntimeError(
            f"Cannot connect to Ollama at {OLLAMA_BASE_URL}. "
            "Start Ollama and make sure the service is running."
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(
            f"Ollama returned HTTP {exc.response.status_code}: {exc.response.text}. "
            f"Ensure model '{OLLAMA_MODEL}' is pulled."
        ) from exc

    answer = response.json()["message"]["content"].strip()

    return {
        "project_id": project_id,
        "llm_model": OLLAMA_MODEL,
        "answer": answer,
        "retrieved_patterns": [
            {
                "id": p["id"],
                "title": p["title"],
                "category": p["category"],
            }
            for p in retrieved
        ],
    }

def _build_copilot_graph_context(
    project_id: str,
    active_plan: dict,
    decisions: list[dict],
) -> dict:
    """Compact live snapshot of the project's Neo4j decomposition with deterministic readiness."""
    all_risks = active_plan.get("risks", [])
    services = []
    readiness_map: dict[str, str] = {}

    for svc in active_plan.get("microservices", []):
        sid = svc["service_id"]
        involved = [r for r in all_risks if sid in r.get("services", [])]
        readiness = _compute_readiness(svc, involved)
        readiness_map[sid] = readiness

        services.append({
            "service_id": sid,
            "name": svc["suggested_name"],
            "extraction_readiness": readiness,
            "cohesion": svc["metrics"]["cohesion"],
            "external_coupling": svc["metrics"]["external_coupling_weight"],
            "entities": svc.get("entities", []),
            "tables_owned": svc.get("tables_owned", []),
            "controllers": svc.get("controllers", []),
            "repositories": svc.get("repositories", []),
            "http_routes": svc.get("http_routes", []),
            "transactional_classes": svc.get("transactional_classes", []),
            "classes": [c["name"] for c in svc.get("classes", [])],
        })

    ordered = sorted(
        active_plan.get("microservices", []),
        key=lambda s: (READINESS_RANK[readiness_map[s["service_id"]]], -s["metrics"]["cohesion"]),
    )

    return {
        "project_id": project_id,
        "metrics": active_plan.get("metrics", {}),
        "recommended_extraction_order": [s["service_id"] for s in ordered],
        "microservices": services,
        "cross_service_dependencies": active_plan.get("cross_service_dependencies", []),
        "circular_dependencies": active_plan.get("circular_dependencies", []),
        "risks": all_risks,
        "shared_kernel": active_plan.get("shared_kernel", []),
        "infrastructure": active_plan.get("infrastructure", []),
        "recent_architect_decisions": [
            {
                "action": d["action"],
                "target": d["target"],
                "verdict": d["impact_verdict"],
                "comment": d["comment"],
            }
            for d in decisions[:5]
        ],
    }