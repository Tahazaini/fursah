**English** | [العربية](audit_template.ar.md)

# Evaluability audit: team Tahazaini

Design (no agent, one agent or several) and framework or SDK used: **no agent** — a fixed pipeline in plain Python (FastAPI). One model call through our own `ModelClient` (plain HTTP to OpenRouter, no SDK), so `FURSAH_PHOENIX_INSTRUMENT=none` and every span is ours (see `backend/DESIGN.md`).

| Component | Output | Kind of check | Missing signal |
|---|---|---|---|
| `data/extraction.py` · `extract_announcement` (offline) | `Announcement.facts`: `{name: Fact(value, quote)}`, `warnings` | **Deterministic**: each fact equals the label in `data/samples/labelled_announcements.jsonl`, and every `quote` is a substring of the text (`checks/test_extraction.py`) | No held-out split: the 30 labelled rows were also used while writing the rules, so 114/114 overstates accuracy on unseen wording |
| `data/grouping.py` · `group_announcements` (offline) | `Opportunity`: `opportunity_id`, `source_ids`, `facts`, `conflicts`, `conflict_values` | **Deterministic**: same/different pairs and settled values from `grouping_pairs.jsonl` | Why two posts were merged (the organizer+title+type key) is not stored with the opportunity |
| `data/prepare.py` + `repository.py` · `get_details` | `data/prepared/opportunities.json`; `OpportunityDetailsResponse` | **Deterministic**: 1,000 sources accounted for, text unchanged, two runs identical; details equal the settled facts (`checks/`, CI re-runs `prepare` and diffs the store) | — |
| `understanding/request_reading.py` · `read_request` + `llm/client.py` · `complete` | `SearchFilters`: `topic`, `cities`, `opportunity_types`, `delivery_modes`, `max_budget_sar`, `available_from/to`, `conflicts`, `readable` | **Deterministic** for what the form sets (every form value must reach the filters, conflicts flagged); **Verifiable** for what is read from free text (needs a labelled reading per query) | Before 2.2: the raw model answer, tokens and the filters as values (the JSONL trace had only an outcome). Now on `llm.complete` and `understanding.read_request` (`filters.*`) |
| `rules/availability.py` · `availability` (inside `find_candidates`) | `Availability(state, reason)` | **Verifiable**: no source labelled `deadline_passed / activity_ended / status_* / not_yet_open` reaches ranking | Which opportunities the rule dropped, and why: now `rules.availability` (`kept_count`, `dropped_by_state`) |
| `rules/constraints.py` · `check_constraints` | `ConstraintResult(verdict, reasons, unknowns, missing_profile_fields)` | **Verifiable**: no source labelled `location_not_preferred / over_budget / … / skill_missing` reaches ranking | How many each rule failed, how many stayed `unknown`: now `rules.constraints` |
| `search/retrieval.py` · `search` | ranked `Candidate`s with `score` | **Verifiable**: recall@10 (an acceptable source is among the candidates) and precision (every candidate is on topic) against the labelled lists | Candidate IDs, scores and the words ignored: now `search.rank` (`candidate_source_ids`, `scores`, `ignored_words`) |
| `workflow.choose` | up to 3 `Candidate`s | **Verifiable**: share of graded recommendations that are acceptable (uncertain-only ones are not graded) | Which candidates were removed because a user limit could not be confirmed (unknown fee): now `workflow.choose` (`blocked_source_ids`, `blocked_reasons`) |
| `workflow.build_recommendation` | `Recommendation`: `reason`, `caveats`, `eligibility_status`, `next_action` | **Deterministic** for the flags: a recommendation whose availability is genuinely unknown has `eligibility_status = uncertain` and a caveat. **Subjective** for the wording of `reason`/`caveats` (LLM judge) | Whether the user understood the caveat and acted on it |
| `validation.py` · `validate_recommendations` | the same list, or `EvidenceValidationError` | **Deterministic**: `checks/test_validation.py`; in a run, the span outcome is `valid` | The rejection reason was only in the server log: now `rejection` on `validation.validate_recommendations` |
| `workflow.explain_no_match` | `message` of a `no_match` | **Deterministic**: names the searched topic and gives counted reasons (or says nothing was found on the topic) | — |
| `POST /api/v1/discover` | `status`, `recommendations[].source_ids`, `missing_fields` | **Deterministic**: `e2e.status`, `e2e.source_evidence`, and `missing_fields` for our `needs_info` cases | Whether the user applied, and whether the opportunity was really open |

**Subjective rows:** for each, what would an LLM judge need to see to grade it?

- Wording of `reason` and `caveats` (`judge_reason` in `evals/graders.py`): the user's query and form, the recommendation as returned, and the candidate's settled facts with their quotes and conflicts (the `output.value` of `tool.search_opportunities`). Rubric: 1 = true to the evidence, says why it fits, names every uncertainty; 0.5 = true but vague or a caveat missing; 0 = says anything the evidence does not support.

**One label we changed after review, and why:**

- `explain_no_match` was first labelled *subjective* ("is the explanation helpful?"). It became *deterministic*: the message must name the topic that was searched and give counted reasons (or say that nothing on the topic exists). Those are the two things a user needs, and code can check both. The same review made `read_request` deterministic for the form-set fields instead of verifiable.
