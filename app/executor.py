
from app.handlers import run_agent, run_condition, run_http_request, run_send_message, run_schedule_trigger
from app.schemas import Workflow
from app.validator import topological_order
from dataclasses import dataclass, field
from app.resolver import resolve
import asyncio


@dataclass
class RunResult:
    status: dict = field(default_factory=dict) 
    context: dict = field(default_factory=dict)
    errors: dict = field(default_factory=dict)
    attempts: dict = field(default_factory=dict)  # node_id -> attempt count




HANDLERS = {
    "schedule_trigger": run_schedule_trigger,
    "http_request": run_http_request,
    "condition": run_condition,
    "send_message": run_send_message,
    "agent": run_agent,
}





async def run_workflow(
    wf: Workflow, handlers: dict | None = None, sleep=asyncio.sleep, runtime=None, recorder = None
) -> RunResult:
    """Run a workflow node by node and return a RunResult.

    status:   node_id -> "success" | "skipped" | "failed" | "cancelled"
    context:  "trigger" plus node_id -> output of every node that ran
    errors:   node_id -> message, for failed nodes only
    attempts: node_id -> handler calls made (nodes whose handler ran)
    """
    handlers = HANDLERS if handlers is None else handlers
    order, _ = topological_order(wf)
    node_by_id = {node.id: node for node in wf.nodes}
    aborted = False

    # Group edges by their source once, so each node can find its outgoing edges.
    outgoing = {node.id: [] for node in wf.nodes}
    for edge in wf.edges:
        if edge.source in outgoing:
            outgoing[edge.source].append(edge)

    # The root trigger always runs; every other node must be reached by a followed edge.
    root_id = next(node.id for node in wf.nodes if node.type == "schedule_trigger")
    activated = {root_id}

    result = RunResult(context={"trigger": {}})

    
    def finish(node_id, config=None, output=None):
        """ Record the result of a node execution """
        if recorder is not None:
            recorder.step_finished(node_id, result.status[node_id], config, output, result.errors.get(node_id), result.attempts.get(node_id, 0))

    for node_id in order:
        if aborted:
            result.status[node_id] = "cancelled"
            finish(node_id)
            continue
        if node_id not in activated:
            result.status[node_id] = "skipped"
            finish(node_id)
            continue

        node = node_by_id[node_id]
        handler = handlers[node.type]
        if recorder is not None:
            recorder.step_started(node_id)

        # Resolve placeholders ONCE, before any attempt. A missing value will not appear on a second try, so a ResolveError is never retried.
        try:
            config = resolve(node.config.model_dump(), result.context)
        except Exception as e:
            result.errors[node_id] = str(e)
            result.status[node_id] = "failed"
            aborted = True
            finish(node_id)
            continue

        # Only nodes with a "retry" block (HTTP) retry; the rest get one attempt.
        policy = config.get("retry")
        max_attempts = policy["max_attempts"] if policy else 1

        failed = False
        attempt = 0
        while True:
            attempt += 1
            result.attempts[node_id] = attempt
            try:
                output, handle = await handler(config, result.context, runtime)
                break
            except Exception as e:
                if attempt >= max_attempts:
                    result.errors[node_id] = str(e)
                    result.status[node_id] = "failed"
                    aborted = True
                    failed = True
                    break
                await sleep(policy["delay_sec"] * 2 ** (attempt - 1))
        if failed:
            finish(node_id, config)
            continue

        result.context[node_id] = output
        result.status[node_id] = "success"
        finish(node_id, config, output)
        # Follow an edge if it is unconditional (None) or matches the chosen handle.
        for edge in outgoing[node_id]:
            if edge.source_handle is None or edge.source_handle == handle:
                activated.add(edge.target)
    
    return result



