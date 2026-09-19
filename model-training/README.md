# Model Training

AutoMend runs two models. They are trained independently, from two different
outputs of the [data pipeline](../data-pipeline), and served by two different
services in [`inference/`](../inference).

| | Track A — Trigger Engine | Track B — Generative Architect |
|---|---|---|
| Directory | [`track_a_classifier/`](track_a_classifier) | [`track_b_architect/`](track_b_architect) |
| Base model | `roberta-base` | `Qwen2.5-1.5B-Instruct` |
| Task | Classify a 5-min log window into an anomaly class | Turn plain English + a tool registry into workflow JSON |
| Method | Full fine-tune, Focal Loss for class imbalance | QLoRA supervised fine-tuning, assistant-only loss |
| Input format | Format A — Parquet (`sequence_ids`, `label`) | Format B — ChatML JSONL |
| Source datasets | DS1 Alibaba, DS2 LogHub | DS3 StackOverflow, DS4 Synthetic, DS5 Glaive, DS6 The Stack |
| Combiner | `data-pipeline/src/combiner_track_a` | `data-pipeline/src/combiner_track_b` |
| Tracking | MLflow | Weights & Biases |
| Tuning | Optuna TPE sweep | W&B sweeps |
| Served by | `inference/ClassifierModel` (:8001) | `inference/GeneratorModel` (vLLM proxy) |

---

## Where the training data comes from

Both tracks consume the output of the Airflow DAGs in
[`data-pipeline/`](../data-pipeline). Run those first:

```bash
cd ../data-pipeline
docker compose up -d            # Airflow + Ray + Postgres
# trigger master_track_a and master_track_b from the Airflow UI
```

The combiners write to `data-pipeline/data/processed/`. Each training module
also ships a small committed sample so you can run the scripts end to end
without standing up Airflow first:

- `track_a_classifier/track_A_combined.parquet`
- `track_b_architect/data/splits/{train,val,test}.jsonl`

---

## Environment

Both tracks read credentials from a `.env` in this directory. Copy the template:

```bash
cp .env.example .env
```

W&B and MLflow are both optional — each track falls back to local logging if
its key is absent.

---

## Quick start

```bash
# Track A
cd track_a_classifier
pip install -r requirements.txt
python train.py

# Track B
cd ../track_b_architect
pip install -r requirements.txt
python scripts/run_split.py      # build train/val/test from the combiner output
python scripts/run_train.py      # auto-detects CUDA / MPS / CPU
python scripts/run_eval.py
```

Track B detects the compute device at startup and routes to the right backend:
bitsandbytes 4-bit + PEFT on CUDA, `mlx-lm` on Apple Silicon, fp32 on CPU. The
commands are identical on every platform — see
[`track_b_architect/README.md`](track_b_architect/README.md) for the full
matrix, and [`docs/training/track-b-training-guide.md`](../docs/training/track-b-training-guide.md)
for the detailed run-by-run guide.
