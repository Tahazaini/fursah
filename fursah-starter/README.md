![SAAI — تعلم الذكاء الاصطناعي بالتطبيق](https://i.imgur.com/YHRhgqv.png)

**English** | [العربية](README.ar.md)

# FURSAH — فرصة

Build an opportunity-search application using your Day 1 design and the frameworks and tools you selected on Day 2.

This folder holds **1,000 raw fictional announcements, a finished frontend and a working backend**. The backend prepares the announcements, builds a numbered catalog of available titles, reads each search request and matches catalog titles in one model call (with optional tools), filters eligible candidates deterministically against the sources and returns only results the sources support. It needs an `OPENROUTER_API_KEY` in `backend/.env`.

## Supplied versus student-owned

| Supplied integration boundary | Student decisions |
|---|---|
| Frontend and its HTTP request/response shapes | Internal records, database schema and storage technology |
| Endpoint URLs and structured errors | Model provider, authentication, framework or direct SDK |
| API startup and request validation | Prompts, extraction and retrieval |
| Request-scoped evaluation time | Tools, orchestration, ranking and eligibility rules |
| Raw CSV loading helpers | How prepared information is stored and accessed |

Keep the public API contract compatible with the provided frontend. **This does not prescribe a database schema or agent architecture.** The backend in this folder makes one choice for every row of the Student decisions column; the [backend guide](backend/README.md#what-is-fixed) names the module that holds each one. Those modules may be merged, split, renamed or replaced; reconnect their imports and the API entry points when doing so.

## Follow this path

| Step | What you do | Visible milestone |
|---|---|---|
| 1. Start | Follow the [backend](backend/README.md) and [frontend](frontend/README.md) setup instructions. | Interface opens; `/health` and `/ready` return 200; searching with the third example returns three results. |
| 2. Understand | Follow the [data guide](data/README.md) and notebook on ten announcements. | You can explain each source, missing facts and related announcements. |
| 3. Prepare and store | Extend the sample with the facts your application needs; choose your storage. | Your saved records retain their source IDs and original evidence. |
| 4. Connect details | Implement storage access and map one actual record to the details contract. | `/api/v1/opportunities/{id}` returns that record. |
| 5. Connect discovery | Retrieve candidates, handle constraints and return a supported outcome. | One real search works through the supplied frontend. |
| 6. Expand | Apply your preparation to all 1,000 announcements and review difficult cases. | Your complete application handles unknowns, updates and conflicts. |

This is a learning sequence, not a required agent architecture. The small sample is a milestone, not a reduced final requirement. The backend in this folder already does steps 3 to 6 in one way; read it as a worked example when you build your own.

### Install in the right environment

- **API:** install `backend/requirements.txt` in your Python environment.
- **Tests and evals:** install `backend/requirements-dev.txt`, which includes the API requirements.
- **Notebook:** select the intended Python kernel, install Jupyter if needed, and use the notebook's package cell for pandas/IPython.
- **Frontend:** install Node.js with npm, then run `npm ci` in `frontend/`.
- **Your implementation:** add only the model, storage or framework libraries you choose. The backend in this folder calls the model over plain HTTP and installs no agent framework.

### Understand the workload

The nine exercises teach source preparation; they do not complete a search engine. Your first application milestone is one source-backed details response from the sample, followed by one working frontend search. Then expand to the full corpus. Use the [field-mapping worksheet](data/README.md#mapping) before implementation. You do not need to populate every optional field to complete the first working path.

## Project map

```text
fursah-starter/
├── README.md
├── Dockerfile                    # Backend container image
├── Run-Instructor.ps1            # Windows launcher used by instructors
├── data/
│   ├── README.md
│   ├── data_exploration_and_preparation.ipynb          # English guided exercises
│   ├── data_exploration_and_preparation.ar.ipynb       # Arabic guided exercises
│   ├── preparation_helpers.py    # Supplied notebook helpers / أدوات الدفتر
│   ├── profile-options.json      # Cities, majors, interests and skills, read by both sides
│   ├── raw/raw_opportunities.csv  # Original evidence; keep unchanged
│   ├── prepared/opportunities.json  # Snapshot the backend reads; rebuilt by python -m prepare
│   └── prepared/embeddings.npz      # One vector per announcement; rebuilt by python -m prepare --embed
├── backend/
│   ├── README.md
│   ├── requirements.txt          # What the API needs
│   ├── requirements-dev.txt      # Adds what the tests and evals need
│   ├── requirements-observability.txt  # Phoenix tracing for Day 4
│   ├── .env.example
│   ├── app/
│   │   ├── main.py               # Settings, routes and the error answers
│   │   ├── schemas.py            # Public HTTP contract
│   │   ├── data.py               # Loads the snapshot; search records and details
│   │   ├── workflow.py           # discover(): the steps of one search
│   │   ├── reading.py            # Reading the request with the model
│   │   ├── interpretation.py     # The reading, the saved profile and the constraints
│   │   ├── grouping.py           # Announcements into opportunities
│   │   ├── availability.py       # Whether registration is open
│   │   ├── eligibility.py        # Whether the user qualifies, and what is still unknown
│   │   ├── search.py             # Available title catalog and deterministic filtering of matched titles
│   │   ├── bm25.py               # Tokenizer and optional keyword ranking helper
│   │   ├── embeddings.py         # Optional vectors file and cosine similarity helper
│   │   ├── cards.py              # The ok, no_match and needs_info responses, Shortlist and the evidence check
│   │   ├── agent.py              # One-call request reading, title matching and the optional tool loop
│   │   ├── tools.py              # The tools the model may call during the reading turn
│   │   ├── llm.py                # Every model request: chat and embeddings
│   │   ├── text.py               # Arabic text helpers
│   │   └── infrastructure/       # Configuration, errors and tracing
│   ├── prepare/                  # python -m prepare: the raw CSV into the prepared files
│   ├── evals/                    # Evaluation cases, graders and runners
│   └── tests/
├── day4/                         # Day 4 evaluation exercises
└── frontend/                     # Provided React interface
```

These files describe responsibilities, not a required execution order. A team's application may use a different organization.

## Adding a tool or an agent

A tool or an agent touches these files:

- A tool is one function in `backend/app/tools.py`, decorated with `@tool("when to use it")`. The decorator adds it to `TOOLS`, and the model is offered it by name with that description during the one reading call (`read_and_match` in `backend/app/agent.py`), before any recommendation card exists. The function receives the model's `argument` and a `Shortlist` holding the eligible numbered catalog entries (`shortlist.entries`, mapping each 1-based catalog number to its eligible `Opportunity` records, and `shortlist.labels`, mapping each eligible number to its catalog line), built lazily on the first tool call. It returns a dictionary serialized as JSON (with non-JSON values such as dates converted via `str`) that the model sees on its next turn as untrusted data. For example, the built-in `get_opportunity_details` takes a catalog number and returns the facts and evidence for each eligible opportunity in that entry. Each call gets a span with `tool.name` and `input.value`.
The tool checks its own argument and raises `FursahError(ErrorCode.TOOL)` when it is not valid; the model's turn is then rejected as invalid output. The backend limits the tools of one search to `MAX_TOOL_CALLS` calls in all (in `agent.py`), and each tool may be called once with the same argument.
- An agent is a new module in `backend/app/` that you call from `backend/app/agent.py` (`read_and_match`, around the reading and title-matching turn) or from `backend/app/workflow.py` (`_run`, around `read_and_match` or before the call to `search`). For a model call, use `llm.chat` in `backend/app/llm.py`: it applies the key, the timeout and the retries for you.
- A new setting is a field in `backend/app/infrastructure/config.py` and a line in `backend/.env.example`.

Add a test for each. The existing tests count the model calls of a search, so a test that turns your agent on will change those counts: keep it off by default.

## What works after setup?

Start the backend and frontend using their guides. `/health` returns HTTP 200. With an API key in `backend/.env`, `/ready` returns HTTP 200 and a search returns `ok`, `no_match` or `needs_info`; without one, `/ready` returns HTTP 503 and a search returns HTTP 503 with `FURSAH_MODEL_NOT_CONFIGURED`. Details for an opportunity ID from a search return HTTP 200, and an unknown ID returns HTTP 404. Invalid requests return HTTP 422. The [backend guide](backend/README.md#what-should-happen-after-setup) shows each one.

## Evaluation time

The classroom uses **18 October 2026 at 12:00 Asia/Riyadh**. `backend/.env.example` already sets it; the [time policy](backend/README.md#evaluation-time-policy) explains the setting. You may leave it blank to use the actual request time. Keep source dates unchanged.

## Deploy (Day 5)

[DEPLOY.md](DEPLOY.md) runs the backend in a Docker container on your laptop, then deploys the backend and frontend on Render and walks through a rollback.

## What counts as a completed exercise?

- Prepare the full raw dataset using your own reproducible process and storage design.
- Connect your chosen implementation to the public discovery/details contract.
- Return source-supported results, missing-information requests, no matches or controlled errors as appropriate.
- Preserve uncertainty, source provenance and conflicting facts; do not invent eligibility confirmation.
- Make readiness reflect your actual components and configuration.
- Demonstrate the end-to-end application and explain your design decisions.

Use the backend guide’s API examples and `/docs` to understand the interface. The tests and evals are described in the [backend guide](backend/README.md#evaluate), and the Day 4 exercises are in [day4](day4/README.md).
