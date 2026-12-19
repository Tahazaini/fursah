# Design

**English** | [العربية](DESIGN.ar.md)

## Shape

**No agent.** A fixed pipeline in code decides every step. The model is called **once**, to read the Arabic request into filters. Everything after that is a rule with its own check: availability, constraints, ranking, choosing, wording and validation.

Why: the dataset is small (900 opportunities) and every decision in the eval is a rule of meaning (an unknown fee is not free, a date-only deadline is open all day, a conflict is uncertain). Rules give the same answer every time, cost nothing, and can be tested one by one. An agent would add cost, latency and a new way to fail without improving any of those decisions.

## Steps

```text
request ─► read_request (model, 1 call) ─► SearchFilters
             │ query and form disagree ──────────────► needs_info (constraint_conflict)
             │ no searchable topic ──────────────────► needs_info (query)
             ▼
         find_candidates (tools.py)
             availability ─► drop closed/full/cancelled/passed/ended/not open yet
             check_constraints ─► drop "fails", keep "fits" and "unknown"
             search (retrieval.py) ─► top 10 by topic coverage
             ▼
         choose (workflow.py)
             drop candidates whose unknowns include a limit the user set
             keep matches within 80% of the best score
             order: effectively open ─► has a deadline ─► deadline not today ─► fits ─► score
             take 3 ─► none left ───────────────────► no_match + the reasons, counted
             ▼
         build_recommendation ─► reason, caveats, next_action, source_ids
             ▼
         validate_recommendations ─► ok (1-3 recommendations)
```

| Step | Block | Input | Output |
|---|---|---|---|
| Read | `understanding/request_reading.py` + `llm/client.py` | query, profile, form | `SearchFilters`, with `conflicts` and `readable` |
| Find | `tools.find_candidates` | filters, profile, `deps.now` | ranked `Candidate`s |
| Choose | `workflow.choose` | candidates | up to 3 |
| Build | `workflow.build_recommendation` | candidate | `Recommendation` in Arabic |
| Check | `validation.py` | recommendations, candidates | the same list, or `EvidenceValidationError` |

Offline, before the server: `extraction.py` (rules, exact quotes) ─► `grouping.py` (same organizer + title + type) ─► `prepare.py` writes `data/prepared/opportunities.json`.

## Tools

No agent calls tools. The workflow calls the same functions directly: `find_candidates` (the dict version is `search_opportunities`), and the recommendation is built from the candidate's settled facts. `get_opportunity_details` and `check_deadline` are kept for an agent or a grader; both refuse an ID outside the request's candidates or the store.

## Where it stops

- There is no loop: one pass, one model call.
- Time limit: the whole search runs under `asyncio.wait_for(settings.workflow_timeout_seconds)` → `WorkflowTimeoutError`. One model call is limited by `model_timeout_seconds` → `ModelTimeoutError`.
- The model fails: 401 → `ModelKeyRejectedError` (no retry); 429 → `ModelRateLimitedError`; 5xx or network → two retries, then `ModelExecutionError`.
- The model answers badly: the answer is checked against the schema in the client, and again in `read_request` (types, dates, cities from `profile-options.json`) → `InvalidModelOutputError`. Unchecked output is never used.
- A recommendation the data does not support is never repaired: `validate_recommendations` raises and the server answers with an error code.

## What I trace

One trace line (`deps.tracer`) and one Phoenix span (`start_span`) per step, with `outcome`, `elapsed_ms` and `evidence_ids`:

| Span | Attributes |
|---|---|
| `understanding.read_request` | `input.value` (the query), `output.value`, `filters.*` (cities, types, modes, budget, dates, conflicts) |
| `llm.complete` (LLM) | `llm.model_name`, messages, answer, `llm.token_count.prompt/completion/total`, `llm.attempts` |
| `tool.search_opportunities` (TOOL) | `tool.name`, `input.value` (arguments), `output.value` (each candidate: availability, verdict, unknowns, score) |
| `rules.availability` | `kept_count`, `dropped_by_state` |
| `rules.constraints` | `kept_count`, `failed_count`, `unknown_count` |
| `search.rank` | `candidate_source_ids`, `scores`, `ignored_words`, `availability_states`, `constraint_verdicts` |
| `workflow.choose` | `chosen_ids`, `blocked_source_ids`, `blocked_reasons` |
| `validation.validate_recommendations` | `recommendation_ids`, `eligibility`, `caveat_counts`, `rejection` |
| `workflow.explain_no_match` | `output.value` (the message) |

The graders in `evals/graders.py` read these attributes (Day 4: `day4/RESULTS.md`).

A wrong answer can be followed from the trace: what the model read, which candidates the rules kept and why, which ones were chosen.
