"""The design layer: turn a request into a reply, your way.

Call the blocks in any order, directly in code or through one or several
agents that use the tools. Write your choice in backend/DESIGN.md.

Spec
----
async discover(request, deps) -> DiscoveryResponse
    request: DiscoveryRequest (schemas.py): query, profile, constraints,
             request_id, constraint_resolution.
    deps:    AppDependencies: settings, repository, tracer, now (the fixed
             today), extras (yours).
    Reply with exactly one status (schemas.DiscoveryResponse enforces it):
    - ok:         1 to 3 recommendations, each validated (validation.py).
    - no_match:   nothing fits; say why in `message`.
    - needs_info: the query and the form conflict, or a required profile field
                  is missing; list them in `missing_fields`, set
                  constraint_conflict when it is a conflict.
    - error:      raise an error from infrastructure/errors.py instead; the
                  server builds the reply.
    Echo request.request_id. Finish within settings.workflow_timeout_seconds
    (raise WorkflowTimeoutError otherwise). Use deps.now for "today".

application_is_ready(deps) -> bool
    True when your design can answer: for example, the model key is set and
    the repository is ready. The server's /ready check calls it.

Check: the 24 cases in evals/ (python -m evals.run_eval) and
checks/test_workflow_contract.py.
"""
from __future__ import annotations

from .infrastructure.dependencies import AppDependencies
from .schemas import DiscoveryRequest, DiscoveryResponse


async def discover(request: DiscoveryRequest, deps: AppDependencies) -> DiscoveryResponse:
    raise NotImplementedError("discover")


def application_is_ready(deps: AppDependencies) -> bool:
    return False
