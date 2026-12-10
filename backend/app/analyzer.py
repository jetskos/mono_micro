from pathlib import Path
import tree_sitter_java as tsjava
from tree_sitter import Language, Parser

JAVA_LANGUAGE = Language(tsjava.language())
PARSER = Parser(JAVA_LANGUAGE)

HTTP_ANNOTATIONS = {
    "RequestMapping": "REQUEST",
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "DeleteMapping": "DELETE",
    "PatchMapping": "PATCH",
}

JPA_RELATION_ANNOTATIONS = {"OneToMany", "ManyToOne", "OneToOne", "ManyToMany"}

NON_ENTITY_CONTAINER_TYPES = {
    "Set", "List", "Collection", "Map", "Optional",
    "LinkedHashSet", "HashSet", "ArrayList", "TreeSet",
    "SortedSet", "Iterable", "Stream",
}


def _text(node, source_bytes: bytes) -> str:
    return source_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="ignore")


def _walk(node):
    yield node
    for child in node.children:
        yield from _walk(child)


def _get_annotation_name(ann_node, source_bytes: bytes) -> str | None:
    for child in ann_node.children:
        if child.type in ("identifier", "scoped_identifier"):
            return _text(child, source_bytes).split(".")[-1]
    return None


def _extract_string_arg(ann_node, source_bytes: bytes, preferred_keys: tuple[str, ...] = ("value", "path", "name")) -> str | None:
    """Extract the first string literal argument from an annotation like @Table(name='owners') or @GetMapping('/owners')."""
    arg_list = next((c for c in ann_node.children if c.type == "annotation_argument_list"), None)
    if not arg_list:
        return None

    # Check named pairs first (e.g., name = "owners" or path = "/pets")
    for sub in _walk(arg_list):
        if sub.type == "element_value_pair":
            key_node = sub.child_by_field_name("key")
            val_node = sub.child_by_field_name("value")
            if key_node and val_node and _text(key_node, source_bytes) in preferred_keys:
                for lit in _walk(val_node):
                    if lit.type == "string_literal":
                        return _text(lit, source_bytes).strip('"')

    # Fallback: first direct string literal (e.g., @GetMapping("/owners/new"))
    for sub in _walk(arg_list):
        if sub.type == "string_literal":
            return _text(sub, source_bytes).strip('"')
    return None


def _extract_annotations(node, source_bytes: bytes) -> list[str]:
    annotations = []
    for child in node.children:
        if child.type == "modifiers":
            for mod in child.children:
                if mod.type in ("marker_annotation", "annotation"):
                    ann_name = _get_annotation_name(mod, source_bytes)
                    if ann_name:
                        annotations.append(ann_name)
    return annotations


def _join_route(prefix: str, path: str) -> str:
    p1 = prefix.strip("/")
    p2 = path.strip("/")
    if p1 and p2:
        return f"/{p1}/{p2}"
    if p1:
        return f"/{p1}"
    if p2:
        return f"/{p2}"
    return "/"


def _detect_layer(name: str, annotations: list[str], parents: list[str]) -> str:
    ann_set = set(annotations)
    if "RuntimeHintsRegistrar" in parents or name.endswith("RuntimeHints"):
        return "CONFIG"
    if "MappedSuperclass" in ann_set:
        return "SHARED_BASE"
    if "Entity" in ann_set:
        return "ENTITY"
    if "RestController" in ann_set or "Controller" in ann_set or name.endswith("Controller"):
        return "CONTROLLER"
    if "Service" in ann_set or name.endswith("Service") or name.endswith("ServiceImpl"):
        return "SERVICE"
    if (
        "Repository" in ann_set
        or name.endswith("Repository")
        or any("Repository" in p for p in parents)
    ):
        return "REPOSITORY"
    if "Configuration" in ann_set or "SpringBootApplication" in ann_set or name.endswith("Configuration"):
        return "CONFIG"
    return "OTHER"


