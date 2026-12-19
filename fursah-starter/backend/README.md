![SAAI — تعلم الذكاء الاصطناعي بالتطبيق](https://i.imgur.com/YHRhgqv.png)

**English** | [العربية](README.ar.md)

# Backend — connect your implementation

**Previous:** [Data](../data/README.md) · **Overview:** [Main guide](../README.md) · **Next:** [Frontend](../frontend/README.md)

The FastAPI backend answers search and details requests from the prepared announcements. This guide starts it, shows what each endpoint returns, and names the module behind each step so you can change or replace it.

## Start the backend

Use Python 3.11+ from `fursah-starter/backend/`:

First check that `python3` is version 3.11 or newer. If it is older, select a suitable interpreter such as `python3.12` and use it to create the environment. On Windows, use `py -3.12 --version` then `py -3.12 -m venv .venv` if that version is installed.

```bash
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python -m uvicorn app.main:app --reload --port 8000
```

The server is ready when the terminal prints:

```text
INFO:     Application startup complete.
```

On Windows use `py -m venv .venv`, `.venv\Scripts\Activate.ps1`, and `Copy-Item .env.example .env`. Copy the environment template only if `.env` does not already exist. Open [API docs](http://localhost:8000/docs).

`requirements.txt` is enough to run the API. The backend starts without an API key: opportunity details work, and a search returns `FURSAH_MODEL_NOT_CONFIGURED` until you set `OPENROUTER_API_KEY` in `.env` and restart. The tests need no key, because they replace the model with a fake. No provider connection is made during startup.

### Run the tests

The tests, the evals and the code checks need the packages in `requirements-dev.txt`. Stop the server or open a second terminal with the environment active, then run from `fursah-starter/backend/`:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

No test fails. The last line counts the passed tests, then `1 skipped` and `2 xfailed`, and the time, which differs per machine. The skipped entry is the test file for the notebook helpers, which runs only when pandas is installed. The two xfailed entries record a known gap on purpose: a word that ends in ه and the same word ending in ة are not yet read as one spelling. A warning line, if any, is a deprecation notice from a library and does not affect the result.

## What should happen after setup?

| Request | Result with the supplied settings |
|---|---|
| `GET /health` | 200: the API process is running. |
| `GET /ready` | 200 when the prepared snapshot loads and an API key and a model name are set. Otherwise 503, and `details` names the failed check. |
| `POST /api/v1/discover` with a key | 200 with `status` `ok`, `no_match` or `needs_info`. |
| `POST /api/v1/discover` without a key | 503 with `FURSAH_MODEL_NOT_CONFIGURED`. |
| `GET /api/v1/opportunities/{id}` | 200 for an ID that a search returned. 404 with `FURSAH_OPPORTUNITY_NOT_FOUND` for any other ID. |
| Invalid discovery request | 422 with `FURSAH_REQUEST_VALIDATION_ERROR`. |

Check readiness from a second terminal:

```bash
curl -s http://localhost:8000/ready
```

```json
{"status":"ready","checks":{"storage":true,"application":true},"details":{}}
```

## What is fixed?

`app/schemas.py` defines the public request/response models used by the frontend. `main.py` provides the HTTP routes and error answers. Keep endpoint URLs, response meanings and types compatible. Everything behind that contract is one implementation that you may change:

| Module | Input and responsibility | Output |
|---|---|---|
| `prepare/` | The raw CSV; extracts the facts of each announcement with the quote that supports each one | `data/prepared/opportunities.json` |
| `data.py` | The prepared snapshot; groups the announcements published by the evaluation time into opportunities | Opportunity records, or public details for one ID |
| `reading.py` | The request prompt, JSON schema and quote grounding | A structured reading of the request (with matched catalog title IDs) |
| `interpretation.py` | The reading, the saved profile and the constraints | Resolved search criteria, or a conflict or question to ask about |
| `search.py` | The snapshot, availability instant, resolved criteria and matched title IDs | Cached available title catalog and deterministically filtered candidates (optional `bm25.py` and `embeddings.py` helpers also remain available) |
| `agent.py`, `tools.py` | The request, saved interests and numbered available title catalog | One-call reading and catalog title matching, with an optional tool loop over eligible catalog entries (`Shortlist`) |
| `cards.py` | The eligible matched opportunities and their quoted evidence | Recommendations whose quotes were verified, as an `ok`, `no_match` or `needs_info` response |
| `llm.py` | A model request | The model's reply, after one retry |
| `workflow.py:discover` | Public request and dependencies | `DiscoveryResponse` |
| `../data/data_exploration_and_preparation.ipynb` | Raw announcements | A guided lesson; the backend does not read its output |

You may combine, split, rename or replace these modules. This is one design, **not a mandatory pipeline**. Reconnect the routes in `main.py` if your entry points move. Do not return a recommendation that no source supports.

## First working integration

The backend in this folder already connects every step below. To build your own implementation, replace one step at a time and keep a search working after each change:

1. Finish the notebook sample and extend its source observations with the application facts you need.
2. Read your chosen storage in `data.py`. The details route returns `OpportunityDetailsResponse` for a real record, and a 404 when the ID is absent.
3. Try that ID through `/docs`. Use actual source evidence in every response.
4. Connect `discover(request, deps)` to your retrieval and decision logic. An LLM does not automatically gain access to your dataset: your code must supply retrieved evidence or tools that access it.
5. Map the result to `DiscoveryResponse`, then try the same request through the frontend. Make readiness reflect the components you have implemented.

Your internal records do not need to look like the response JSON. The repository/workflow boundary is where you adapt them. You may choose ordinary retrieval followed by model selection, an agent with tools, or another design.

### Constraints and evidence: two examples

- Saved city is Riyadh; the query says “Jeddah this time.” After resolving that request, pass the **same resolved constraints to filtering and ranking**. Preserve the saved preferences. An unresolved city disagreement should return `needs_info` with `constraint_conflict: true` and `constraints.location_preference`.
- A source says “Python knowledge required.” Keep that requirement visible; do not add an age or study-year condition. Ask for missing skills only when needed for the decision. Request a skill level only if a sourced requirement actually needs it. Unsupported eligibility remains uncertain.

## Storage and readiness

The backend reads `data/prepared/opportunities.json`, a snapshot of all 1,000 announcements that is committed to the repository. The snapshot records a fingerprint of the raw CSV. If the raw CSV changes, the snapshot no longer matches, `/ready` reports `storage: false` and searches return `FURSAH_DATA_ERROR` until you rebuild it:

```bash
python -m prepare
```

```text
Prepared 1000 source records.
```

The command reads the raw CSV, needs no API key and makes no model call.

The default one-call search builds a cached catalog of available titles from the prepared snapshot and does not embed queries at search time. The repository also includes `data/prepared/embeddings.npz` (one vector per announcement) and `embeddings.py`/`bm25.py` for students who choose embedding or hybrid retrieval. If you use embeddings after changing the announcements or `FURSAH_EMBEDDING_MODEL`, rebuild the vectors file (it embeds every announcement and needs an API key):

```bash
python -m prepare --embed
```

Two hooks decide readiness:

- `repository.is_ready()`: the snapshot loads, matches the raw CSV and every stored quote is found in its source text.
- `llm.setup_problem(settings)`: an API key and a model name are set.

`/ready` returns 200 only when both return `True`; otherwise it returns 503 with a safe explanation. Readiness is operational, not proof that your recommendations are correct. If you replace a hook, keep its check real and bounded, and make no billable model call on a readiness request.

### Startup and cleanup

The model client in `llm.py` is one reusable asynchronous HTTP client: it opens on the first model call and closes during shutdown. If you add stores or clients, open them in the same lifespan and handle requests within the lifecycle those resources support. Avoid unnecessary connections for every step, and do not use closed resources.

## Configuration and model initialization

`.env.example` lists every setting with a comment, and the backend reads `.env` at startup. Restart after changing it. Never put credentials in frontend code, source records or logs.

### How a search request is read

The app sends each search request, saved interests and the numbered catalog of available titles to one model, named in `FURSAH_MODEL_NAME`. In one call, the model returns a structured reading (opportunity types, cities, dates, fees and modes) together with matching catalog title numbers, or calls a tool first if it needs more details on an eligible catalog entry. Deterministic code then checks constraints, eligibility and source evidence before returning cards.

The reading has the same shape as the saved constraints, so merging the two is one rule per field. What the search cannot filter on, such as a refused city or period, paid-only opportunities, a stipend, or an approximate or non-SAR budget, is asked about with a clarifying question instead of being guessed.

`.env.example` uses `thinkingmachines/inkling-2-small` with `FURSAH_REASONING_EFFORT=low`. Light reasoning reads Saudi dialect, negation and date ranges better. Any OpenRouter model that supports JSON Schema output works. If a model call fails, the app tries the same model once more.

To use the model, set your key in `.env` and restart. Each search makes one model call (plus any tool turns), and with the model in `.env.example` it costs money:

```dotenv
OPENROUTER_API_KEY=your-key
```

### Evaluate

Run every command from `fursah-starter/backend/` after installing `requirements-dev.txt`. **Each eval calls the live model: it needs `OPENROUTER_API_KEY` in `.env` and costs money with a paid model.**

Grade the 24 course cases: live, about one model call per case.

```bash
python -m evals.run_eval --label baseline
```

```text
24 cases: 24 PASS
Results: evals/results/20261208-124338-baseline.jsonl   Traces: Phoenix project 'fursah-eval', run 'baseline'
```

The file name starts with the time of your run. The command exits with status 0, and with status 1 while any case fails.

Check the 76 generalization cases: live, about 76 model calls.

```bash
python -m evals.run_generalization_eval
```

The summary includes these lines:

```text
  OVERALL           : 54/76 ( 71.1%)
  False accepts     : 0/27 (0.0%)
```

The command exits with status 0, and with status 1 when any case fails. No case may answer `no_match` in place of a match.

To evaluate your own cases, create `evals/team_cases.jsonl` with one case per line, in the format of `evals/dev_cases.jsonl` and with the same `evaluation_time`. Then run them:

```bash
python -m evals.run_eval --cases evals/team_cases.jsonl
```

A live model does not answer the same way twice. Run each case three times and see how many pass every time (pass^3). This is about 72 model calls:

```bash
python -m evals.run_eval --repeats 3
```

Measure how well the model reads requests, field by field: about 48 model calls:

```bash
python -m evals.run_reading_eval
```

A case may carry `profile.interests`. The eval sends them to the model, as a real search would, and `interest_terms_contains` grades how the model rewrote them.

`FURSAH_DATA_DIR` locates the raw CSV, the prepared snapshot and the profile options, relative to `fursah-starter/`. `FURSAH_ALLOWED_ORIGINS` controls frontend origins. `FURSAH_MODEL_TIMEOUT_SECONDS` limits one model call, `FURSAH_WORKFLOW_TIMEOUT_SECONDS` limits a whole search, and `FURSAH_MAX_WORKFLOW_STEPS` limits how many times the model may ask for more details before it must decide.

## Evaluation-time policy

`FURSAH_EVALUATION_TIME` is the instant every search treats as "now". For this classroom, the organizer selected **18 October 2026**, and `.env.example` sets noon in Asia/Riyadh:

```dotenv
FURSAH_EVALUATION_TIME=2026-10-18T12:00:00+03:00
```

Keep this value: the course cases are labelled at that date. You may leave it blank to use the actual request time. Restart after changing settings. The route captures one `deps.evaluation_time` per discovery request; reuse that value across your tools and decisions. Naive dates/times without an offset are rejected. Dataset timestamps stay unchanged. Only compare exact deadlines when the source supplies sufficient date/time/timezone information; reaching the exact cutoff means expired. By classroom policy a date-only deadline counts as passed from the next calendar day in Riyadh time; the deadline day itself stays uncertain, as does a missing date. Other incomplete facts remain uncertain.

See the [data exercise](../data/README.md) for expired deadlines and uncertain cases. Keep source dates unchanged.

## Public contract examples

Every response below was returned by this backend with the supplied settings. Full defaults and required fields are shown in `/docs` and `app/schemas.py`.

**Discovery request:** `POST /api/v1/discover`

```json
{"request_id":"example-1","query":"فرص صحية في أبها أو عن بعد","profile":{"interests":[],"skills":null},"constraints":{}}
```

Send it from a second terminal:

```bash
curl -s -X POST http://localhost:8000/api/v1/discover -H "Content-Type: application/json" -d '{"request_id":"example-1","query":"فرص صحية في أبها أو عن بعد","profile":{"interests":[],"skills":null},"constraints":{}}'
```

**HTTP 200 result.** The real response holds three recommendations; the first is shown:

```json
{"request_id":"example-1","status":"ok","message":"هذه الفرص الأقرب إلى طلبك وفق البيانات المتاحة.","recommendations":[{"evidence_version":"a53159d8b4465ba5054db44c","opportunity_id":"opp-d43197448a19fe0d8f62","title":"تصميم رسائل صحية مفهومة من الفكرة إلى التطبيق","opportunity_type":"workshop","location":null,"delivery_mode":"online","deadline":null,"application_status":"open","eligibility_status":"uncertain","reason":"التسجيل مفتوح وفق الإعلان المتاح. يمكنك المشاركة عن بُعد من مدينتك.","caveats":["شروط الأهلية غير محددة بالكامل في المصادر.","الرسوم غير معلنة."],"source_ids":["SRC-0431"],"relevance_score":null,"next_action":"راجع التفاصيل وشروط الجهة قبل التقديم."}],"missing_fields":[],"error_code":null,"interpreted_filters":["المدن المفضلة: أبها","طريقة المشاركة: عن بعد, حضوري, هجين","في المدينة أو عن بعد: نعم"],"missing_explanations":[],"constraint_conflict":false}
```

**HTTP 200 with no supported match.** The request is the same with the query `ورشة في تحليل البيانات بالرياض`:

```json
{"request_id":"example-2","status":"no_match","message":"لا توجد فرصة يمكن التوصية بها وفق القيود والمصادر المتاحة في وقت البحث.","recommendations":[],"missing_fields":[],"error_code":null,"interpreted_filters":["المدن المفضلة: الرياض","نوع الفرصة: ورشة"],"missing_explanations":[],"constraint_conflict":false}
```

**HTTP 200 missing-information response.** The request is the first one with `"constraints":{"location_preference":["جدة"]}`, so the saved city disagrees with the city in the query:

```json
{"request_id":"example-4","status":"needs_info","message":"توجد قيود متعارضة في طلبك والقيود المحفوظة. المدينة المذكورة في الطلب تختلف عن المدن المحفوظة.","recommendations":[],"missing_fields":["constraints.location_preference"],"error_code":null,"interpreted_filters":["المدن المفضلة: أبها","طريقة المشاركة: عن بعد, حضوري, هجين","في المدينة أو عن بعد: نعم"],"missing_explanations":["المدينة المذكورة في الطلب تختلف عن المدن المحفوظة.","حدد القيود التي تريد استخدامها لهذا الطلب."],"constraint_conflict":true}
```

`needs_info` is appropriate when an answer from the user can resolve a relevant missing fact; it is not a substitute for provider failures or every unknown source fact.

**Details request:** `GET /api/v1/opportunities/opp-d43197448a19fe0d8f62` (no body). The ID comes from the first recommendation above.

```bash
curl -s http://localhost:8000/api/v1/opportunities/opp-d43197448a19fe0d8f62
```

**HTTP 200 details:**

```json
{"evidence_version":"a53159d8b4465ba5054db44c","opportunity_id":"opp-d43197448a19fe0d8f62","canonical_id":"opp-d43197448a19fe0d8f62","title":"تصميم رسائل صحية مفهومة من الفكرة إلى التطبيق","opportunity_type":"workshop","description":"SRC-0431 · مبادرة المرسى\nمبادرة المرسى\nتصميم رسائل صحية مفهومة من الفكرة إلى التطبيق\nيسر مبادرة المرسى الإعلان عن ورشة عمل بعنوان «تصميم رسائل صحية مفهومة من الفكرة إلى التطبيق».\nتُستقبل الطلبات الآن.\nالمشاركة عن بعد بالكامل عبر قاعة إلكترونية.\nنرحب بالدارسين والعاملين الراغبين في توسيع معارفهم.\nهذا نشاط ليوم واحد بتاريخ 2 ديسمبر 2026.\nلم تُحدد رسوم المشاركة.\nيركز المحتوى على صياغة رسائل توعية بلغة مبسطة مع وقت للأسئلة وتبادل الملاحظات.\nللمعلومات: https://fursah-665.example/info","location":null,"delivery_mode":"online","start_date":"2026-12-02","end_date":"2026-12-02","remote_participation_allowed":true,"physical_attendance_required":null,"duration":1,"session_count":null,"hours_per_session":null,"total_hours":null,"application_url":"https://fursah-665.example/info","required_documents_ar":null,"application_steps_ar":null,"capacity":null,"deadline":null,"application_status":"open","topics":[],"eligibility_requirements":{"mandatory":null,"preferred":null},"required_skills":null,"cost":null,"source_ids":["SRC-0431"],"last_verified_at":null,"data_warnings":[]}
```

A search that fails returns the discovery shape with `status: "error"`. This is the HTTP 503 reply to a search when no API key is set, `أبحث عن ورشة`:

```json
{"request_id":"example-3","status":"error","message":"The model connection is not configured.","recommendations":[],"missing_fields":[],"error_code":"FURSAH_MODEL_NOT_CONFIGURED","interpreted_filters":[],"missing_explanations":[],"constraint_conflict":false}
```

Every other error uses the generic error shape. This is the HTTP 404 reply to `GET /api/v1/opportunities/NOPE`:

```json
{"request_id":"a758ab49-c27e-4864-bf7e-297a675eaa88","error_code":"FURSAH_OPPORTUNITY_NOT_FOUND","message":"The requested opportunity was not found.","details":[]}
```

Generated request IDs differ on every request. Invalid request bodies return HTTP 422 with `FURSAH_REQUEST_VALIDATION_ERROR`, and `details` names each invalid field.

### When a search fails

The body has `status: "error"`. The HTTP status says what went wrong:

| HTTP | `error_code` | When |
|---|---|---|
| 502 | `FURSAH_INVALID_MODEL_OUTPUT` | The model answered, but its reply failed the checks after every retry. |
| 503 | `FURSAH_MODEL_KEY_REJECTED` | The provider rejected the API key (HTTP 401). The search stops at once. |
| 503 | `FURSAH_MODEL_NO_CREDITS` | The account has no credits (HTTP 402). The model is not asked again. |
| 503 | `FURSAH_MODEL_REQUEST_REFUSED` | The provider did not accept the request (any other HTTP 4xx): a model name it does not know, a setting the model does not support, or a blocked request. The model is not asked again. The backend log has the provider's own explanation. |
| 503 | `FURSAH_MODEL_NOT_CONFIGURED` | No call was sent: there is no API key or no model name. The backend log and `/ready` name the setting. |
| 503 | `FURSAH_MODEL_RATE_LIMITED` | The provider is rate limiting (HTTP 429). The app waits 1 second, then tries once more. |
| 503 | `FURSAH_MODEL_ERROR` | Any other model failure, such as a provider error (HTTP 5xx) or a dropped connection on every attempt. |
| 503 | `FURSAH_DATA_ERROR` | The prepared snapshot is missing, damaged or older than the raw CSV (or `embeddings.npz` is unreadable if you use embedding retrieval). |
| 503 | `FURSAH_TOOL_ERROR` | A tool rejected its argument (for example an unknown or ineligible catalog number). The backend in this folder turns that into `FURSAH_INVALID_MODEL_OUTPUT`, so this code does not reach the client. |
| 503 | `FURSAH_VALIDATION_ERROR` | The chosen opportunities or their quotes could not be verified against the sources. |
| 504 | `FURSAH_MODEL_TIMEOUT` | The model did not answer within `FURSAH_MODEL_TIMEOUT_SECONDS`. |
| 503, 504 or 500 | `FURSAH_INTERNAL_ERROR` | 504: the whole search ran past `FURSAH_WORKFLOW_TIMEOUT_SECONDS`. 503: the model used every step in `FURSAH_MAX_WORKFLOW_STEPS` without deciding. 500: an unexpected error, in the generic error shape. |

These replies use the generic error shape and can come from any route:

| HTTP | `error_code` | When |
|---|---|---|
| 422 | `FURSAH_REQUEST_VALIDATION_ERROR` | The request body is invalid. |
| 404 | `FURSAH_OPPORTUNITY_NOT_FOUND` | No opportunity has that ID at the evaluation time. |
| 404 | `FURSAH_ROUTE_NOT_FOUND` | The URL is not a route of this API. |
| 405 | `FURSAH_METHOD_NOT_ALLOWED` | The route exists but does not accept that HTTP method. |

The frontend shows its own Arabic text for an `error_code` listed in `frontend/src/labels.ts`, and a general error line for any other code.

## Validate meaning as well as model output

Schema-valid JSON does not prove that the model understood the query. If the user requests Jeddah and the model omits it, a response can be structurally valid but semantically wrong. Check explicit constraints before filtering and ranking, and return readable interpreted filters. Account for negation and alternatives; do not apply a substring rule as a universal Arabic parser.

Verify selected IDs belong to the candidates, evidence belongs to those records, and quoted text matches its source. On failure, you may give targeted feedback and retry within a defined limit; after that, return a controlled error. Never accept unsupported output merely to avoid an error. When asking about missing skills, explain which skills are required and why, without requesting fields the form does not collect.

Match client code to the installed SDK and pin dependencies you have verified in your implementation. Quote package extras in shell commands, such as `'package[extra]'`. Measure retrieval and model time separately, with bounded retries and a total execution timeout.

## Important contract meanings

Skills `null` means unanswered; `[]` means explicitly none. Do not request profile fields the interface does not collect. Eligibility is distinct from registration status. Mandatory and preferred requirements are nullable lists of source-supported statements. Duration is a positive whole number of days or null; hours and sessions are separate facts.

`evidence_version` optionally identifies the source facts behind a recommendation or details response. Your implementation must change it when relevant evidence changes. The frontend retains an earlier eligibility confirmation only when source IDs, nonempty evidence versions and displayed facts agree. Missing versions remain API-valid but cannot preserve confirmation in the details panel. Delivery mode and physical attendance are distinct facts; conflicting facts produce uncertainty.

## Troubleshooting

| Symptom | Check next |
|---|---|
| `/health` cannot be reached | Start uvicorn from `backend/`; check the port and selected Python environment. |
| Every search returns `FURSAH_MODEL_NOT_CONFIGURED` | No API key is set. Put `OPENROUTER_API_KEY` in `.env` and restart. |
| `/ready` returns 503 with `storage` false | The prepared snapshot does not match the raw CSV. Run `python -m prepare`. |
| `/ready` returns 503 with `application` false | Set `OPENROUTER_API_KEY` and `FURSAH_MODEL_NAME`; `details` names the missing one. |
| `No module named 'opentelemetry.sdk'` or `No module named pytest` | Install `requirements-dev.txt`. |
| Provider authentication fails | Check `OPENROUTER_API_KEY` and `FURSAH_MODEL_NAME` in `.env`. Never expose credentials in the browser. |
| Search takes too long | Measure retrieval and model stages separately; reuse suitable clients and enforce bounded retries and timeouts. |

Consult the [registration-status display values](../frontend/README.md#registration-status-display-values) when mapping internal states. A past opening date alone does not prove registration is open now.

## Try your implementation

Use the examples above and `/docs` to understand the API contract, then connect the frontend. Run the tests after every change, and the evals when you have a key.

**Next: [connect the frontend](../frontend/README.md).**
