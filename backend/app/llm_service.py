import json
import os
import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, Field

load_dotenv()

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:3b")

READINESS_RANK = {"READY": 0, "MODERATE_EFFORT": 1, "HIGH_RISK": 2}


class ServiceSemanticProfile(BaseModel):
    service_id: str = Field(description="Exact service_id from the input, e.g. ms-1")
    ddd_name: str = Field(description="Clean PascalCase DDD microservice name, e.g. VeterinaryService")
    bounded_context: str = Field(description="Short business domain / bounded context label")
    business_responsibility: str = Field(description="1-2 sentence summary of what this service owns")


class MigrationAdvisory(BaseModel):
    executive_summary: str = Field(
        description="2-3 complete sentences summarizing the decomposition quality, safest service to extract first, and main risks."
    )
    services: list[ServiceSemanticProfile]


def _compute_readiness(svc: dict, involved_risks: list[dict]) -> str:
    """Deterministic readiness grade so LLM output can never contradict static risk analysis."""
    if any(r.get("severity") == "HIGH" for r in involved_risks):
        return "HIGH_RISK"
    if svc["metrics"]["cohesion"] == 1.0 and not involved_risks:
        return "READY"
    return "MODERATE_EFFORT"


def _build_grounded_actions(svc: dict, readiness: str, involved_risks: list[dict]) -> list[str]:
    """Generate concrete, zero-hallucination refactoring steps directly from static graph evidence."""
    if readiness == "READY":
        tables = ", ".join(svc.get("tables_owned", [])) or "none"
        route_count = len(svc.get("http_routes", []))
        return [
            f"Extract {svc['service_id']} first using the Strangler Fig pattern (cohesion 1.0, zero external coupling).",
            f"Isolate owned database tables ({tables}) and route its {route_count} HTTP endpoint(s) through an API Gateway.",
        ]

    actions: list[str] = []
    seen: set[str] = set()
    for r in involved_risks:
        step = f"[{r['type']}] {r['description']} Recommended pattern: {r['recommended_pattern']}."
        if step not in seen:
            seen.add(step)
            actions.append(step)

    return actions[:4] or ["Review cross-service edges and introduce explicit REST/event contracts before extraction."]


def _build_compact_context(
    project_id: str, cluster_plan: dict
) -> tuple[dict, dict[str, str], dict[str, list[str]], list[str]]:
    """Build the GraphRAG context alongside deterministic readiness, actions, and extraction order."""
    all_risks = cluster_plan.get("risks", [])
    compact_services = []
    readiness_map: dict[str, str] = {}
    actions_map: dict[str, list[str]] = {}

    for svc in cluster_plan.get("microservices", []):
        sid = svc["service_id"]
        involved_risks = [r for r in all_risks if sid in r.get("services", [])]
        readiness = _compute_readiness(svc, involved_risks)

        readiness_map[sid] = readiness
        actions_map[sid] = _build_grounded_actions(svc, readiness, involved_risks)

        compact_services.append({
            "service_id": sid,
            "baseline_name": svc["suggested_name"],
            "readiness": readiness,
            "entities": svc.get("entities", []),
            "tables_owned": svc.get("tables_owned", []),
            "controllers": svc.get("controllers", []),
            "repositories": svc.get("repositories", []),
            "http_routes": svc.get("http_routes", []),
            "cohesion": svc["metrics"]["cohesion"],
            "external_coupling_weight": svc["metrics"]["external_coupling_weight"],
            "risk_types": sorted({r["type"] for r in involved_risks}),
        })

    ordered_services = sorted(
        cluster_plan.get("microservices", []),
        key=lambda s: (READINESS_RANK[readiness_map[s["service_id"]]], -s["metrics"]["cohesion"]),
    )
    extraction_order = [s["service_id"] for s in ordered_services]

    context = {
        "project_id": project_id,
        "global_metrics": cluster_plan.get("metrics", {}),
        "recommended_extraction_order": extraction_order,
        "microservices": compact_services,
        "circular_dependencies": cluster_plan.get("circular_dependencies", []),
        "shared_kernel": cluster_plan.get("shared_kernel", []),
    }
    return context, readiness_map, actions_map, extraction_order


def generate_semantic_recommendations(project_id: str, cluster_plan: dict) -> dict:
    """
    Combine deterministic graph-based readiness/actions with local Ollama DDD semantics.
    """
    context, readiness_map, actions_map, extraction_order = _build_compact_context(
        project_id, cluster_plan
    )

    system_prompt = (
        "You are a senior Domain-Driven Design (DDD) architect reviewing a Java Spring Boot "
        "monolith decomposition. Rely ONLY on the provided JSON. Do not invent classes or risks. "
        "Assign each service a clean PascalCase ddd_name (e.g. VeterinaryDirectoryService, "
        "OwnerPetService, PetCatalogService), a concise bounded_context, and a clear 1-2 sentence "
        "business_responsibility. Write executive_summary as 2-3 complete sentences ending with a period."
    )

    user_prompt = (
        "Provide the DDD semantic profiles and executive summary for this decomposition:\n\n"
        f"{json.dumps(context, indent=2)}"
    )

    payload = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "format": MigrationAdvisory.model_json_schema(),
        "options": {
            "temperature": 0.0,
            "num_ctx": 4096,
        },
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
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
            f"Ensure model '{OLLAMA_MODEL}' is pulled (run: ollama pull {OLLAMA_MODEL})."
        ) from exc

    raw_content = response.json()["message"]["content"]
    advisory = MigrationAdvisory.model_validate_json(raw_content)
    profile_by_id = {s.service_id: s.model_dump() for s in advisory.services}

    enriched_services = []
    for svc in cluster_plan.get("microservices", []):
        sid = svc["service_id"]
        svc_copy = dict(svc)
        ai_profile = profile_by_id.get(sid) or {
            "service_id": sid,
            "ddd_name": svc["suggested_name"],
            "bounded_context": "Core Domain",
            "business_responsibility": f"Owns {', '.join(svc.get('entities', [])) or 'domain classes'}.",
        }
        ai_profile["extraction_readiness"] = readiness_map[sid]
        ai_profile["recommended_actions"] = actions_map[sid]
        svc_copy["ai_profile"] = ai_profile
        enriched_services.append(svc_copy)

    return {
        "project_id": project_id,
        "llm_model": OLLAMA_MODEL,
        "advisory_note": cluster_plan["advisory_note"],
        "resolution": cluster_plan["resolution"],
        "metrics": cluster_plan["metrics"],
        "ai_summary": {
            "executive_summary": advisory.executive_summary,
            "recommended_extraction_order": extraction_order,
        },
        "microservices": enriched_services,
        "cross_service_dependencies": cluster_plan["cross_service_dependencies"],
        "circular_dependencies": cluster_plan["circular_dependencies"],
        "risks": cluster_plan["risks"],
        "shared_kernel": cluster_plan["shared_kernel"],
        "infrastructure": cluster_plan["infrastructure"],
    }