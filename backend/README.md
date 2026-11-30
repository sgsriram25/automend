# Backend — Control Plane

FastAPI control plane plus the three long-running workers that turn raw logs
into executed remediations. Python 3.11+.

---

## Entrypoints

| File | Process | What it does |
|------|---------|--------------|
| `main_api.py` | API (`:8000`) | 10 routers + `/health` + JWT-authenticated WebSocket at `/api/ws/incidents` |
| `main_window_worker.py` | WindowWorker | Pulls `normalized_logs` from Redis in 5-minute rolling windows, calls the RoBERTa classifier, writes `classified_events` |
| `main_correlation_worker.py` | CorrelationWorker | Dedup, cooldown, trigger-rule lookup, kill-switch check; opens incidents and starts Temporal workflows |
| `main_temporal_worker.py` | TemporalWorker | Hosts `DynamicPlaybookExecutor` and its 18 activities |

Run the API locally:

```bash
uvicorn main_api:app --host 0.0.0.0 --port 8000 --reload
```

Or bring up the whole stack with [`infra/docker-compose.yml`](../infra/docker-compose.yml).

---

## Layout

```
backend/
├── app/
│   ├── api/          10 route modules: auth, projects, playbooks, incidents,
│   │                 rules, workflows, tools, webhooks, design, clusters
│   ├── domain/       Pure domain models — no I/O, no framework imports
│   ├── models/       SQLAlchemy ORM (db.py)
│   ├── services/     classifier_client, architect_client, k8s_client,
│   │                 embedding_service, vector_search_service, broadcast,
│   │                 classifier_taxonomy, log_patterns
│   ├── stores/       postgres_store, redis_store
│   ├── temporal/     activities.py (18 activities) + workflows.py
│   ├── workers/      window_worker, correlation_worker implementations
│   ├── config.py     Pydantic settings, all AUTOMEND_-prefixed env vars
│   └── dependencies.py
├── alembic/          5 migrations
├── scripts/          bootstrap_admin, seed_tools, seed_rules (+ seed_data defaults)
└── tests/            30 files, 533 test functions (incl. 3 e2e suites)
```

The layering is deliberate: `api → services → stores → database`. `domain/`
holds framework-free models so the business rules are testable without a
database or an event loop.

---

## Configuration

Copy `.env.example` to `.env`. Every setting is also readable from the
environment with the `AUTOMEND_` prefix — see `app/config.py` for the full list
and defaults.

The classifier and architect clients both support a `stub` mode, which is what
lets the test suite and the local stack run without GPU weights present.

---

## Database

Postgres with the `pgvector` extension. Playbook descriptions are embedded and
stored as vectors so the design-time RAG step can retrieve similar existing
playbooks.

```bash
alembic upgrade head          # apply migrations
ADMIN_EMAIL=admin@local ADMIN_PASSWORD=change-me python scripts/bootstrap_admin.py
python scripts/seed_tools.py  # default tool registry
python scripts/seed_rules.py  # default alert rules
```

`scripts/seed_data.py` is not a script to run. It holds the `DEFAULT_TOOLS` and
`DEFAULT_ALERT_RULES` lists that `seed_tools.py` and `seed_rules.py` insert, kept
in a separate module so `tests/test_seed.py` can check them without a database.

---

## Tests

```bash
pip install -e ".[dev]"
pytest                        # testpaths = ["tests"], asyncio_mode = auto
pytest tests/test_e2e_full_pipeline.py -v
```

The three `test_e2e_*` suites exercise logs → classification → incident →
workflow. `test_e2e_inference_integration.py` needs the real classifier and
Qwen proxy running and skips itself otherwise.

Lint and type-check:

```bash
ruff check .
mypy app
```
