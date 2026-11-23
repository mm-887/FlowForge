from app.schemas import Workflow
from app.validator import topological_order


async def fake_handler(config, context, runtime):
    """Placeholder handler: succeeds with a fixed output, follows every edge."""
    return {"ok": True}, None


async def fake_condition(config, context, runtime):
    """Placeholder condition: always answers "true"."""
    return {"result": True}, "true"


HANDLERS = {
    "schedule_trigger": fake_handler,
    "http_request": fake_handler,
    "condition": fake_condition,
    "send_message": fake_handler,
}


async def run_workflow(
    wf: Workflow, handlers: dict | None = None
) -> tuple[dict[str, str], dict]:
    """Run a workflow node by node. Returns (status, context).

    status:  node_id -> "success" | "skipped"
    context: "trigger" plus node_id -> that node's output
    handlers: optional override of HANDLERS (tests use this to force a branch)
    """
    handlers = HANDLERS if handlers is None else handlers
    order, stuck = topological_order(wf)
    node_by_id = {node.id: node for node in wf.nodes}

    # Group edges by their source once, so each node can find its outgoing edges.
    outgoing = {node.id: [] for node in wf.nodes}
    for edge in wf.edges:
        if edge.source in outgoing:
            outgoing[edge.source].append(edge)

    # The root trigger always runs; every other node must be reached by a followed edge.
    root_id = next(node.id for node in wf.nodes if node.type == "schedule_trigger")
    activated = {root_id}

    context = {"trigger": {}}
    status = {}

    for node_id in order:
        if node_id not in activated:
            status[node_id] = "skipped"
            continue

        node = node_by_id[node_id]
        handler = handlers[node.type]
        output, handle = await handler(node.config, context, None)
        context[node_id] = output
        status[node_id] = "success"

        # Follow an edge if it is unconditional (None) or matches the chosen handle.
        for edge in outgoing[node_id]:
            if edge.source_handle is None or edge.source_handle == handle:
                activated.add(edge.target)

    return status, context
