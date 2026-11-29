from pathlib import Path
import tree_sitter_java as tsjava
from tree_sitter import Language, Node, Parser

# Initialize Tree-sitter once with the modern Java grammar
JAVA_LANGUAGE = Language(tsjava.language())
PARSER = Parser(JAVA_LANGUAGE)

# AST node types representing top-level Java types
TYPE_DECL_NODES = {
    "class_declaration",
    "interface_declaration",
    "enum_declaration",
    "record_declaration",
}


def _text(node: Node | None) -> str:
    """Safely extract the source text of a Tree-sitter node."""
    if node is None or node.text is None:
        return ""
    return node.text.decode("utf-8", errors="ignore")


def _walk(node: Node):
    """Yield a node and all of its descendants (simple tree traversal)."""
    yield node
    for child in node.children:
        yield from _walk(child)


def _extract_annotations(type_node: Node) -> list[str]:
    """Read Spring/JPA annotations on a class (e.g., Entity, Controller, Service)."""
    annotations = []
    for child in type_node.children:
        if child.type == "modifiers":
            for mod in child.children:
                if mod.type in ("marker_annotation", "annotation"):
                    name_node = mod.child_by_field_name("name")
                    if name_node:
                        # Strip package prefix if written like @jakarta.persistence.Entity
                        annotations.append(_text(name_node).split(".")[-1])
    return annotations


def _detect_layer(annotations: list[str], class_name: str, parents: list[str]) -> str:
    """Classify each Java class into its Spring Boot architectural role."""
    ann_set = set(annotations)

    if "MappedSuperclass" in ann_set:
        return "SHARED_BASE"
    if "Entity" in ann_set:
        return "ENTITY"
    if "RestController" in ann_set or "Controller" in ann_set:
        return "CONTROLLER"
    if "Service" in ann_set:
        return "SERVICE"
    if "Repository" in ann_set or any("Repository" in p for p in parents):
        return "REPOSITORY"
    if "SpringBootApplication" in ann_set or "Configuration" in ann_set:
        return "CONFIG"
    if class_name.endswith("Controller"):
        return "CONTROLLER"
    if class_name.endswith("Repository"):
        return "REPOSITORY"
    if class_name.endswith("Service") or class_name.endswith("ServiceImpl"):
        return "SERVICE"
    return "OTHER"


def _parse_java_file(java_file: Path, project_root: Path) -> list[dict]:
    """Parse one .java file and extract its top-level classes/interfaces."""
    source_bytes = java_file.read_bytes()
    tree = PARSER.parse(source_bytes)
    root = tree.root_node

    package_name = ""
    imports: list[str] = []
    extracted: list[dict] = []

    for child in root.children:
        # 1. Extract package name (e.g., org.springframework.samples.petclinic.owner)
        if child.type == "package_declaration":
            for sub in child.children:
                if sub.type in ("scoped_identifier", "identifier"):
                    package_name = _text(sub)

        # 2. Extract import statements
        elif child.type == "import_declaration":
            raw_import = _text(child).replace("import", "").replace("static", "").replace(";", "").strip()
            if raw_import:
                imports.append(raw_import)

        # 3. Extract top-level class / interface / enum / record
        elif child.type in TYPE_DECL_NODES:
            name_node = child.child_by_field_name("name")
            if not name_node:
                continue

            class_name = _text(name_node)
            full_name = f"{package_name}.{class_name}" if package_name else class_name
            annotations = _extract_annotations(child)

            # Collect parent classes & interfaces (extends / implements)
            parents: list[str] = []
            for sub in child.children:
                if sub.type in ("superclass", "super_interfaces", "extends_interfaces"):
                    for node in _walk(sub):
                        if node.type == "type_identifier":
                            parents.append(_text(node))

            # Collect method names & every referenced type inside the class body
            methods: list[str] = []
            referenced_types: set[str] = set()
            for node in _walk(child):
                if node.type == "method_declaration":
                    m_name = node.child_by_field_name("name")
                    if m_name:
                        methods.append(_text(m_name))
                elif node.type == "type_identifier":
                    ref = _text(node)
                    if ref and ref != class_name:
                        referenced_types.add(ref)

            extracted.append({
                "name": class_name,
                "package": package_name,
                "full_name": full_name,
                "file_path": str(java_file.relative_to(project_root)).replace("\\", "/"),
                "kind": child.type.replace("_declaration", ""),
                "layer": _detect_layer(annotations, class_name, parents),
                "annotations": annotations,
                "methods": methods,
                "imports": imports,
                "parents": list(set(parents)),
                "referenced_types": list(referenced_types),
            })

    return extracted


