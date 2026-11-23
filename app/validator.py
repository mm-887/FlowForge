import re
from collections import deque
from typing import Iterator

from app.schemas import Workflow

# Matches "{{ n2.output.daily.0 }}" and captures only the leading id ("n2").
#   \{\{    literal "{{"
#   \s*     optional spaces
#   (\w+)   group 1: the node id (letters, digits, underscore)
#   [^}]*   the rest of the path, up to the closing braces (not captured)
#   \}\}    literal "}}"
PLACEHOLDER_RE = re.compile(r"\{\{\s*(\w+)[^}]*\}\}")


def find_placeholder_ids(text: str) -> list[str]:
    """Return the node id of every {{id...}} placeholder in text, in order."""
    return PLACEHOLDER_RE.findall(text)



def check_unique_ids(wf: Workflow) -> list[str]:
    """Check if all node and edge IDs are unique."""
    nodes = wf.nodes
    edges = wf.edges
    node_ids = [node.id for node in nodes]
    edge_ids = [edge.id for edge in edges]
    errors = []
    for (label, ids) in [("node", node_ids), ("edge", edge_ids)]:
        if len(ids) != len(set(ids)):
            duplicates = set([item for item in ids if ids.count(item) > 1])
            for dup in duplicates:
                errors.append(f"duplicate {label} id: {dup}")
    return errors



def check_edge_endpoints(wf: Workflow) -> list[str]:
    """Check if all edge endpoints exist in the node IDs."""
    nodes = wf.nodes
    edges = wf.edges
    node_ids = [node.id for node in nodes]
    errors = []
    ids = set(node_ids)
    for edge in edges:
        if edge.source not in ids:
            errors.append(f"edge {edge.id} source id: {edge.source} not found")
        if edge.target not in ids:
            errors.append(f"edge {edge.id} target id: {edge.target} not found")
    return errors


def check_root_trigger(wf: Workflow) -> list[str]:
    """Check the root trigger node in the workflow."""
    nodes = wf.nodes
    edges = wf.edges
    triggers = [node for node in nodes if node.type == "schedule_trigger" ]
    errors = []
    if len(triggers) == 0:
        errors.append("workflow must have exactly one root trigger node, found none")
    elif len(triggers) != 1 :
        errors.append(f"workflow must have exactly one root trigger node, found ids: {[trigger.id for trigger in triggers]}")
    elif any(edge.target == triggers[0].id for edge in edges):
        errors.append(f"root trigger node {triggers[0].id} cannot have incoming edges")
    return errors


def check_source_handles(wf: Workflow) -> list[str]:
    """Check the source handle cases for all nodes in the workflow."""
    nodes = wf.nodes
    edges = wf.edges
    errors = []
    node_dict = {node.id: node for node in nodes}
    for edge in edges:
        src = node_dict.get(edge.source)
        if src is None:
            continue
        if src.type == "condition":
            if edge.source_handle not in ["true", "false"]:
                errors.append(f"edge {edge.id} source handle: {edge.source_handle} must be 'true' or 'false' for condition node {src.id}")
        elif edge.source_handle is not None:
                errors.append(f"edge {edge.id} source handle: {edge.source_handle} must be None for non-condition node {src.id}")
    return errors


def build_children(wf: Workflow) -> dict[str, list[str]]:
    """Build a dictionary of children for each node in the workflow."""
    children = {node.id: [] for node in wf.nodes}
    for edge in wf.edges:
        if edge.source not in children or edge.target not in children:
            continue
        children[edge.source].append(edge.target)
    return children


def topological_order(wf: Workflow) -> tuple[list[str], list[str]]:
    """Order nodes with Kahn's algorithm.

    Returns (order, stuck): the nodes in a valid run order, and the nodes that
    could never be ordered 
    """
    children = build_children(wf)
    in_degree = {node_id: 0 for node_id in children}
    for targets in children.values():
        for target in targets:
            in_degree[target] += 1
    queue = deque([node_id for node_id, degree in in_degree.items() if degree == 0])
    order = []
    while queue:
        node_id = queue.popleft()
        order.append(node_id)
        for child in children[node_id]:
            in_degree[child] -= 1
            if in_degree[child] == 0:
                queue.append(child)
    stuck = [node_id for node_id, degree in in_degree.items() if degree > 0]
    return order, stuck


def check_cycles(wf: Workflow) -> list[str]:
    """Check for cycles in the workflow."""
    errors = []
    _, stuck = topological_order(wf)
    if stuck:
        errors.append("cycle involves: " + ", ".join(stuck))
    return errors


def check_unreachable_nodes(wf: Workflow) -> list[str]:
    """Check for unreachable nodes in the workflow."""
    nodes = wf.nodes
    node_ids = [node.id for node in nodes]
    children = build_children(wf)
    triggers = [node for node in nodes if node.type == "schedule_trigger"]
    if len(triggers) != 1:
        return []  
    reachable = set()
    queue = deque([triggers[0].id])
    while queue:
        node_id = queue.popleft()
        if node_id in reachable:
            continue
        reachable.add(node_id)
        for child in children[node_id]:
            queue.append(child)
    errors = []
    for node_id in node_ids:
        if node_id not in reachable:
            errors.append(f"unreachable node: {node_id}")
    return errors


def strings_in(value) -> Iterator[str]:
    """Yield every string found anywhere inside a value (dicts and lists nest)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings_in(item)


def build_parents(wf: Workflow) -> dict[str, list[str]]:
    """Reverse of build_children: for each node, the nodes with an edge into it."""
    parents = {node.id: [] for node in wf.nodes}
    for node_id, targets in build_children(wf).items():
        for target in targets:
            parents[target].append(node_id)
    return parents


def ancestors_of(node_id: str, parents: dict[str, list[str]]) -> set[str]:
    """All nodes that can reach node_id."""
    seen: set[str] = set()
    stack = list(parents.get(node_id, []))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(parents.get(current, []))
    return seen


BUILTIN_REFS = {"trigger"}


def check_placeholder_ancestry(wf: Workflow) -> list[str]:
    """Every {{id...}} in a node's config must name an ancestor of that node."""
    parents = build_parents(wf)
    errors = []
    for node in wf.nodes:
        ancestors = ancestors_of(node.id, parents)
        refs = []
        for text in strings_in(node.config.model_dump()):
            refs += find_placeholder_ids(text)
        for ref in dict.fromkeys(refs):  
            if ref in BUILTIN_REFS:
                continue
            if ref == node.id:
                errors.append(f"node {node.id}: placeholder refers to itself")
            elif ref not in parents:
                errors.append(f"node {node.id}: placeholder refers to unknown node {ref}")
            elif ref not in ancestors:
                errors.append(f"node {node.id}: placeholder {ref} is not an ancestor")
    return errors


def validate_workflow(wf: Workflow) -> list[str]:
    """Run every check and return all errors (empty list means valid)."""
    errors = []
    for check in CHECKS:
        errors += check(wf)
    return errors


CHECKS = [
    check_unique_ids,
    check_edge_endpoints,
    check_root_trigger,
    check_source_handles,
    check_cycles,
    check_unreachable_nodes,
    check_placeholder_ancestry,
]