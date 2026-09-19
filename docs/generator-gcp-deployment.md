# Testing the Generator Model on GCP (vLLM + Fused Qwen2.5-1.5B)

This guide gets the fused model running on a Vertex AI Workbench GPU instance and walks you through testing it end-to-end.

---

## Current State (verified from terminal)

| Thing | Status |
|---|---|
| gcloud authenticated | `mail2sgsriram@gmail.com` on project `automend` |
| Docker installed locally | v29.1.3 + Compose v2.40.3 |
| GCP project | `automend` |
| Notebooks API | Already enabled — no action needed |
| Compute instances | None yet — need to create |
| Firewall rules for vLLM | None yet — need to create |
| Service account | `automend-trainer@automend.iam.gserviceaccount.com` |
| Service account keys | 2 keys exist (see Step 0) |
| Fused model in GCS | Confirmed at `gs://automend-model2/fused_model/fused_model/` |

---

## How It Actually Works

```
docker compose up
      │
      └── vllm/vllm-openai:latest  (startup.sh as entrypoint)
                │
                ├── /models/fused_model/config.json exists?
                │       YES → skip download, launch vLLM directly
                │       NO  → gcloud storage cp gs://automend-model2/fused_model/fused_model/
                │
                └── python -m vllm.entrypoints.openai.api_server
                      --model /models/fused_model
                      --dtype bf16
                      --gpu-memory-utilization 0.90
                      --max-model-len 2048
                      --port 8001
```

The `Dockerfile` is a placeholder — not used. The image is `vllm/vllm-openai:latest` defined in `docker-compose.yml`. The fused model does not exist locally — it lives in GCS.

**Confirmed model files in GCS:**
```
gs://automend-model2/fused_model/fused_model/
├── config.json
├── generation_config.json
├── chat_template.jinja
├── model.safetensors
├── model.safetensors.index.json
├── tokenizer.json
├── tokenizer_config.json
└── README.md
```

---

## Step 0 — Get the Service Account Key File

The service account already has **2 keys** registered in GCP:

| Key ID (first 8 chars) | Created | Expires |
|---|---|---|
| `09305722` | 2026-04-01 | **2026-04-17** (expires soon!) |
| `2a158eb6` | 2026-04-10 | Never |

**Use the key created on 2026-04-10** (`2a158eb6...`) — it does not expire.

The JSON file for this key would have been downloaded to your machine when it was created. Look for it in your Downloads folder or wherever you saved it. Rename it to `automend-trainer-key.json` and put it somewhere you can find it.

**If you no longer have the JSON file** (it cannot be re-downloaded from GCP — only a new one can be generated):
```bash
gcloud iam service-accounts keys create automend-trainer-key.json \
  --iam-account=automend-trainer@automend.iam.gserviceaccount.com \
  --project=automend
```

Verify it works:
```bash
gcloud auth activate-service-account \
  --key-file=automend-trainer-key.json

gcloud storage ls gs://automend-model2/fused_model/
# Expected: gs://automend-model2/fused_model/fused_model/
```

---

## Step 1 — Create a Vertex AI Workbench Instance

No instances exist yet. Use Vertex AI Workbench — it comes with NVIDIA drivers, Docker, NVIDIA Container Toolkit, and gcloud **pre-installed**.

Try zones in this order until one accepts. The error is instant when a zone is out:

```bash
# First choice — same region as GCS bucket (free egress)
gcloud workbench instances create automend-vllm \
  --location=us-central1-a \
  --machine-type=n1-standard-8 \
  --accelerator-type=NVIDIA_TESLA_T4 \
  --accelerator-core-count=1 \
  --project=automend
```

If `us-central1-a` is full, try these (all confirmed available in this project):

```bash
# us-central1-b
gcloud workbench instances create automend-vllm \
  --location=us-central1-b \
  --machine-type=n1-standard-8 \
  --accelerator-type=NVIDIA_TESLA_T4 \
  --accelerator-core-count=1 \
  --project=automend

# us-central1-c
gcloud workbench instances create automend-vllm \
  --location=us-central1-c \
  --machine-type=n1-standard-8 \
  --accelerator-type=NVIDIA_TESLA_T4 \
  --accelerator-core-count=1 \
  --project=automend

# us-east1-c
gcloud workbench instances create automend-vllm \
  --location=us-east1-c \
  --machine-type=n1-standard-8 \
  --accelerator-type=NVIDIA_TESLA_T4 \
  --accelerator-core-count=1 \
  --project=automend

# europe-west1-b
gcloud workbench instances create automend-vllm \
  --location=europe-west1-b \
  --machine-type=n1-standard-8 \
  --accelerator-type=NVIDIA_TESLA_T4 \
  --accelerator-core-count=1 \
  --project=automend
```

Wait for it to become ACTIVE (3–5 minutes):
```bash
gcloud workbench instances describe automend-vllm \
  --location=<ZONE-THAT-WORKED> \
  --project=automend \
  --format='get(state)'
```

---

## Step 2 — Open Firewall Ports

