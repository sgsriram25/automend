# Track A — RoBERTa Anomaly Classifier (Trigger Engine)

Fine-tunes `roberta-base` to classify 5-minute windows of normalized
infrastructure logs into anomaly classes. The resulting checkpoint is what
[`inference/ClassifierModel`](../../inference/ClassifierModel) serves on
port 8001, and what the `WindowWorker` calls on every log window.

Input comes from the Track A combiner in
[`data-pipeline/src/combiner_track_a`](../../data-pipeline/src/combiner_track_a),
which merges the Alibaba Cluster Trace (DS1) and LogHub (DS2) pipelines into
**Format A**: a Parquet file with `sequence_ids` (`List[int]`) and `label` (`int`).

---

## Files

| File | Role |
|------|------|
| `dataset.py` | `TriggerEngineDataset`, stratified split, `WeightedRandomSampler` for class imbalance |
| `model.py` | RoBERTa + classification head, and `FocalLoss` |
| `train.py` | Training loop with MLflow tracking, checkpointing on best val F1 |
| `tune.py` | Bayesian hyperparameter sweep (Optuna TPE) over lr / batch size / weight decay |
| `validate.py` | Macro F1, per-class recall, confusion matrix, Fairlearn slice metrics |
| `smoke_mlflow.py` | Standalone check that MLflow logging works — not a pytest test |
| `smoke_train.py` | Standalone check that the training loop runs on 50 rows — not a pytest test |
| `track_A_combined.parquet` | Small committed sample of Format A so the scripts run out of the box |

> The two `smoke_*.py` files execute work at import time. They are deliberately
> **not** named `test_*.py` so that a bare `pytest` at the repo root doesn't
> kick off a training run during collection. Run them directly instead.

---

## Why Focal Loss

The label distribution is dominated by `Normal`. Plain cross-entropy converges
to a model that predicts `Normal` and scores well on accuracy while missing the
anomalies the Trigger Engine exists to catch. Focal Loss down-weights
well-classified examples:

```
FL(p) = -alpha * (1 - p)^gamma * log(p)
```

With `gamma = 2.0`, easy `Normal` predictions contribute almost nothing to the
gradient and training concentrates on the rare classes. `alpha` is derived
per-class from the observed label counts. The headline metrics are therefore
**macro F1** and **per-class recall**, not accuracy.

---

## Setup

```bash
cd model-training/track_a_classifier
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

For a CUDA build of PyTorch, install it from the PyTorch index first:

```bash
pip install torch --index-url https://download.pytorch.org/whl/cu121
pip install -r requirements.txt
```

Copy `../.env.example` to `../.env` if you want to point MLflow at a shared
tracking server; otherwise runs land in a local `mlruns/` directory.

---

## Running

```bash
# 1. Smoke-check the training loop (50 rows, randomly-initialised weights)
python smoke_train.py

# 2. Smoke-check MLflow logging
python smoke_mlflow.py

# 3. Train
python train.py

# 4. Bayesian hyperparameter sweep
python tune.py

# 5. Evaluate — macro F1, per-class recall, confusion matrix, bias slices
python validate.py
```

Outputs land in `outputs/` (gitignored):

```
outputs/
├── best_model.pt            # best checkpoint by val macro F1
├── training_results.json    # best config + metrics
├── confusion_matrix.png
└── bias_report.json         # Fairlearn MetricFrame across slices
```

View the MLflow UI:

```bash
mlflow ui --backend-store-uri file://$(pwd)/mlruns
# then open http://localhost:5000
```

---

## Hyperparameter search space

`tune.py` runs an Optuna TPE sampler (seeded at 42) over:

| Parameter | Range |
|-----------|-------|
| `lr` | 1e-5 → 5e-5 |
| `batch_size` | 16, 32, 64 |
| `weight_decay` | 0.01 → 0.1 |

On CPU the script caps the dataset at `CPU_SUBSET_SIZE = 50` rows and one trial
so it stays runnable without a GPU. Raise `n_trials` and remove the cap when
running on an accelerator.

---

## Serving the trained model

`inference/ClassifierModel` loads the checkpoint and exposes
`POST /predict_anomaly`. The serving layer maps the training classes onto a
wider 14-label operational taxonomy through a log-pattern refinement shim — see
[`backend/app/services/classifier_taxonomy.py`](../../backend/app/services/classifier_taxonomy.py)
and [`log_patterns.py`](../../backend/app/services/log_patterns.py).

---

## Known rough edges

- `dataset.py` declares `NUM_LABELS = 5` while `train.py`, `tune.py` and
  `validate.py` all pass `num_labels=6`. The training scripts win because they
  pass the value explicitly, but the constant in `dataset.py` is stale and
  should be reconciled before the next training run.
- `tune.py`'s docstring mentions Ray Tune; the implementation uses Optuna
  directly. Only Optuna is listed in `requirements.txt`.
