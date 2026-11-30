<div align="center">

# AutoMend

### From alert to action in seconds.

**Zapier for MLOps & Infra** — a self-healing incident response platform that
classifies production failures, generates a remediation playbook from plain
English, and executes it against your cluster with a human gate on anything
destructive.

[![Demo](https://img.shields.io/badge/▶_Watch_the_demo-FF0000?style=for-the-badge&logo=youtube&logoColor=white)](https://youtu.be/vEMLPlMdKyo)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)

</div>

---

Most monitoring stacks stop at the alert. A pod starts thrashing, a GPU goes
idle at 3 am, a drift score crosses a threshold — and a dashboard turns red.
Then someone has to wake up, open five tabs, and type `kubectl` into a terminal.

AutoMend replaces that "someone" with a validated, auditable remediation
workflow, and pages a human only when the system isn't sure.

---

## Table of contents

- [Demo](#demo)
- [What it does](#what-it-does)
- [Architecture](#architecture)
- [Repository layout](#repository-layout)
- [Tech stack](#tech-stack)
- [Key features](#key-features)
- [Runtime flow](#runtime-flow)
- [The two models](#the-two-models)
- [The data pipeline](#the-data-pipeline)
- [API overview](#api-overview)
- [Database schema](#database-schema)
- [Running locally](#running-locally)
- [Deployment](#deployment)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)
- [Design decisions worth calling out](#design-decisions-worth-calling-out)
- [Documentation map](#documentation-map)
- [Team](#team)
- [License](#license)

---

## Demo

[![AutoMend demo — from alert to action in seconds](docs/images/demo-thumbnail.png)](https://youtu.be/vEMLPlMdKyo)

▶️ **[Watch the product demo](https://youtu.be/vEMLPlMdKyo)** — click the thumbnail above.

---

## What it does

AutoMend sits between your observability stack (Grafana, Datadog, Prometheus,
Alertmanager) and your infrastructure (Kubernetes, KServe). When a monitored
signal crosses a threshold or a log window is classified as anomalous, the
system:

1. **Correlates** the signal into an incident, deduplicates, and applies a cooldown.
2. **Looks up** the playbook bound to that incident type.
3. **Executes** a durable Temporal workflow that runs the remediation steps —
   scale, rollback, restart, notify, page, ticket.
4. **Pauses** for human approval on anything destructive, routed through Slack.
5. **Streams** live status back to the web UI over an authenticated WebSocket.

For playbook authoring, you either drag and drop nodes on a ReactFlow canvas or
describe the intent in natural language to a fine-tuned Qwen 2.5 model that
emits the workflow JSON directly.

---

## Architecture

```mermaid
flowchart TB
    subgraph Cluster["Kubernetes Cluster"]
        Pods["Workload Pods"]
        FluentBit["Fluent Bit"]
        Prom["Prometheus"]
        AM["Alertmanager"]
        Pods --> FluentBit
        Pods --> Prom --> AM
    end

    subgraph Ingestion["Ingestion and Intelligence"]
        Ingest["POST /api/webhooks/ingest/otlp"]
        WindowW["WindowWorker<br/>5 min rolling windows"]
        Classifier["RoBERTa Classifier<br/>port 8001, 7 classes"]
        CorrW["CorrelationWorker<br/>dedup, cooldown, rules"]
    end

    subgraph Control["Control Plane, FastAPI"]
        API["main_api.py"]
        Routes["10 route modules<br/>auth, projects, playbooks<br/>incidents, rules, workflows<br/>tools, webhooks, design, clusters"]
        WS["WebSocket<br/>/api/ws/incidents"]
    end

    subgraph Design["Design Time, Generative Architect"]
        Chat["Chat UI"]
        Architect["Qwen 2.5 1.5B<br/>QLoRA fine-tuned<br/>vLLM on A100"]
        Guard["JSON repair guardrails"]
        Pydantic["Pydantic v2 gate<br/>2 valid shapes only"]
    end

    subgraph Execution["Execution, Temporal"]
        T["Temporal Server"]
        DPE["DynamicPlaybookExecutor"]
        Acts["18 activities<br/>k8s, prometheus, slack, jira"]
    end

    subgraph Data["Data Plane"]
        PG[("Postgres + pgvector")]
        R[("Redis<br/>streams, pubsub, locks")]
    end

    Frontend(["Next.js Frontend"])
    K8sAPI[("Kubernetes API")]
    Ext[("Slack, PagerDuty, Jira")]

    FluentBit --> Ingest --> R
    AM --> API
    R --> WindowW --> Classifier --> WindowW
    WindowW --> R
    R --> CorrW --> PG
    CorrW --> T
    T <--> DPE --> Acts
    Acts --> K8sAPI
    Acts --> Prom
    Acts --> Ext
    Frontend --> API
    Frontend -.JWT.-> WS
    API --> Chat
    Chat --> Architect --> Guard --> Pydantic
    Pydantic --> API
    API --> PG
    API --> T
    CorrW --> R
    R -.pubsub.-> WS
    WS -.events.-> Frontend

    classDef ai fill:#581c87,stroke:#c084fc,color:#fff
    classDef store fill:#064e3b,stroke:#34d399,color:#fff
    classDef ext fill:#7c2d12,stroke:#fb923c,color:#fff
    class Classifier,Architect,Guard,Pydantic ai
    class PG,R store
    class K8sAPI,Ext,Pods,FluentBit,Prom,AM,T ext
```

Component-level diagrams for each plane live in [`docs/architecture.md`](docs/architecture.md).

---

## Repository layout

```
automend/
├── frontend/              Next.js 14 App Router, React 18, ReactFlow, Tailwind
│   ├── src/app/           login · dashboard · incidents · incident detail · playbook builder
│   ├── src/components/    ReactFlow custom node, step config panel
│   └── src/lib/           typed API client, auth context, ReactFlow ⇄ spec adapters
│
├── backend/               FastAPI control plane + 3 async workers
│   ├── main_api.py        10 routers + JWT WebSocket
│   ├── main_window_worker.py       5-min rolling window classifier loop
│   ├── main_correlation_worker.py  dedup, cooldown, trigger rule lookup
│   ├── main_temporal_worker.py     durable workflow executor
│   └── app/               api · domain · models · services · stores · temporal · workers
│
├── inference/             Model serving
│   ├── ClassifierModel/   RoBERTa FastAPI service (MPS / CUDA / CPU)
│   └── GeneratorModel/    vLLM proxy with 5-stage JSON repair guardrails
│
├── data-pipeline/         Airflow DAGs for 6 source datasets → 2 training formats
│   ├── dags/              6 dataset DAGs + master_track_a + master_track_b
│   └── src/               per-dataset acquire → preprocess → validate → bias → export
│
├── model-training/
│   ├── track_a_classifier/   RoBERTa + Focal Loss, MLflow, Optuna sweep, Fairlearn
│   └── track_b_architect/    Qwen2.5 QLoRA SFT, W&B sweeps, robustness suite
│
├── infra/
│   ├── docker-compose.yml    full local stack
│   ├── helm/automend/        21 templates, 3 environment overlays
│   ├── terraform/modules/    7 GCP modules
│   ├── prometheus/           scrape config + alert rules
│   └── alertmanager/         routing + Slack integration
│
├── examples/              demo workloads that emit realistic failure logs
├── docs/                  architecture, deployment, training guides
└── .github/workflows/     test.yaml (all suites) + build-and-deploy.yaml (images → GKE)
```

---

## Tech stack

| Layer | Tools |
|-------|-------|
| Frontend | Next.js 14 App Router, React 18, TypeScript, Tailwind, ReactFlow |
| API | FastAPI, Pydantic v2, JWT auth, WebSocket |
| Workers | Python async workers for windowing, correlation, and Temporal activities |
| Orchestration | Temporal (durable workflows, signal-based human approval) |
| ML serving | vLLM (Qwen 2.5 1.5B Instruct, QLoRA fine-tuned), FastAPI (RoBERTa classifier) |
| Data | Postgres with pgvector, Redis (streams + pub/sub + dedup) |
| Observability | Prometheus, Alertmanager, Grafana, Loki, Fluent Bit |
| Data pipeline | Apache Airflow, Ray, Polars, DVC, Fairlearn |
| Training | QLoRA, MLX (Apple Silicon) / bitsandbytes (CUDA), HuggingFace, MLflow, W&B, Optuna |
| Infra | Docker Compose (local), Helm + Terraform (GKE, Cloud SQL, Memorystore, Artifact Registry) |

---

## Key features

**Event-driven trigger engine.** Ingests alerts from Alertmanager and structured
logs shipped by Fluent Bit into Redis streams. A windowed classifier runs a
RoBERTa model against 5-minute windows of normalized logs to detect anomalies
across 7 training classes, translated to 14 operational labels through a
log-pattern-aware refinement shim.

**Generative Architect.** A chat interface backed by a fine-tuned Qwen 2.5 1.5B
model that takes plain English and emits workflow JSON against a fixed tool
registry. Every output passes through a 5-stage JSON repair pipeline for
truncated or malformed responses, then through a Pydantic v2 gate with
`extra="forbid"` that accepts exactly two valid shapes: a tool workflow with at
least one step, or a refusal with a message and empty steps. Nothing
structurally invalid reaches the executor.

**Durable orchestration.** Temporal executes playbooks as durable workflows. If
a worker crashes mid-remediation, Temporal replays from the last completed
activity rather than restarting the whole workflow. Destructive actions
(rollback, cordon, drain, delete) route through a Slack approval activity that
awaits a signal, which can pause for minutes or hours without polling.

**Human-in-the-loop governance.** Every destructive action requires explicit
Slack approval. Every step emits a record to Postgres for audit. Every workflow
is versioned and immutable once executed. A per-project kill switch stops all
automated remediation instantly.

**Real-time UI.** Incident state, workflow progress, and approval requests
stream to the frontend over JWT-authenticated WebSockets backed by Redis pub/sub.

**Production-grade infra.** Helm chart with 21 templates (API, workers,
classifier, frontend, Temporal, Postgres, Redis, ingress, RBAC, secrets).
Terraform modules for GCP. Three values files for local, GCP full, and GCP
quick-start deployments. CI authenticates via Workload Identity Federation — no
service account keys.

---

## Runtime flow

```mermaid
sequenceDiagram
    participant K as Kubernetes Pod
    participant Fb as Fluent Bit
    participant R as Redis streams
    participant W as WindowWorker
    participant C as Classifier
    participant Cr as CorrelationWorker
    participant T as Temporal
    participant S as Slack
    participant UI as Frontend

    K->>Fb: emits logs
    Fb->>R: normalized_logs stream
    R->>W: pull window
    W->>C: POST /predict_anomaly
    C-->>W: label + confidence
    W->>R: classified_events
    R->>Cr: consume
    Cr->>Cr: dedup + cooldown + rule lookup
    Cr->>T: start workflow
    T->>T: execute activities
    T->>S: approval request (destructive only)
    S-->>T: approved / denied signal
    T->>K: kubectl scale / rollback / etc
    T->>UI: pubsub event
    UI-->>UI: live incident update
```

---

## The two models

| | Track A — Trigger Engine | Track B — Generative Architect |
|---|---|---|
| Base model | `roberta-base` | `Qwen2.5-1.5B-Instruct` |
| Task | Classify a 5-min log window into an anomaly class | Turn plain English + a tool registry into workflow JSON |
| Method | Full fine-tune, Focal Loss for class imbalance | QLoRA supervised fine-tuning, assistant-only loss |
| Training data | DS1 Alibaba, DS2 LogHub → Format A (Parquet) | DS3–DS6 → Format B (ChatML JSONL) |
| Tracking | MLflow | Weights & Biases |
| Tuning | Optuna TPE sweep | W&B sweeps |
| Served by | `inference/ClassifierModel` (`:8001`) | `inference/GeneratorModel` (vLLM proxy) |
| Code | [`model-training/track_a_classifier`](model-training/track_a_classifier) | [`model-training/track_b_architect`](model-training/track_b_architect) |

Track A optimises for **macro F1 and per-class recall**, not accuracy — the
label distribution is dominated by `Normal`, and a model that never fires is
useless as a trigger engine. Focal Loss with `gamma=2.0` and per-class `alpha`
weights forces the gradient onto the rare classes.

Track B runs the same commands on every platform: the pipeline detects the
device at startup and routes to bitsandbytes 4-bit + PEFT on CUDA, `mlx-lm` on
Apple Silicon, or fp32 on CPU.

---

## The data pipeline

Six source datasets feed the two training formats. Airflow is the sole
orchestrator; DVC handles data versioning only; Ray provides distributed
processing inside each task.

| # | Dataset | Track | Source |
|---|---------|-------|--------|
| DS1 | Alibaba Cluster Trace 2017 | A | Cluster telemetry CSVs |
| DS2 | LogHub (Linux, Hadoop, HDFS, Spark, HPC) | A | LogPAI |
| DS3 | StackOverflow MLOps Q&A | B | Stack Exchange API |
| DS4 | Synthetic MLOps scenarios | B | Google Gemini 2.5 Flash |
| DS5 | Glaive function calling v2 | B | HuggingFace Hub |
| DS6 | The Stack (IaC / YAML sub-corpus) | B | HuggingFace Hub |

Every dataset DAG follows the same shape:

```
acquire_data ──► preprocess_data ──► validate_schema ──► schema_stats
                                                              │
                                                              ▼
      dvc_version ◄── export_to_interim ◄── bias_detection ◄── detect_anomalies
```

`acquire_data` is self-contained — if raw data is missing it acquires it based
on `PIPELINE_DATA_MODE`:

- `dummy` — generate synthetic data offline (fast, no network, for E2E tests)
- `sample` — download a capped subset from the real source
- `full` — download the complete dataset (API tokens required)

Full details in [`data-pipeline/README.md`](data-pipeline/README.md).

---

## API overview

The FastAPI app in [`backend/main_api.py`](backend/main_api.py) mounts ten
routers under `/api`. Every route except login, refresh and the two webhooks
requires a JWT bearer token. With the stack running, the full interactive
reference is at http://localhost:8000/docs.

| Prefix | Endpoints | Purpose |
|--------|-----------|---------|
| `/api/auth` | `POST /login`, `POST /refresh`, `GET /me`, `POST /register` (admin only) | JWT login and user management |
| `/api/projects` | CRUD on `/` and `/{project_id}` | Projects that group playbooks |
| `/api/playbooks` | CRUD on `/` and `/{playbook_id}`; `POST /{id}/versions`, `GET /{id}/versions/{version_id}`, `PATCH /{id}/versions/{version_id}/status` | Playbooks, their versions and version status changes |
| `/api/rules` | CRUD on `/` and `/{rule_id}`; `GET /trigger-rules` | Alert and trigger rules |
| `/api/tools` | CRUD on `/` and `/{tool_id}` | The tool registry that playbook steps call |
| `/api/incidents` | `GET /`, `GET /stats`, `GET`/`PATCH /{incident_id}`, `POST /{id}/acknowledge`, `POST /{id}/resolve`, `GET /{id}/events`, `GET /{id}/workflow` | The incident lifecycle and audit trail |
| `/api/workflows` | `GET /`, `GET /{workflow_id}`, `POST /{workflow_id}/signal`, `POST /{workflow_id}/cancel` | Running Temporal workflows, including approval signals |
| `/api/design` | `POST /rag_search`, `POST /generate_workflow`, `POST /validate_workflow` | Generating a playbook from plain English |
| `/api/clusters` | `GET /{cluster}/namespaces`, `GET /{cluster}/namespaces/{ns}/resources` | Browsing Kubernetes resources |
| `/api/webhooks` | `POST /alertmanager`, `POST /ingest/otlp` | Inbound alerts and logs |

The app also serves `GET /health` and the WebSocket `/api/ws/incidents`, which
streams live incident updates and authenticates with the same JWT.

The two webhooks are called by Alertmanager and Fluent Bit rather than by users.
When `AUTOMEND_WEBHOOK_TOKEN` is set, both require
`Authorization: Bearer <token>`; the callers' configs in
[`infra/alertmanager/`](infra/alertmanager/) and
[`examples/fluentbit.yaml`](examples/fluentbit.yaml) have commented-out lines
for it. When the variable is empty they accept any request, so set it on any
deployment that's reachable from outside the cluster.

---

## Database schema

Postgres with the `pgvector` extension. The tables are defined in
[`backend/app/models/db.py`](backend/app/models/db.py) and created by the
Alembic migrations in [`backend/alembic/versions/`](backend/alembic/versions/).

```mermaid
erDiagram
    projects ||--o{ playbooks : contains
    playbooks ||--o{ playbook_versions : "is versioned as"
    playbook_versions ||--o{ trigger_rules : "is triggered by"
    playbook_versions |o--o{ incidents : "remediates"
    incidents ||--o{ incident_events : records
    incidents |o--o{ classifier_outputs : "is classified by"
    incidents ||--o{ approval_requests : "waits on"
```

The diagram shows foreign-key relationships only. Four more tables stand on
their own: `users`, `tools`, `alert_rules` and `model_feedback`.

---

## Running locally

### Prerequisites

| Needed for | Tool |
|------------|------|
| The local stack | Docker Desktop (or Docker Engine + Compose v2) with **8+ GB** of memory allocated |
| Running backend tests outside Docker | Python **3.11+** |
| Running frontend tests outside Docker | Node.js **22** (the version CI uses) |
| The synthetic-failure demo | A Kubernetes cluster with AutoMend deployed through Helm, plus `kubectl` |
| Deploying to GCP | `gcloud`, Terraform, Helm |

### Start the stack

```bash
git clone https://github.com/sgsriram25/automend.git
cd automend

# Optional: API keys for workflow generation, embeddings and Slack.
# Compose passes this file to the backend containers at runtime; it is never
# copied into the images.
cp backend/.env.example backend/.env

cd infra
docker compose up -d --build
```

That starts Postgres with pgvector, Redis, Temporal, Temporal UI, Prometheus,
Alertmanager, Loki, Grafana, the FastAPI API, the three workers, the classifier,
and the frontend.

The compose stack does **not** run migrations or create a user. Do that once,
from the `infra/` directory, after the containers are up:

```bash
docker compose exec api alembic upgrade head
docker compose exec -e ADMIN_EMAIL=admin@local -e ADMIN_PASSWORD=change-me \
  api python scripts/bootstrap_admin.py
docker compose exec api python scripts/seed_tools.py
docker compose exec api python scripts/seed_rules.py
```

Then sign in at http://localhost:3000 with the email and password you passed.

| Service | URL |
|---------|-----|
| Frontend | http://localhost:3000 |
| API | http://localhost:8000 |
| Temporal UI | http://localhost:8080 |
| Grafana | http://localhost:3001 (admin / admin) |
| Prometheus | http://localhost:9090 |

To trigger a synthetic failure on a cluster where AutoMend is deployed with
Helm (see [Deployment](#deployment)):

```bash
kubectl apply -f examples/fluentbit.yaml
kubectl apply -f examples/crashing-ml.yaml
```

That drops a pod emitting realistic CUDA out-of-memory log patterns every two
seconds. Fluent Bit posts them to the API's `/api/webhooks/ingest/otlp`
endpoint at `automend-api.automend.svc.cluster.local:8000`, the API pushes them
onto a Redis stream, the WindowWorker classifies them, and the
CorrelationWorker binds the incident to the GPU remediation playbook. The
Fluent Bit config targets that in-cluster service name, so this demo does not
work against the plain Docker Compose stack.

To run just the infrastructure dependencies without the app services, from the
repository root:

```bash
docker compose -f infra/docker-compose.infra.yml up -d
```

### Environment variables

The backend reads settings from `backend/.env` and from the environment, using
the `AUTOMEND_` prefix. [`backend/.env.example`](backend/.env.example) lists
every variable with a placeholder, and
[`backend/app/config.py`](backend/app/config.py) holds the defaults.

| Group | Variables | Notes |
|-------|-----------|-------|
| App | `AUTOMEND_APP_ENV`, `AUTOMEND_DEBUG`, `AUTOMEND_LOG_LEVEL` | |
| Postgres | `AUTOMEND_POSTGRES_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_DB` | Compose sets the host to the `postgres` service |
| Redis | `AUTOMEND_REDIS_HOST`, `AUTOMEND_REDIS_PORT` | Compose sets the host to the `redis` service |
| Temporal | `AUTOMEND_TEMPORAL_SERVER_URL` | |
| Classifier (Model 1) | `AUTOMEND_CLASSIFIER_SERVICE_URL`, `AUTOMEND_CLASSIFIER_ENDPOINT` | `/classify` for the bundled stub, `/predict_anomaly` for the RoBERTa service |
| Architect (Model 2) | `AUTOMEND_ARCHITECT_PROVIDER`, `_API_KEY`, `_API_BASE_URL`, `_MODEL`, `_LOCAL_ENDPOINT` | Provider is `anthropic` or `gemini` (both need an API key), or `local` (the Qwen vLLM proxy in `inference/GeneratorModel`). The GCP Helm values use `gemini` |
| Embeddings | `AUTOMEND_EMBEDDING_API_KEY`, `_API_BASE_URL`, `_MODEL`, `_DIMENSIONS` | Used by the design-time RAG search |
| Prometheus | `AUTOMEND_PROMETHEUS_URL` | |
| Integrations | `AUTOMEND_SLACK_BOT_TOKEN`, `AUTOMEND_PAGERDUTY_*`, `AUTOMEND_JIRA_*` | Optional; only needed by workflows that use them |
| Auth | `AUTOMEND_JWT_SECRET` | Defaults to `change-me-in-production`; always set it outside local development |
| Webhooks | `AUTOMEND_WEBHOOK_TOKEN` | Bearer token required on `/api/webhooks/*` when set; empty disables the check. In Helm it's `secrets.values.webhookToken`, or `externalSecrets.webhookToken: true` to pull it from Secret Manager |

The other components have their own templates:
[`data-pipeline/.env.example`](data-pipeline/.env.example),
[`inference/GeneratorModel/.env.example`](inference/GeneratorModel/.env.example)
and [`model-training/.env.example`](model-training/.env.example).

### The data pipeline separately

```bash
cd data-pipeline
cp .env.example .env          # PIPELINE_DATA_MODE=dummy needs no credentials
docker compose up -d          # Airflow + Ray + Postgres
```

---

## Deployment

The system targets Google Kubernetes Engine. Terraform provisions GKE, Cloud SQL
Postgres with pgvector, Memorystore Redis, Artifact Registry, and External
Secrets wired to GCP Secret Manager. Helm deploys the application.

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # set project_id, region, github_repository
terraform init && terraform apply

cd ../helm
helm upgrade --install automend ./automend -f ./automend/values-gcp.yaml
```

[`build-and-deploy.yaml`](.github/workflows/build-and-deploy.yaml) builds four
images, pushes them to Artifact Registry, and runs `helm upgrade` on every push
to `main`. Authentication uses Workload Identity Federation, so no service
account keys are stored in GitHub. Those four images cover all six app
deployments — the classifier reuses the worker image and the migration job
reuses the API image.

```mermaid
flowchart TB
    subgraph CI["GitHub Actions"]
        BD["build-and-deploy.yaml"]
    end

    subgraph GCP["Google Cloud (provisioned by Terraform)"]
        AR["Artifact Registry<br/>api, worker, frontend images"]
        SM["Secret Manager"]
        GCS["GCS model bucket<br/>classifier + architect weights"]
        SQL[("Cloud SQL<br/>Postgres + pgvector")]
        MR[("Memorystore<br/>Redis")]

        subgraph GKE["GKE cluster (deployed by Helm)"]
            ING["Ingress<br/>/api → API, / → frontend"]
            FE["Frontend"]
            API["API"]
            MIG["Migrations job"]
            WW["Window worker"]
            CW["Correlation worker"]
            TW["Temporal worker"]
            CLS["Classifier"]
            TMP["Temporal (in-cluster)"]
            ES["External Secrets"]
        end
    end

    BD -->|"push images"| AR
    BD -->|"helm upgrade"| GKE
    AR --> GKE
    ING --> FE
    ING --> API
    API --> SQL
    API --> MR
    MIG --> SQL
    WW --> MR
    WW --> CLS
    CW --> MR
    CW --> TMP
    TW --> TMP
    TW --> SQL
    ES -->|"syncs app secrets"| SM
    GCS -.->|"init containers pull weights"| CLS
    GCS -.->|"init containers pull weights"| API
```

Walkthroughs: [`docs/deployment-gcp.md`](docs/deployment-gcp.md) ·
[`infra/terraform/README.md`](infra/terraform/README.md) ·
[`docs/generator-gcp-deployment.md`](docs/generator-gcp-deployment.md)

---

## Testing

Coverage spans unit, integration, and end-to-end levels.

| Component | Test files | Test functions |
|-----------|-----------:|---------------:|
| `backend/` | 30 | 533 |
| `data-pipeline/` | 31 | 519 |
| `inference/` | 10 | 222 |
| `infra/` | 3 | 95 |
| `frontend/` | 1 | 11 |

```bash
# Backend — includes 3 end-to-end suites
cd backend && pip install -e ".[dev]" && pytest

# Data pipeline — 6 dataset packages + combiner/integration/e2e
cd data-pipeline && python run_all_tests.py

# Infra — docker-compose structure + Helm chart rendering
cd infra && pytest tests/ helm/tests/

# Inference
cd inference/ClassifierModel/classifierModelAPI && pytest tests/
cd inference/GeneratorModel && pytest tests/
```

The three backend e2e suites are `test_e2e_full_pipeline`,
`test_e2e_inference_integration`, and `test_e2e_logs_to_incident`. Most backend
suites **self-skip when Postgres and Redis aren't reachable**, so a bare
`pytest` on a clean machine reports green while skipping a large share of the
tests. Bring the dependencies up first:

```bash
docker compose -f infra/docker-compose.infra.yml up -d
```

Note the port: the tests expect Redis on **6380**, while
`infra/docker-compose.yml` publishes it on 6379. CI maps the service container
to 6380 to match the tests.

### In CI

[`.github/workflows/test.yaml`](.github/workflows/test.yaml) runs backend,
inference, infra and frontend as parallel jobs on every push and PR, with real
Postgres and Redis service containers so nothing silently skips. The
data-pipeline suite runs nightly and on manual dispatch — it needs Airflow and
Ray and is much slower than the rest combined.

`ruff` and `mypy` run as **advisory** steps. They were never wired into CI
before, so there is an existing backlog; the workflow documents what to clear
before making them blocking.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| You can't sign in on a fresh local stack | Compose doesn't run migrations or create a user | Run the `alembic upgrade head` and `bootstrap_admin.py` commands in [Start the stack](#start-the-stack) |
| API errors mentioning missing tables or relations | Migrations haven't been applied | `docker compose exec api alembic upgrade head` from `infra/` |
| Generating a workflow from plain English fails | No architect API key, or the provider and key don't match | Set `AUTOMEND_ARCHITECT_PROVIDER` and `AUTOMEND_ARCHITECT_API_KEY` in `backend/.env`, then run `docker compose up -d` from `infra/` |
| RAG search in the designer returns errors | No embeddings key | Set `AUTOMEND_EMBEDDING_API_KEY` in `backend/.env`, then run `docker compose up -d` from `infra/` |
| Changes to `backend/.env` have no effect | The containers were started before the file changed | Run `docker compose up -d` from `infra/` to recreate them with the new values |
| Alertmanager or Fluent Bit gets `401 Invalid or missing webhook token` | `AUTOMEND_WEBHOOK_TOKEN` is set but the caller isn't sending it | Uncomment the token lines in the caller's config and fill in the same value |
| `docker compose up` reports `port is already allocated` | Another process holds one of 3000, 3001, 3100, 5432, 6379, 7233, 8000, 8001, 8080, 9090 or 9093 | Stop the other process, or change the host port in [`infra/docker-compose.yml`](infra/docker-compose.yml) |
| Containers restart or get killed | Docker has too little memory | Give Docker Desktop at least 8 GB |
| `examples/crashing-ml.yaml` runs but no incident appears | Fluent Bit posts to the in-cluster service `automend-api.automend.svc.cluster.local`, which only exists in a Helm deployment | Deploy with Helm and apply [`examples/fluentbit.yaml`](examples/fluentbit.yaml) first |
| `pytest` passes but reports hundreds of skipped tests | Postgres or Redis isn't reachable | Start them with `docker compose -f infra/docker-compose.infra.yml up -d`; see the Redis port note in [Testing](#testing) |
| WebSocket closes with code 1008 | Missing or invalid JWT | Sign in again to get a fresh token |

---

## Roadmap

These items come from gaps already documented in the repository:

- **Make lint and type-check blocking.** `ruff` and `mypy` run as advisory CI
  steps because of an existing backlog;
  [`test.yaml`](.github/workflows/test.yaml) lists what to clear first.
- **Serve the trained classifier.** The local stack and the default
  configuration use the rule-based stub (`/classify`). Switching to the RoBERTa
  service means setting `AUTOMEND_CLASSIFIER_ENDPOINT=/predict_anomaly`; the
  GCS weight-loading path is already in place.
- **Widen the classifier taxonomy.** The model trains on 7 classes, and a shim
  maps them to 14 operational labels. Training on all 14 needs labelled data
  that doesn't exist yet.
- **Close the Track B evaluation gaps.** The dataset slice, an error-taxonomy
  slice, perturbation-by-slice analysis and W&B logging for robustness runs are
  listed in
  [§39 of the Track B training guide](docs/training/track-b-training-guide.md#39-known-gaps--planned-work).
- **Optionally move to Temporal Cloud.** The GCP Helm values still run Temporal
  inside the cluster.

---

## Design decisions worth calling out

**Temporal instead of a task queue.** Remediation workflows pause for human
approval — sometimes for hours. A Celery worker holding a thread open for that
is wasteful and fragile. Temporal's durable execution model lets a workflow
await a signal indefinitely with no resources held, and replays from the last
completed activity after a crash instead of re-running steps that already
touched the cluster.

**A Pydantic gate in front of the LLM output.** The Generative Architect's job
is to emit JSON that becomes executable infrastructure actions. A malformed or
hallucinated tool call is a production incident, not a bad UX moment. The gate
uses `extra="forbid"` and accepts exactly two shapes — a workflow with at least
one step, or a refusal with a message and zero steps. Anything else is rejected
before it reaches the executor, and the 5-stage repair pipeline gets a chance to
fix truncation first.

**Airflow orchestrates, DVC only versions.** Using DVC as a pipeline runner as
well as a data versioner couples the two concerns and makes partial reruns
painful. Airflow owns scheduling, dependencies, and retries; DVC only tracks
data artifacts.

**Polars over pandas, Ray for parallelism.** The log datasets are large and the
transforms are columnar. Polars LazyFrames keep memory flat, and Ray
parallelises the per-file work without a Spark cluster.

**A 7-class model behind a 14-label taxonomy.** The classifier trains on the
seven classes the labelled data actually supports. A log-pattern refinement shim
then splits those into the fourteen operational labels the playbooks bind to.
Widening the taxonomy in the model itself would have meant labelling data that
doesn't exist yet.

---

## Documentation map

| Document | Covers |
|----------|--------|
| [`docs/architecture.md`](docs/architecture.md) | Component diagrams for frontend, backend, inference and data planes |
| [`docs/deployment-gcp.md`](docs/deployment-gcp.md) | End-to-end GKE deployment walkthrough |
| [`docs/data-pipeline-gcp-migration.md`](docs/data-pipeline-gcp-migration.md) | Moving the Airflow pipeline onto GCP |
| [`docs/generator-gcp-deployment.md`](docs/generator-gcp-deployment.md) | Serving the Qwen architect on a GPU instance |
| [`docs/training/track-b-training-guide.md`](docs/training/track-b-training-guide.md) | Detailed Track B run-by-run training guide |
| [`frontend/README.md`](frontend/README.md) | Frontend structure, pages, state and API client |
| [`backend/README.md`](backend/README.md) | Control plane layout, config, migrations, tests |
| [`inference/README.md`](inference/README.md) | Both serving APIs and their contracts |
| [`data-pipeline/README.md`](data-pipeline/README.md) | All six dataset pipelines, data modes, DVC, bias detection |
| [`model-training/README.md`](model-training/README.md) | How the two tracks relate and how to run them |
| [`infra/terraform/README.md`](infra/terraform/README.md) | GCP modules, variables, outputs |

---

## Team

AutoMend was built by a team of graduate students at **Northeastern University**
as an end-to-end MLOps project. The work spans data engineering (six source
pipelines with validation, bias detection and versioning), model training (two
models on different architectures and training regimes), backend and frontend
product engineering, and production infrastructure (Helm, Terraform, CI/CD on
GCP).

Contributions are documented in the commit history. See
[CONTRIBUTING.md](CONTRIBUTING.md) for how the repo is organised and how to
work in it.

---

## License

[MIT](LICENSE)
