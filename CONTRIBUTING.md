# Contributing to AutoMend

This is a monorepo. Each top-level directory is an independently runnable
component with its own dependencies and test suite — there is no single
`pip install` that sets up everything, and that is deliberate: the data pipeline
needs Airflow and Ray, the training modules need CUDA or MLX, and the product
needs neither.

---

## Picking a working directory

| You're changing | Work in | Install |
|-----------------|---------|---------|
| UI, pages, ReactFlow canvas | `frontend/` | `npm install` |
| API, workers, Temporal activities | `backend/` | `pip install -e ".[dev]"` |
| Model serving, guardrails | `inference/<Model>/` | `pip install -r requirements.txt` |
| Airflow DAGs, dataset processing | `data-pipeline/` | `pip install -r requirements.txt` |
| Training, evaluation, sweeps | `model-training/track_*/` | `pip install -r requirements.txt` |
| Helm, Terraform, compose, CI | `infra/`, `.github/` | `pip install -r infra/tests/requirements-test.txt` |

Use a separate virtualenv per Python component. The dependency sets conflict —
Airflow pins differently from the training stack.

---

## Running tests

Always run the suite for the component you touched:

```bash
cd backend        && pytest
cd data-pipeline  && python run_all_tests.py
cd infra          && pytest tests/ helm/tests/
cd inference/ClassifierModel/classifierModelAPI && pytest tests/
cd inference/GeneratorModel                     && pytest tests/
```

If you change `infra/docker-compose.yml`, the Helm chart, or a Dockerfile, run
`pytest infra/` — those tests assert on build contexts, service names, ports and
rendered chart output, and they will catch a typo before CI does.

---

## Conventions

**Backend layering.** `api → services → stores → database`. Route handlers stay
thin. `app/domain/` is framework-free — no FastAPI, no SQLAlchemy, no I/O — so
business rules can be tested without a database or an event loop. Keep it that
way.

**Lint and types.** `ruff check .` and `mypy app` from `backend/`. Config lives
in `backend/pyproject.toml`; `line-length = 100`.

**Migrations.** Schema changes need an Alembic revision in
`backend/alembic/versions/`. Never edit an applied migration — add a new one.

**Adding a Temporal activity.** Register it in `app/temporal/activities.py`,
add it to the worker in `main_temporal_worker.py`, and add a test in
`backend/tests/test_temporal/`. If the activity is destructive, it must route
through the Slack approval gate.

**Adding a dataset pipeline.** Follow the existing shape under
`data-pipeline/src/dataset_N_*/`: `acquire → preprocess → validate → stats →
anomalies → bias → export_to_interim → dvc_version`. The DAG goes in
`data-pipeline/dags/`, and `acquire_data` must honour `PIPELINE_DATA_MODE`
(`dummy` / `sample` / `full`) so the pipeline stays runnable offline.

**Frontend spec adapters.** The ReactFlow graph and the backend `PlaybookSpec`
are different shapes. `frontend/src/lib/adapters.ts` is the only place that
converts between them, and `adapters.test.ts` covers the round trip. Don't
inline conversions in components.

---

## Secrets

Never commit credentials. Every component ships a `.env.example`; copy it to
`.env` locally. The root `.gitignore` blocks `.env`, `*-key.json`,
`service-account*.json`, `*.pem` and friends.

In production, secrets come from GCP Secret Manager via External Secrets — see
`infra/helm/automend/templates/external-secret.yaml`. CI authenticates with
Workload Identity Federation, so there are no service account keys in the repo
or in GitHub secrets.

If you do leak a key, rotate it first and scrub the history second. Rotation is
the part that actually protects you.

---

## Data and model weights

Data lives in DVC, not Git. Model weights are pulled from GCS or HuggingFace at
container start, never committed. The only exceptions are the small sample
artifacts that let the training scripts run out of the box:

- `model-training/track_a_classifier/track_A_combined.parquet`
- `model-training/track_b_architect/data/splits/*.jsonl`

Both are explicitly un-ignored in `.gitignore`. Don't add more without a reason.

---

## Commits and pull requests

- Branch off `main`.
- Keep the change scoped to one component where possible.
- Run that component's tests before opening the PR.
- CI builds all four images and renders the Helm chart on every PR; a red build
  blocks the merge.