def _parse_java_file(file_path: Path, project_root: Path) -> list[dict]:
    source_bytes = file_path.read_bytes()
    tree = PARSER.parse(source_bytes)
    root = tree.root_node

    package_name = ""
    imports: list[str] = []

    for child in root.children:
        if child.type == "package_declaration":
            for sub in child.children:
                if sub.type in ("scoped_identifier", "identifier"):
                    package_name = _text(sub, source_bytes)
        elif child.type == "import_declaration":
            raw_imp = _text(child, source_bytes).replace("import", "").replace("static", "").replace(";", "").strip()
            imports.append(raw_imp)

    classes = []
    decl_types = {"class_declaration", "interface_declaration", "enum_declaration", "record_declaration"}

    for child in root.children:
        if child.type not in decl_types:
            continue

        name_node = child.child_by_field_name("name")
        if not name_node:
            continue
        class_name = _text(name_node, source_bytes)
        full_name = f"{package_name}.{class_name}" if package_name else class_name

        annotations = _extract_annotations(child, source_bytes)
        is_transactional = "Transactional" in annotations
        table_name = None
        class_route_prefix = ""

        # Inspect class-level annotation arguments (@Table, @RequestMapping)
        for mod_container in child.children:
            if mod_container.type == "modifiers":
                for mod in mod_container.children:
                    if mod.type in ("annotation", "marker_annotation"):
                        ann_name = _get_annotation_name(mod, source_bytes)
                        if ann_name == "Table":
                            table_name = _extract_string_arg(mod, source_bytes, preferred_keys=("name", "value"))
                        elif ann_name == "RequestMapping":
                            class_route_prefix = _extract_string_arg(mod, source_bytes, preferred_keys=("value", "path")) or ""

        parents: list[str] = []
        methods: list[str] = []
        referenced_types: set[str] = set()
        http_routes: list[str] = []
        jpa_relations: list[str] = []       # Stored in Neo4j as ["OneToMany:Pet", ...]
        jpa_relation_targets: set[str] = set()

        for sub in _walk(child):
            if sub.type in ("superclass", "super_interfaces", "extends_interfaces"):
                for t in _walk(sub):
                    if t.type == "type_identifier":
                        parents.append(_text(t, source_bytes))

            elif sub.type == "field_declaration":
                field_anns = _extract_annotations(sub, source_bytes)
                rel_anns = [a for a in field_anns if a in JPA_RELATION_ANNOTATIONS]
                if rel_anns:
                    # Collect referenced target entity types outside modifiers
                    for f_child in sub.children:
                        if f_child.type == "modifiers":
                            continue
                        for t in _walk(f_child):
                            if t.type == "type_identifier":
                                target_type = _text(t, source_bytes)
                                if target_type not in NON_ENTITY_CONTAINER_TYPES and target_type != class_name:
                                    jpa_relation_targets.add(target_type)
                                    for rel in rel_anns:
                                        entry = f"{rel}:{target_type}"
                                        if entry not in jpa_relations:
                                            jpa_relations.append(entry)

            elif sub.type == "method_declaration":
                m_name = sub.child_by_field_name("name")
                if m_name:
                    methods.append(_text(m_name, source_bytes))

                m_anns = _extract_annotations(sub, source_bytes)
                if "Transactional" in m_anns:
                    is_transactional = True

                # Extract HTTP routes & getter-level JPA relations
                for m_child in sub.children:
                    if m_child.type != "modifiers":
                        continue
                    for mod in m_child.children:
                        if mod.type not in ("annotation", "marker_annotation"):
                            continue
                        ann_name = _get_annotation_name(mod, source_bytes)
                        if ann_name in HTTP_ANNOTATIONS:
                            verb = HTTP_ANNOTATIONS[ann_name]
                            sub_path = _extract_string_arg(mod, source_bytes, preferred_keys=("value", "path")) or ""
                            full_route = f"{verb} {_join_route(class_route_prefix, sub_path)}"
                            if full_route not in http_routes:
                                http_routes.append(full_route)
                        elif ann_name in JPA_RELATION_ANNOTATIONS:
                            ret_node = sub.child_by_field_name("type")
                            if ret_node:
                                for t in _walk(ret_node):
                                    if t.type == "type_identifier":
                                        target_type = _text(t, source_bytes)
                                        if target_type not in NON_ENTITY_CONTAINER_TYPES and target_type != class_name:
                                            jpa_relation_targets.add(target_type)
                                            entry = f"{ann_name}:{target_type}"
                                            if entry not in jpa_relations:
                                                jpa_relations.append(entry)

            elif sub.type == "type_identifier":
                referenced_types.add(_text(sub, source_bytes))

        layer = _detect_layer(class_name, annotations, parents)
        kind = child.type.replace("_declaration", "")

        classes.append({
            "name": class_name,
            "package": package_name,
            "full_name": full_name,
            "file_path": str(file_path.relative_to(project_root)).replace("\\", "/"),
            "kind": kind,
            "layer": layer,
            "annotations": annotations,
            "methods": methods,
            "table_name": table_name or "",
            "is_transactional": is_transactional,
            "http_routes": http_routes,
            "jpa_relations": jpa_relations,
            # Internal Pass-2 helpers (stripped before Neo4j save)
            "imports": imports,
            "parents": list(dict.fromkeys(parents)),
            "jpa_relation_targets": list(jpa_relation_targets),
            "referenced_types": list(referenced_types),
        })

    return classes