def _resolve_target(
    simple_name: str,
    source_cls: dict,
    by_full_name: dict[str, dict],
    by_simple_name: dict[str, list[dict]],
) -> dict | None:
    """Resolve a simple Java class name (e.g. 'Pet') to an internal project class."""
    # 1. Exact explicit import match (e.g., import ...owner.Pet)
    for imp in source_cls["imports"]:
        if imp.endswith(f".{simple_name}") and imp in by_full_name:
            return by_full_name[imp]

    # 2. Same-package match (Java classes in the same package don't need imports!)
    same_pkg = f"{source_cls['package']}.{simple_name}" if source_cls["package"] else simple_name
    if same_pkg in by_full_name:
        return by_full_name[same_pkg]

    # 3. Wildcard import match (e.g., import ...model.*)
    for imp in source_cls["imports"]:
        if imp.endswith(".*"):
            candidate = f"{imp[:-2]}.{simple_name}"
            if candidate in by_full_name:
                return by_full_name[candidate]

    # 4. Fallback: if only one class in the whole monolith has this name
    matches = by_simple_name.get(simple_name, [])
    if len(matches) == 1:
        return matches[0]

    return None


def analyze_java_project(project_path: str) -> dict:
    """
    Main entry point: scans a Java project folder and returns
    {'nodes': [...], 'edges': [...], 'summary': {...}}.
    """
    root = Path(project_path).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Project path not found: {root}")

    # Find all .java files, skipping test folders and build output
    java_files = [
        f for f in root.rglob("*.java")
        if "src/test" not in str(f).replace("\\", "/")
        and "/target/" not in str(f).replace("\\", "/")
        and "/build/" not in str(f).replace("\\", "/")
    ]

    # PASS 1: Catalog every class in the monolith
    all_classes: list[dict] = []
    for java_file in java_files:
        all_classes.extend(_parse_java_file(java_file, root))

    by_full_name = {c["full_name"]: c for c in all_classes}
    by_simple_name: dict[str, list[dict]] = {}
    for c in all_classes:
        by_simple_name.setdefault(c["name"], []).append(c)

    # PASS 2: Build weighted dependencies between internal classes only
    edges_map: dict[tuple[str, str], dict] = {}

    for src in all_classes:
        # 2a. Inheritance & Interface implementation edges (highest weight = 3)
        for parent_name in src["parents"]:
            target = _resolve_target(parent_name, src, by_full_name, by_simple_name)
            if target and target["full_name"] != src["full_name"]:
                key = (src["full_name"], target["full_name"])
                edges_map[key] = {
                    "source": src["full_name"],
                    "target": target["full_name"],
                    "relation_type": "EXTENDS_OR_IMPLEMENTS",
                    "weight": 3,
                }

        # 2b. Type / Field / Method references
        for ref_name in src["referenced_types"]:
            target = _resolve_target(ref_name, src, by_full_name, by_simple_name)
            if target and target["full_name"] != src["full_name"]:
                key = (src["full_name"], target["full_name"])
                # Don't downgrade an existing inheritance edge
                if key in edges_map:
                    continue

                # Higher weight (2) when depending on database entities or repositories
                is_data_layer = target["layer"] in ("ENTITY", "REPOSITORY")
                edges_map[key] = {
                    "source": src["full_name"],
                    "target": target["full_name"],
                    "relation_type": "USES_DATA" if is_data_layer else "DEPENDS_ON",
                    "weight": 2 if is_data_layer else 1,
                }

    # Build clean node objects (drop temporary helper lists like imports/referenced_types)
    nodes = [
        {
            "name": c["name"],
            "package": c["package"],
            "full_name": c["full_name"],
            "file_path": c["file_path"],
            "kind": c["kind"],
            "layer": c["layer"],
            "annotations": c["annotations"],
            "methods": c["methods"],
        }
        for c in all_classes
    ]

    edges = list(edges_map.values())

    # Quick layer breakdown for the summary
    layer_counts: dict[str, int] = {}
    for n in nodes:
        layer_counts[n["layer"]] = layer_counts.get(n["layer"], 0) + 1

    return {
        "nodes": nodes,
        "edges": edges,
        "summary": {
            "files_scanned": len(java_files),
            "classes_found": len(nodes),
            "dependencies_found": len(edges),
            "layers": layer_counts,
        },
    }