No vLLM firewall rules exist yet. Create them now:

```bash
gcloud compute firewall-rules create allow-vllm \
  --allow=tcp:8001 \
  --network=default \
  --project=automend

gcloud compute firewall-rules create allow-vllm-proxy \
  --allow=tcp:8002 \
  --network=default \
  --project=automend
```

---

## Step 3 — Get VM IP and Copy the Key

```bash
# Get external IP
gcloud compute instances list \
  --filter="name=automend-vllm" \
  --format="table(name, zone, networkInterfaces[0].accessConfigs[0].natIP)" \
  --project=automend
```

Save the IP — referred to as `<VM-IP>` from here on.

```bash
# Auto-detect zone and copy the key
ZONE=$(gcloud compute instances list \
  --filter="name=automend-vllm" \
  --format="get(zone)" \
  --project=automend | awk -F/ '{print $NF}')

gcloud compute scp automend-trainer-key.json \
  automend-vllm:~/automend-trainer-key.json \
  --zone=$ZONE --project=automend
```

---

## Step 4 — SSH Into the Instance

```bash
gcloud compute ssh automend-vllm --zone=$ZONE --project=automend
```

Or open [Vertex AI → Workbench](https://console.cloud.google.com/vertex-ai/workbench) in the GCP Console → click `automend-vllm` → **Open JupyterLab** → terminal icon.

**All steps below run inside this SSH/terminal session.**

---

## Step 5 — Quick Verification (3 Commands)

```bash
# GPU visible
nvidia-smi

# Docker works
docker --version && docker compose version

# Docker can see the GPU
docker run --rm --gpus all nvidia/cuda:12.1-base-ubuntu22.04 nvidia-smi
```

If the last command fails:
```bash
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
```

---

## Step 6 — Verify GCS Access

```bash
gcloud auth activate-service-account \
  --key-file=~/automend-trainer-key.json

gcloud storage ls gs://automend-model2/fused_model/fused_model/
```

Expected:
```
gs://automend-model2/fused_model/fused_model/README.md
gs://automend-model2/fused_model/fused_model/chat_template.jinja
gs://automend-model2/fused_model/fused_model/config.json
gs://automend-model2/fused_model/fused_model/model.safetensors
gs://automend-model2/fused_model/fused_model/tokenizer.json
...
```

If you get `403 AccessDenied`, the key file is wrong. Re-generate one (Step 0).

---

## Step 7 — Clone the Repo and Configure .env

```bash
cd ~
git clone <your-repo-url> Automend_Backend
cd Automend_Backend/GeneratorModel

cp .env.example .env
nano .env
```

Set it to (replace `<your-username>` with the output of `whoami`):

```
GOOGLE_APPLICATION_CREDENTIALS=/home/<your-username>/automend-trainer-key.json
HF_TOKEN=
```

Save: `Ctrl+O` then `Ctrl+X`.

Verify the path resolves:
```bash
ls -la $(grep GOOGLE_APPLICATION_CREDENTIALS .env | cut -d= -f2)
```

Must print the key file. If "No such file" — the path in `.env` is wrong.

---

## Step 8 — Download the Fused Model

Pre-download the model before starting Docker. `startup.sh` detects `config.json` and skips the GCS download entirely — faster startup and no gcloud-in-container issues.

```bash
mkdir -p ~/Automend_Backend/GeneratorModel/models/fused_model

# Note the path: fused_model/fused_model/ (double nested in GCS)
gcloud storage cp -r gs://automend-model2/fused_model/fused_model/ \
  ~/Automend_Backend/GeneratorModel/models/fused_model/

# Verify
ls ~/Automend_Backend/GeneratorModel/models/fused_model/
```

Expected output:
```
README.md  chat_template.jinja  config.json  generation_config.json
model.safetensors  model.safetensors.index.json  tokenizer.json  tokenizer_config.json
```

`config.json` must be present — `startup.sh` checks for this exact file.

---

## Step 9 — Start vLLM

```bash
cd ~/Automend_Backend/GeneratorModel

chmod +x startup.sh

# Pull the image first (~10 GB, one-time)
docker pull vllm/vllm-openai:latest

# Start
docker compose up
```

Since the model is already downloaded, you should see:

```
vllm-generator  | Cache hit: /models/fused_model/config.json exists, skipping download.
vllm-generator  | INFO:     Loading model weights...
vllm-generator  | INFO:     GPU blocks: 938, CPU blocks: 512
vllm-generator  | INFO:     Application startup complete.
vllm-generator  | INFO:     Uvicorn running on http://0.0.0.0:8001
```

**Time to ready:** ~3–5 min first run (image pull done + GPU load). ~30 sec after that.

Run detached:
```bash
docker compose up -d
docker compose logs -f vllm-generator
```

---

## Step 10 — Test the Model

### Health check
```bash
# From the VM
curl http://localhost:8001/health
# Expected: {"status":"ok"}

# From your local machine
curl http://<VM-IP>:8001/health
```

### Smoke test
```bash
cd ~/Automend_Backend/GeneratorModel
pip install requests
python3 tests/smoke_test.py
```

Expected:
```
[PASS] HTTP status: 200
[PASS] choices array present (1 item(s))
[PASS] assistant content is valid JSON
[PASS] JSON contains workflow.steps

All checks passed.
```

### Manual curl — test any incident

```bash
curl -X POST http://localhost:8001/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "/models/fused_model",
    "messages": [
      {
        "role": "system",
        "content": "You are AutoMend. Available tools: scale_deployment, restart_rollout, undo_rollout, send_notification, request_approval, trigger_webhook. Respond ONLY with a valid JSON workflow."
      },
      {
        "role": "user",
        "content": "Memory leak in recommendation-pod, memory at 92% and climbing."
      }
    ],
    "temperature": 0.0,
    "max_tokens": 512
  }'
```

**`model` must be exactly `/models/fused_model`** — anything else returns HTTP 404.

Try other incidents:
```
"Fraud model p99 latency spiked to 3.1 seconds, currently 2 replicas."
"New fraud model v2 is returning 500 errors on 30% of requests, was fine on v1."
"Feature drift detected in transaction_amount — KL divergence above threshold."
"recommendation-service pod OOMKilled twice in the last 10 minutes."
```

---

## Step 11 — Test Through the Validation Proxy (Optional)

On your **local machine** (the proxy is already running or start it with):

```bash
cd Automend_Backend/GeneratorModel/generatorModelAPI

# Windows PowerShell
$env:VLLM_URL = "http://<VM-IP>:8001"
# Linux/macOS
export VLLM_URL=http://<VM-IP>:8001

uvicorn app.main:app --host 0.0.0.0 --port 8002 --reload
```

Test:
```bash
curl -X POST http://localhost:8002/generate_workflow \
  -H "Content-Type: application/json" \
  -d '{
    "user_message": "Fraud model latency spike — p99 at 3.1 seconds",
    "system_context": "Namespace: production, Deployment: fraud-model-v2, Current replicas: 2"
  }'
```

Expected:
```json
{
  "success": true,
  "workflow": {
    "workflow": {
      "steps": [
        {"step_id": 1, "tool": "send_notification", "params": {"channel": "...", "message": "...", "severity": "warning"}},
        {"step_id": 2, "tool": "scale_deployment", "params": {"namespace": "production", "deployment_name": "fraud-model-v2", "replicas": 4}}
      ]
    }
  },
  "error": null,
  "details": null,
  "raw_output": null
}
```

---

## Stopping and Restarting

```bash
# Stop the container (VM stays running, model stays cached in models/)
docker compose down

# Start again — instant, skips GCS download
docker compose up -d

# Stop the VM to save money (disk and model cache preserved)
gcloud workbench instances stop automend-vllm \
  --location=<ZONE> --project=automend

# Start the VM again
gcloud workbench instances start automend-vllm \
  --location=<ZONE> --project=automend
# SSH back in, then:
cd ~/Automend_Backend/GeneratorModel && docker compose up -d
```

---

## Troubleshooting

**`ZONE_RESOURCE_POOL_EXHAUSTED` during instance creation**
Try the next zone. Confirmed available zones for this project: `us-central1-a/b/c/f`, `us-east1-b/c/d`, `europe-west1-b/c/d`, `asia-east1-a/c`.

**`nvidia-smi` works but Docker GPU test fails**
```bash
sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker
```

**`403 AccessDenied` on GCS**
The key file is wrong or expired. Key `09305722` expires 2026-04-17 — use the `2a158eb6` key instead. If you lost the JSON, generate a new key (Step 0).

**GCS download puts files in wrong location**
The model is double-nested in GCS: `fused_model/fused_model/`. Always use the full path:
```bash
gcloud storage cp -r gs://automend-model2/fused_model/fused_model/ \
  ~/Automend_Backend/GeneratorModel/models/fused_model/
```
After download, `config.json` must be directly inside `models/fused_model/`, not in a subdirectory.

**`404` from vLLM**
`model` must be exactly `/models/fused_model`.

**`CUDA out of memory`**
Edit `startup.sh` — change `--gpu-memory-utilization 0.90` to `0.80`:
```bash
nano startup.sh
docker compose down && docker compose up -d
```

**Container exits immediately**
```bash
docker compose logs vllm-generator
```
Common causes:
- `startup.sh` not executable → `chmod +x startup.sh`
- `.env` path wrong → `ls -la $(grep GOOGLE_ .env | cut -d= -f2)`
- `config.json` not in `models/fused_model/` → re-run Step 8

**Port 8001 unreachable from local machine**
```bash
gcloud compute firewall-rules list --project=automend
```
If `allow-vllm` is missing, re-run Step 2.

---

## Cost Reference

| Resource | Cost |
|---|---|
| T4 Workbench (`n1-standard-8` + T4) | ~$0.95/hour |
| Persistent disk (default ~100 GB SSD) | ~$17/month |
| GCS download from `us-central1` (same region) | Free |

Stop the instance when not testing — disk and model cache are preserved.