def _resolve_target(type_name: str, src_cls: dict, by_full_name: dict, by_simple_name: dict) -> dict | None:
    if type_name in by_full_name:
        return by_full_name[type_name]
    for imp in src_cls["imports"]:
        if imp.endswith(f".{type_name}") and imp in by_full_name:
            return by_full_name[imp]
    same_pkg = f"{src_cls['package']}.{type_name}" if src_cls["package"] else type_name
    if same_pkg in by_full_name:
        return by_full_name[same_pkg]
    for imp in src_cls["imports"]:
        if imp.endswith(".*"):
            candidate = imp[:-1] + type_name
            if candidate in by_full_name:
                return by_full_name[candidate]
    matches = by_simple_name.get(type_name, [])
    if len(matches) == 1:
        return matches[0]
    return None


def analyze_java_project(project_path: str) -> dict:
    root = Path(project_path).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Project path not found: {root}")

    java_files = [
        p for p in root.rglob("*.java")
        if "/src/test/" not in p.as_posix()
        and "/target/" not in p.as_posix()
        and "/build/" not in p.as_posix()
    ]

    all_classes: list[dict] = []
    for jf in java_files:
        all_classes.extend(_parse_java_file(jf, root))

    by_full_name = {c["full_name"]: c for c in all_classes}
    by_simple_name: dict[str, list[dict]] = {}
    for c in all_classes:
        by_simple_name.setdefault(c["name"], []).append(c)

    edges_map: dict[tuple[str, str], dict] = {}

    for src in all_classes:
        # 1. Inheritance / Interface implementation (Weight 3)
        for parent_name in src["parents"]:
            target = _resolve_target(parent_name, src, by_full_name, by_simple_name)
            if target and target["full_name"] != src["full_name"]:
                edges_map[(src["full_name"], target["full_name"])] = {
                    "source": src["full_name"],
                    "target": target["full_name"],
                    "relation_type": "EXTENDS_OR_IMPLEMENTS",
                    "weight": 3,
                }

        # 2. Explicit JPA foreign-key relationships (Weight 3)
        for jpa_target in src["jpa_relation_targets"]:
            target = _resolve_target(jpa_target, src, by_full_name, by_simple_name)
            if target and target["full_name"] != src["full_name"]:
                key = (src["full_name"], target["full_name"])
                if key not in edges_map:
                    edges_map[key] = {
                        "source": src["full_name"],
                        "target": target["full_name"],
                        "relation_type": "JPA_RELATION",
                        "weight": 3,
                    }

        # 3. General type & data references (Weight 2 for ENTITY/REPOSITORY, else 1)
        for ref_name in src["referenced_types"]:
            target = _resolve_target(ref_name, src, by_full_name, by_simple_name)
            if target and target["full_name"] != src["full_name"]:
                key = (src["full_name"], target["full_name"])
                if key in edges_map:
                    continue
                is_data = target["layer"] in ("ENTITY", "REPOSITORY")
                edges_map[key] = {
                    "source": src["full_name"],
                    "target": target["full_name"],
                    "relation_type": "USES_DATA" if is_data else "DEPENDS_ON",
                    "weight": 2 if is_data else 1,
                }

    clean_nodes = [
        {
            "name": c["name"],
            "package": c["package"],
            "full_name": c["full_name"],
            "file_path": c["file_path"],
            "kind": c["kind"],
            "layer": c["layer"],
            "annotations": c["annotations"],
            "methods": c["methods"],
            "table_name": c["table_name"],
            "is_transactional": c["is_transactional"],
            "http_routes": c["http_routes"],
            "jpa_relations": c["jpa_relations"],
        }
        for c in all_classes
    ]

    layers_count: dict[str, int] = {}
    for n in clean_nodes:
        layers_count[n["layer"]] = layers_count.get(n["layer"], 0) + 1

    return {
        "nodes": clean_nodes,
        "edges": list(edges_map.values()),
        "summary": {
            "files_scanned": len(java_files),
            "classes_found": len(clean_nodes),
            "dependencies_found": len(edges_map),
            "http_routes_found": sum(len(n["http_routes"]) for n in clean_nodes),
            "jpa_relations_found": sum(len(n["jpa_relations"]) for n in clean_nodes),
            "transactional_classes": sum(1 for n in clean_nodes if n["is_transactional"]),
            "layers": layers_count,
        },
    }