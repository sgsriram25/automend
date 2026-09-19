# AutoMend Track B — Model 2 Training Pipeline

> **Part of AutoMend** — an end-to-end MLOps platform for anomaly detection (Track A) and generative workflow remediation (Track B).
> This module covers **Track B**: fine-tuning Qwen2.5-1.5B-Instruct to generate structured JSON remediation workflows from MLOps incident descriptions.

---

## Table of Contents

**Setup**
1. [What This Pipeline Does](#1-what-this-pipeline-does)
2. [Phase Roadmap](#2-phase-roadmap)
3. [Multi-Device Architecture](#3-multi-device-architecture)
4. [Complete Folder Structure](#4-complete-folder-structure)
5. [Prerequisites by Platform](#5-prerequisites-by-platform)
6. [Environment Setup](#6-environment-setup)
7. [CUDA Blackwell Note (RTX 50xx)](#7-cuda-blackwell-note-rtx-50xx)
8. [Data Pipeline Dependency](#8-data-pipeline-dependency)

**Phase 1 — Baseline Training Pipeline**
9. [Create Splits](#9-create-splits)
10. [Train](#10-train)
11. [Validate](#11-validate)
12. [Test Set Evaluation](#12-test-set-evaluation)
13. [Model & LoRA Architecture](#13-model--lora-architecture)
14. [Training Details by Backend](#14-training-details-by-backend)
15. [Phase 1 Metrics](#15-phase-1-metrics)

**Phase 2 — Structured + Functional Correctness**
16. [Phase 2A — Pydantic Schema Validation](#16-phase-2a--pydantic-schema-validation)
17. [Phase 2B — Field-Level Correctness](#17-phase-2b--field-level-correctness)
18. [Phase 2C — Parameter Validation](#18-phase-2c--parameter-validation)
19. [Phase 2D — Aggregation & Reporting](#19-phase-2d--aggregation--reporting)
20. [Running Phase 2](#20-running-phase-2)
21. [Phase 2 Metrics Reference](#21-phase-2-metrics-reference)

**Phase 2.5 — Gold Benchmark + Error Taxonomy**
22. [Build the Benchmark](#22-build-the-benchmark)
23. [Error Taxonomy](#23-error-taxonomy)
24. [Score a Checkpoint](#24-score-a-checkpoint)

**Phase 2.75 — Hyperparameter Sweep**
25. [Initialize the Sweep](#25-initialize-the-sweep)
26. [Run Sweep Trials](#26-run-sweep-trials)
27. [Rank the Trials](#27-rank-the-trials)
28. [Sweep Results](#28-sweep-results)

**Phase 3 — Robustness & Slice Evaluation**
29. [Run the Robustness Test](#29-run-the-robustness-test)
30. [Perturbation Types](#30-perturbation-types)
31. [Slice Dimensions](#31-slice-dimensions)
32. [Phase 3 Output Files](#32-phase-3-output-files)
33. [Phase 3 Results](#33-phase-3-results)

**Reference**
34. [Configuration Reference](#34-configuration-reference)
35. [Weights & Biases Tracking](#35-weights--biases-tracking)
36. [Complete Output Structure](#36-complete-output-structure)
37. [Sample Results](#37-sample-results)
38. [Known Issues & Fixes Applied](#38-known-issues--fixes-applied)
39. [Known Gaps & Planned Work](#39-known-gaps--planned-work)
40. [Reproducing the Smoke Test (CUDA)](#40-reproducing-the-smoke-test-cuda)
41. [Reproducing on Apple Silicon (MPS)](#41-reproducing-on-apple-silicon-mps)
42. [Full Training Run](#42-full-training-run)
43. [Troubleshooting](#43-troubleshooting)

---

## 1. What This Pipeline Does

AutoMend Track B trains a small generative model to read an MLOps incident description (with available tools provided as system context) and produce a structured JSON remediation workflow in one of two shapes:

```json
// Shape A — Tool call workflow
{
  "workflow": {
    "steps": [
      { "tool": "restart_pod",  "params": { "namespace": "prod", "pod": "inference-worker-7" } },
      { "tool": "scale_service","params": { "service": "inference-worker", "replicas": 3 } }
    ]
  }
}

// Shape B — Refusal (no applicable tool)
{
  "workflow": { "steps": [] },
  "message": "I'm sorry, I cannot assist with that using the available tools."
}
```

The pipeline fine-tunes **Qwen2.5-1.5B-Instruct** with **QLoRA** on the Track B combined dataset. Only assistant tokens contribute to the training loss — system and user tokens are masked to `-100`.

---

## 2. Phase Roadmap

```
Phase 1    Baseline pipeline      Train / val / test split, QLoRA fine-tune, 9 JSON structural metrics
Phase 2    Correctness            Pydantic schema, field-level, parameter validation (54 metrics total)
Phase 2.5  Benchmark + taxonomy   30 locked gold questions, 9-category error labels
Phase 2.75 Hyperparameter tuning  W&B Bayesian sweep, 21 trials, best checkpoint at 96.7%
Phase 3    Robustness + slices    5 perturbation types, 4 slice dimensions, failure logging
```

Each phase builds on the previous. You must complete Phase 1 before Phase 2, and have a scored checkpoint before running Phase 2.5+.

---

## 3. Multi-Device Architecture

Device detection at startup routes to the correct backend automatically. The same commands work on all platforms.

```
detect_device()  →  "cuda"  /  "mps"  /  "cpu"
                         │           │          │
                   ┌─────┘     ┌─────┘    ┌─────┘
                   ▼           ▼          ▼
             HF Backend   MLX Backend  HF Backend
             (bitsandbytes (mlx-lm     (fp32,
              4-bit NF4,   Metal GPU,  no quant,
              PEFT LoRA,   native      very slow)
              HF Trainer)  quant+lora)
```

|  | CUDA (NVIDIA) | MPS (Apple Silicon) | CPU |
|--|--|--|--|
| Platforms | Windows, Linux | macOS M1/M2/M3/M4 | Any |
| Quantization | 4-bit NF4 via bitsandbytes | Native via mlx-lm Metal | None (fp32) |
| LoRA framework | PEFT | mlx-lm built-in | PEFT |
| Training engine | HuggingFace Trainer | `mlx_lm.lora` subprocess | HuggingFace Trainer |
| Inference engine | HF `model.generate()` | `mlx_lm.generate()` | HF `model.generate()` |
| Mixed precision | bf16 (Ampere+) or fp16 | Not applicable (Metal) | fp32 |
| VRAM / RAM needed | ~4 GB (4-bit) | ~6 GB unified RAM | ~6 GB system RAM |

> **Why MLX on Apple Silicon?** `bitsandbytes` implements CUDA C++ kernels — they cannot run on Apple Metal. MLX is Apple's open-source ML framework for M-series chips with native 4-bit quantization, LoRA training, and inference. GGUF is inference-only (llama.cpp / Ollama) and cannot train.

---

## 4. Complete Folder Structure

```
track_b_architect/
│
├── configs/
│   ├── data/track_b_chatml.yaml          # Data paths, ratios, sample caps
│   ├── model/qwen_baseline.yaml          # Model name, quantization, LoRA targets
│   ├── model/qwen_3b_baseline.yaml       # 3B scale-up model config
│   ├── train/qlora_sft.yaml              # LR, epochs, batch, LoRA r/alpha
│   ├── eval/json_eval.yaml               # max_new_tokens, temperature, split name
│   ├── sweep/wandb_sweep.yaml            # Bayesian sweep — 10 params, objective
│   └── robustness/robustness.yaml        # Perturbation parameters reference
│
├── scripts/
│   ├── run_split.py                      # Create train/val/test splits
│   ├── run_train.py                      # Train (auto-detects device)
│   ├── run_eval.py                       # Evaluate on val set
│   ├── run_test.py                       # Final evaluation on test set
│   ├── build_benchmark.py                # Phase 2.5: build locked gold benchmark
│   ├── run_benchmark.py                  # Phase 2.5: score checkpoint vs benchmark
│   ├── run_sweep.py                      # Phase 2.75: single W&B sweep trial
│   └── run_robustness.py                 # Phase 3: robustness + slice eval
│
├── src/
│   ├── utils/
│   │   ├── device.py                     # ★ Device detection & per-device config
│   │   ├── config.py                     # YAML loader
│   │   ├── seed.py                       # Reproducible seeding
│   │   ├── io.py                         # Atomic file I/O
│   │   └── paths.py                      # Paths constants
│   │
│   ├── data/
│   │   ├── dataset_contract.py           # ChatML schema validation
│   │   ├── load_jsonl.py                 # JSONL loader with malformed-row handling
│   │   ├── split_data.py                 # Train/val/test splitter + stratification
│   │   ├── dataset_builder.py            # ChatMLSupervisedDataset (torch Dataset)
│   │   └── collators.py                  # AssistantOnlyCollator (loss masking)
│   │
│   ├── model/
│   │   ├── load_tokenizer.py             # Tokenizer loader
│   │   ├── load_qwen.py                  # Model loader (CUDA/CPU only)
│   │   └── lora_factory.py               # PEFT LoRA attachment (CUDA/CPU only)
│   │
│   ├── train/
│   │   ├── train_loop.py                 # ★ Orchestrator — dispatches to HF or MLX
│   │   ├── trainer_factory.py            # HF TrainingArguments + Trainer builder
│   │   ├── mlx_train.py                  # ★ MLX backend: data prep + training + inference
│   │   └── callbacks.py                  # Custom Trainer callbacks
│   │
│   ├── schemas/
│   │   └── workflow_schema.py            # Pydantic models for output contract (Phase 2A)
│   │
│   ├── eval/
│   │   ├── generator.py                  # ★ Device-aware inference (HF or MLX)
│   │   ├── metrics_json.py               # Phase 1: 9 JSON structural quality metrics
│   │   ├── metrics_schema.py             # Phase 2A: Pydantic schema validation
│   │   ├── metrics_fields.py             # Phase 2B: Field-level correctness
│   │   ├── context_tool_parser.py        # Phase 2C: Extract tool schemas from system msgs
│   │   ├── metrics_params.py             # Phase 2C: Parameter validation metrics
│   │   ├── metrics_aggregator.py         # Phase 2D: Unified pipeline — all phases
│   │   ├── error_taxonomy.py             # Phase 2.5: 9-category failure labeling
│   │   ├── save_reports.py               # Save metrics, markdown, error samples
│   │   └── evaluator.py                  # Full eval pipeline orchestrator
│   │
│   ├── robustness/                       # Phase 3
│   │   ├── perturbations.py              # 5 perturbation functions
│   │   ├── slice_eval.py                 # Slice grouping + per-slice metrics
│   │   └── robustness_runner.py          # Robustness evaluation orchestrator
│   │
│   ├── test/run_testset.py               # Test set eval wrapper
│   │
│   └── tracking/
│       ├── wandb_logger.py               # W&B logging (graceful degradation)
│       └── artifact_logger.py            # Local run archive
│
├── data/
│   ├── splits/
│   │   ├── train.jsonl                   # Training split
│   │   ├── val.jsonl                     # Validation split
│   │   ├── test.jsonl                    # Test split (held-out)
│   │   └── split_summary.json
│   └── benchmarks/
│       ├── gold_benchmark.jsonl          # Phase 2.5: 30 locked questions
│       └── gold_benchmark_manifest.json  # Curation metadata + lock warning
│
└── outputs/
    ├── checkpoints/
    │   ├── best_model/                   # Final checkpoint / adapter
    │   └── sweeps/                       # Per-sweep-trial checkpoints
    │
    └── reports/
        ├── val/                          # Validation reports
        ├── test/                         # Test reports
        ├── benchmark/                    # Phase 2.5 benchmark reports
        ├── sweeps/                       # Phase 2.75 sweep trial reports
        └── robustness/                   # Phase 3 robustness reports
```

Files marked ★ are where device dispatch logic lives.

---

## 5. Prerequisites by Platform

### CUDA — Windows / Linux (NVIDIA GPU)

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.12 | conda env `mlops_project_model` |
| CUDA toolkit | 12.8 | Required for Blackwell (RTX 50xx) |
| PyTorch | nightly cu128 | See §7 for Blackwell GPUs |
| bitsandbytes | ≥ 0.43 | Quantization kernels |
| PEFT | ≥ 0.10 | LoRA adapter management |
| HuggingFace Transformers | ≥ 4.40 | Training + inference |

### MPS — macOS Apple Silicon (M1/M2/M3/M4)

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.12 | conda env `mlops_project_model` |
| macOS | 13.5+ | Required for MLX Metal support |
| PyTorch | ≥ 2.1 | Device detection only |
| mlx | ≥ 0.16 | Apple's ML framework |
| mlx-lm | ≥ 0.19 | LLM LoRA training + inference |
| HuggingFace Transformers | ≥ 4.40 | Tokenizer loading only |

### CPU — Any platform

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.12 | |
| PyTorch | ≥ 2.1 | CPU-only build is fine |
| HuggingFace Transformers | ≥ 4.40 | |

> CPU training is ~100x slower than CUDA. Use only for debugging.

---

## 6. Environment Setup

### CUDA — Windows / Linux

```bash
conda activate mlops_project_model
pip install -r requirements.txt
```

**HuggingFace login** (needed to download Qwen):
```bash
huggingface-cli login
```

**W&B setup** — copy `.env.example` and fill in credentials:
```bash
cp AutoMend/.env.example AutoMend/.env
# Set in .env:
#   WANDB_API_KEY=your_key     ← from wandb.ai/settings
#   WANDB_PROJECT=automend-model2
#   WANDB_ENTITY=your_username_or_team
```

`run_train.py` loads `.env` automatically — no manual `wandb login` needed.

### MPS — macOS Apple Silicon

```bash
conda activate mlops_project_model

# Base dependencies
pip install torch transformers accelerate pyyaml loguru wandb numpy pytest

# MLX backend
pip install mlx mlx-lm

# Verify MLX sees the GPU
python -c "import mlx.core as mx; print(mx.default_device())"
# Expected: Device(gpu, 0)
```

> You do **not** need `bitsandbytes`, `peft`, or `trl` on Apple Silicon.

### CPU

```bash
conda activate mlops_project_model
pip install torch transformers accelerate peft pyyaml loguru wandb numpy pytest
```

---

## 7. CUDA Blackwell Note (RTX 50xx)

> Skip if you don't have an RTX 5070/5080/5090.

Blackwell GPUs use sm_120 which is unsupported by stable PyTorch (cu126). You will see:
```
CUDA error: no kernel image is available for execution on the device
```

**Fix — install PyTorch nightly cu128 first:**
```bash
pip install --pre torch torchvision torchaudio \
  --index-url https://download.pytorch.org/whl/nightly/cu128

pip install bitsandbytes --upgrade
pip install transformers peft trl accelerate pyyaml loguru wandb numpy pytest
```

**Verify:**
```bash
python -c "import torch; print(torch.cuda.get_device_name(0)); print(torch.cuda.is_available())"
# Expected: NVIDIA GeForce RTX 5070 Laptop GPU / True
```

---

## 8. Data Pipeline Dependency

This module consumes:
```
AutoMend/data/processed/track_B_combined.jsonl   ← required input (5,118 samples)
```

Produced by the AutoMend combiner (ds3 + ds4 + ds5 + ds6). If missing:
```bash
python -c "from src.combiner_track_b.combine import combine_track_b; combine_track_b()"
```

**Sample format:**
```json
{
  "messages": [
    { "role": "system",    "content": "You are a helpful assistant. Available tools: ..." },
    { "role": "user",      "content": "The pod is stuck in CrashLoopBackOff after deploy." },
    { "role": "assistant", "content": "{\"workflow\": {\"steps\": [...]}}" }
  ],
  "metadata": { "source_dataset": "ds5", "task_type": "tool_call" }
}
```

---

---

# Phase 1 — Baseline Training Pipeline

---

## 9. Create Splits

```bash
python scripts/run_split.py --config configs/data/track_b_chatml.yaml
```

Creates `data/splits/train.jsonl`, `val.jsonl`, `test.jsonl`, and `split_summary.json`.

**Expected output (full dataset):**
```
Split result → train: 4094, val: 511, test: 513  (total: 5118)
```

**For a quick smoke test**, set caps in `configs/data/track_b_chatml.yaml`:
```yaml
max_train_samples: 200
max_val_samples:    50
max_test_samples:   50
```

---

## 10. Train

```bash
python scripts/run_train.py \
  --data-config  configs/data/track_b_chatml.yaml \
  --model-config configs/model/qwen_baseline.yaml \
  --train-config configs/train/qlora_sft.yaml
```

**What happens automatically by device:**

| Step | CUDA | MPS | CPU |
|---|---|---|---|
| Tokenizer | HF AutoTokenizer | HF AutoTokenizer | HF AutoTokenizer |
| Data prep | ChatMLSupervisedDataset | MLX chat JSONL conversion | ChatMLSupervisedDataset |
| Model load | Qwen + 4-bit NF4 | mlx-lm loads base model | Qwen fp32 |
| LoRA attach | PEFT | mlx-lm built-in | PEFT |
| Training | HuggingFace Trainer | `mlx_lm.lora` subprocess | HuggingFace Trainer |
| Precision | bf16 / fp16 | Metal (MLX) | fp32 |
| Adapter saved | `best_model/` PEFT format | `best_model/` MLX format | `best_model/` PEFT format |

**CLI overrides:**
```bash
python scripts/run_train.py \
  --data-config  configs/data/track_b_chatml.yaml \
  --model-config configs/model/qwen_baseline.yaml \
  --train-config configs/train/qlora_sft.yaml \
  --epochs 3 --lr 2e-4 --batch-size 2
```

---

## 11. Validate

```bash
python scripts/run_eval.py \
  --config     configs/eval/json_eval.yaml \
  --checkpoint outputs/checkpoints/best_model
```

Saves to `outputs/reports/val/`:

| File | Contents |
|---|---|
| `metrics.json` | All Phase 1–2C metrics as a flat dict |
| `metrics_summary.md` | Human-readable per-phase Markdown tables |
| `sample_outputs.json` | Generated vs reference pairs |
| `error_samples.json` | Samples where JSON parse failed |
| `param_errors.json` | Steps that failed parameter validation |
| `validation_predictions.jsonl` | Full prediction log |

---

## 12. Test Set Evaluation

```bash
python scripts/run_test.py \
  --config     configs/eval/json_eval.yaml \
  --checkpoint outputs/checkpoints/best_model
```

> Run **once only**, after all hyperparameter decisions are final. Never use test results to guide tuning.

---

## 13. Model & LoRA Architecture

### Base Model

| Property | Value |
|---|---|
| Model | Qwen2.5-1.5B-Instruct |
| Total parameters | ~907M |
| Context window | 32,768 tokens (capped at 2,048 during training) |
| HuggingFace ID | `Qwen/Qwen2.5-1.5B-Instruct` |

### LoRA Configuration

| Property | CUDA / CPU (PEFT) | MPS (mlx-lm) |
|---|---|---|
| Rank (r) | 16 (sweep winner) | 16 |
| Alpha (α) | 32 | 32 |
| Dropout | 0.05 | 0.05 |
| Layers trained | Last 16 of 28 (layers 12–27) | Last 16 of 28 |
| Target modules | `q_proj`, `k_proj`, `v_proj`, `o_proj`, `gate_proj`, `up_proj`, `down_proj` | All projection layers |
| Trainable params | ~42M (~2.7% of 1.55B) | ~42M (approx.) |

### Loss Masking (CUDA / CPU)

`AssistantOnlyCollator` sets `labels = -100` for all system and user tokens. Only assistant response tokens contribute to cross-entropy loss. On MPS, `mlx_lm.lora` handles this internally.

---

## 14. Training Details by Backend

### CUDA / CPU — HuggingFace Trainer

1. Tokenize with `apply_chat_template()`, truncate/pad to 2,048
2. `AssistantOnlyCollator` masks non-assistant tokens to -100
3. AdamW + cosine LR schedule + 5% warmup
4. bitsandbytes 4-bit NF4 quantization (CUDA only)
5. Best checkpoint restored by eval_loss at end of training

**Smoke test results (200 samples, 1 epoch, CUDA RTX 5070):**

| Step | Loss | LR |
|---|---|---|
| 10 | 0.578 | 1.58e-4 |
| 20 | 0.428 | 3.17e-5 |

### MPS — mlx-lm

1. `prepare_mlx_data()` copies splits to `outputs/checkpoints/mlx_data/` in MLX chat format
2. `build_mlx_lora_config()` writes a YAML config for `mlx_lm.lora`
3. `python -m mlx_lm lora --config mlx_lora_config.yaml` runs on Metal GPU
4. Adapter saved to `outputs/checkpoints/best_model/` in MLX format

---

## 15. Phase 1 Metrics

Evaluation runs four phases automatically. Results in `outputs/reports/val/metrics.json`.

### Phase 1 — JSON Structural Quality (9 metrics)

| Metric | Smoke Test Result | Interpretation |
|---|---|---|
| Non-empty output rate | 100% | Model always produces output |
| Starts with `{` or `[` | 100% | JSON structure always initiated |
| Ends with `}` or `]` | 98% | 1 sample slightly truncated |
| JSON parse success rate | **96%** | 48/50 outputs are valid JSON |
| Malformed JSON rate | 4% | 2 samples: unclosed strings |
| Truncation rate | 2% | 1 sample hit max token limit |
| Quote balance rate | 98% | Strings properly closed |
| Brace balance rate | 94% | Nested braces mostly balanced |
| Average output length | 392 chars | |

---

---

# Phase 2 — Structured + Functional Correctness

Phase 1 confirmed the model produces valid JSON (96% parse rate). Phase 2 checks whether that JSON is **correct** — right structure, right fields, right parameter values.

```
Phase 1  → Did the JSON parse?
Phase 2A → Is the JSON the right shape/structure?
Phase 2B → Are the field values meaningful?
Phase 2C → Are the tool parameters valid against the tool's schema?
Phase 2D → Aggregate + report all phases together
```

---

## 16. Phase 2A — Pydantic Schema Validation

### Purpose

Validates every parsed output against the expected output contract. Catches structural failures that `json.loads()` silently accepts: missing `workflow` key, `steps` that isn't a list, steps missing `tool` or `params`, wrong field types, unexpected extra keys.

### Two valid output shapes

| Shape | When | Required fields |
|---|---|---|
| `ToolWorkflowResponse` | Model calls a tool | `workflow.steps` non-empty, no `message` |
| `MessageWorkflowResponse` | No applicable tool | `workflow.steps` empty, `message` non-empty string |

Both shapes are defined in `src/schemas/workflow_schema.py` using Pydantic v2 with `extra="forbid"` — any unexpected field is a schema violation.

### Metrics produced

| Metric | Description |
|---|---|
| `schema_valid_rate` | Fraction passing full Pydantic validation |
| `correct_shape_rate` | Fraction where generated shape matches reference shape |
| `extra_fields_rate` | Fraction with unexpected extra keys at any level |
| `wrong_type_rate` | Fraction where any field has the wrong Python type |

### Baseline results (50 val samples)

| Metric | Value |
|---|---|
| `schema_valid_rate` | 94% |
| `correct_shape_rate` | 90% |
| `extra_fields_rate` | 0% |
| `wrong_type_rate` | 0% |

Key finding: 1 step had `tool` but no `params` key at all — invisible to Phase 1.

---

## 17. Phase 2B — Field-Level Correctness

### Purpose

For each field in a schema-valid output, checks that the **value** is meaningful — not just present and correctly typed. Catches empty tool names, missing params, wrong step counts.

### Checks performed

| Check | Applicable to |
|---|---|
| `tool_name_nonempty_rate` | All steps in tool-shape predictions |
| `params_nonempty_rate` | All steps in tool-shape predictions |
| `steps_count_match_rate` | All predictions where both sides parse |
| `message_nonempty_rate` | Message-shape predictions only |
| `steps_is_list_rate` | All parseable predictions |

### Baseline results (50 val samples)

| Metric | Value | Denominator |
|---|---|---|
| `tool_name_nonempty_rate` | 100% | 57 steps |
| `params_nonempty_rate` | 93% | 57 steps |
| `steps_count_match_rate` | **87.5%** | 48 pairs |
| `message_nonempty_rate` | 100% | 18 responses |
| `steps_is_list_rate` | 100% | 48 parseable |

Key finding: 87.5% step count match. The remaining ~12.5% over-call (generate 2 steps when 1 is correct) — this resolves with full dataset training.

---

## 18. Phase 2C — Parameter Validation

### Purpose

For each generated tool step, validates parameters against the tool's own schema. Catches missing required params, unexpected extra params, and type mismatches.

### Design: no hardcoded tools

Tools are provided at runtime via each sample's system message — never hardcoded. `context_tool_parser.py` extracts schemas per-sample so validation uses exactly the tool context the model saw during generation.

System message formats handled:

| Format | Example |
|---|---|
| Names only | `Available Tools: scale_service, restart_pod` |
| Simple list | `Available Tools: {"calc_tip": {"parameters": ["amount"], "required": ["amount"]}}` |
| JSON Schema | `Available Tools: {"get_weather": {"parameters": {"properties": {"city": {"type": "string"}}, "required": ["city"]}}}` |
| Empty | `Available Tools: {}` |

Steps without an extractable schema are **skipped** (not penalised) and tracked via `param_schema_coverage_rate`.

### Type checking map

| JSON Schema type | Python type checked |
|---|---|
| `"string"` | `str` |
| `"number"` | `int` or `float` |
| `"integer"` | `int` (not bool) |
| `"boolean"` | `bool` |
| `"array"` | `list` |
| `"object"` | `dict` |

### Baseline results (50 val samples)

| Metric | Value | Denominator |
|---|---|---|
| `param_schema_coverage_rate` | 89.5% | 57 steps |
| `param_completeness_rate` | 100% | 51 validated steps |
| `param_no_extras_rate` | 100% | 51 validated steps |
| `param_type_correctness_rate` | N/A | 0 (no type info in current data) |
| `full_param_validity_rate` | 100% | 51 validated steps |

> `param_type_correctness_rate` activates automatically when JSON Schema-format tool definitions (with `properties` + `type`) are injected via RAG.

---

## 19. Phase 2D — Aggregation & Reporting

`metrics_aggregator.py` wires all phases into a single call. Every `run_eval.py` and `run_test.py` invocation automatically runs all four layers.

- `run_all_metrics(predictions)` — runs Phases 1 → 2A → 2B → 2C in order, returns one flat dict with 54 metrics. Keys are phase-namespaced: `phase1_structural/json_parse_rate`, `phase2a_schema/schema_valid_rate`, etc.
- Each phase is isolated — a failure in one does not stop the others.
- `save_reports.py` writes per-phase Markdown tables, a schema error breakdown, a per-field breakdown, and a multi-line interpretation section.

---

## 20. Running Phase 2

Phase 2 runs automatically as part of `run_eval.py`. No separate commands needed.

**Mac / Linux:**
```bash
cd /path/to/AutoMend/track_b_architect
python scripts/run_eval.py \
  --config     configs/eval/json_eval.yaml \
  --checkpoint outputs/checkpoints/best_model
```

**Windows:**
```powershell
cd C:\path\to\AutoMend\track_b_architect
python scripts\run_eval.py `
  --config     configs\eval\json_eval.yaml `
  --checkpoint outputs\checkpoints\best_model
```

Expected terminal output (one key metric per phase):
```
INFO  | json_parse_rate        : 0.96
INFO  | schema_valid_rate      : 0.94
INFO  | steps_count_match_rate : 0.875
INFO  | full_param_validity    : 1.0
```

---

## 21. Phase 2 Metrics Reference

All metrics are floats in `[0.0, 1.0]` unless noted.

| Phase | Metric key | Description |
|---|---|---|
| 1 | `phase1_structural/json_parse_rate` | Fraction of outputs that parse as valid JSON |
| 1 | `phase1_structural/truncation_rate` | Fraction hitting the token limit |
| 1 | `phase1_structural/brace_balance_rate` | Fraction with balanced `{}`/`[]` |
| 1 | `phase1_structural/avg_output_length` | Mean character length (not a rate) |
| 2A | `phase2a_schema/schema_valid_rate` | Fraction passing full Pydantic validation |
| 2A | `phase2a_schema/correct_shape_rate` | Fraction with correct tool/message shape |
| 2A | `phase2a_schema/extra_fields_rate` | Fraction with unexpected extra keys |
| 2A | `phase2a_schema/wrong_type_rate` | Fraction with wrong field types |
| 2A | `phase2a_schema/schema_error_distribution` | `{error_type: count}` dict (not a rate) |
| 2B | `phase2b_fields/tool_name_nonempty_rate` | Fraction of steps with a real tool name |
| 2B | `phase2b_fields/params_nonempty_rate` | Fraction of steps with populated params |
| 2B | `phase2b_fields/steps_count_match_rate` | Fraction where step count matches reference |
| 2B | `phase2b_fields/message_nonempty_rate` | Fraction of message responses with content |
| 2B | `phase2b_fields/steps_is_list_rate` | Fraction where `steps` is a list |
| 2C | `phase2c_params/param_schema_coverage_rate` | Fraction of steps with an extractable schema |
| 2C | `phase2c_params/param_completeness_rate` | Fraction with all required params present |
| 2C | `phase2c_params/param_no_extras_rate` | Fraction with no extra params |
| 2C | `phase2c_params/param_type_correctness_rate` | Fraction with correct param types |
| 2C | `phase2c_params/full_param_validity_rate` | All available param checks passed |

---

---

# Phase 2.5 — Gold Benchmark + Error Taxonomy

Before Phase 2.5, there was no consistent evaluation baseline. Every run used different questions, making cross-model comparison meaningless. When a prediction failed, the system produced no diagnostic information — only binary pass/fail.

---

## 22. Build the Benchmark

Creates 30 fixed, locked test questions. Every model is scored on the same 30 questions forever, making comparisons fair.

> Run this **once only**. Running it again invalidates historical comparisons.

**Mac / Linux:**
```bash
python scripts/build_benchmark.py
```

**Windows:**
```powershell
python scripts\build_benchmark.py
```

**Questions split evenly — 10 per archetype:**

| Archetype | What the model should output |
|---|---|
| `multi_step` | A workflow with 2 or more steps |
| `single_step` | A workflow with exactly 1 step |
| `refusal` | Empty steps — the request is not valid |

A model that scores 100% on multi-step but fails refusals is not production-ready. Stratification ensures all output types are covered.

**Output files:**

| File | Contents |
|---|---|
| `data/benchmarks/gold_benchmark.jsonl` | The 30 locked questions |
| `data/benchmarks/gold_benchmark_manifest.json` | Seed, archetype counts, lock warning |

The manifest:
```json
{
  "seed": 42,
  "total_selected": 30,
  "archetype_counts": { "multi_step": 10, "refusal": 10, "single_step": 10 },
  "locked": true,
  "warning": "DO NOT rebuild without incrementing version. Rebuilding invalidates historical comparisons."
}
```

---

## 23. Error Taxonomy

After scoring, every prediction gets one label that explains exactly what went wrong. Labels are applied in priority order — first match wins.

| # | Label | Condition |
|---|---|---|
| 1 | `VALID` | Non-empty, valid JSON, `workflow.steps` is a non-empty list (or a correct refusal) |
| 2 | `EMPTY` | Output is empty or whitespace only |
| 3 | `TRUNCATED` | Opens with `{` or `[` but missing the closing brace — hit token limit |
| 4 | `MISSING_WORKFLOW` | Valid JSON but missing `workflow` or `steps` key |
| 5 | `WRONG_STEPS_TYPE` | `workflow.steps` exists but is not a list |
| 6 | `EMPTY_STEPS` | `workflow.steps = []` but reference expected non-empty steps |
| 7 | `MALFORMED_JSON` | Non-empty, not truncated, but `json.loads()` fails |
| 8 | `UNBALANCED_BRACES` | `{`/`}` or `[`/`]` counts do not match |
| 9 | `UNBALANCED_QUOTES` | Double-quote count is odd |

> **Reference-awareness:** `EMPTY_STEPS` is only a failure if the reference expected steps. If the reference is itself a refusal, the model is correct and receives `VALID`. Without this, the sweep would penalise models for correctly refusing invalid requests.

---

## 24. Score a Checkpoint

```bash
# Mac / Linux
python scripts/run_benchmark.py \
    --config     configs/eval/json_eval.yaml \
    --checkpoint outputs/checkpoints/best_model
```

```powershell
# Windows
python scripts\run_benchmark.py `
    --config     configs\eval\json_eval.yaml `
    --checkpoint outputs\checkpoints\best_model
```

Results saved to `outputs/reports/benchmark/best_model/`.

To score a sweep trial checkpoint:
```bash
python scripts/run_benchmark.py \
    --config     configs/eval/json_eval.yaml \
    --checkpoint outputs/checkpoints/sweeps/Qwen2.5-1.5B-Instruct_4bit_lora-r16_200samples_20260323-0052
```

---

---

# Phase 2.75 — Hyperparameter Sweep

A Bayesian optimizer automatically explores the training hyperparameter space. Each trial trains a full model, benchmarks it against the locked 30 questions, and reports back — the optimizer then selects the next configuration based on all prior outcomes.

---

## 25. Initialize the Sweep

```bash
wandb sweep configs/sweep/wandb_sweep.yaml
```

Prints a sweep ID. Copy it for the next step.

**Sweep settings:**

| Setting | Value |
|---|---|
| Project | `automend-model2` |
| Method | Bayesian optimization |
| Objective | Maximize `benchmark/tax_valid_rate` |
| Early stopping | Hyperband (min_iter=1, eta=2) |

---

## 26. Run Sweep Trials

Each trial trains a model and scores it against the benchmark. Run more agents to search faster.

```bash
wandb agent mlops-team-northeastern-university/automend-model2/ltilnti3 --count 5
```

**10 parameters swept:**

| Parameter | Values / Range | What it controls |
|---|---|---|
| `lora_r` | 8, 16, 32, 64 | Model capacity vs truncation risk |
| `learning_rate` | log-uniform [1e-5, 5e-4] | Update aggressiveness |
| `lora_alpha` | 16, 32, 64 | LoRA scaling factor |
| `lora_dropout` | 0.0, 0.05, 0.1 | Regularization |
| `per_device_train_batch_size` | 1, 2, 4 | Samples per step |
| `gradient_accumulation_steps` | 4, 8, 16 | Effective batch = batch × accum |
| `lr_scheduler_type` | cosine, linear, constant_with_warmup | LR decay pattern |
| `warmup_ratio` | 0.03, 0.05, 0.10 | Warmup fraction |
| `num_train_epochs` | 1, 2, 3 | Training passes |
| `weight_decay` | 0.0, 0.01, 0.1 | L2 regularization |

---

## 27. Rank the Trials

Once trials finish, run this to see which config scored best.

**Mac / Linux:**
```bash
for dir in outputs/reports/sweeps/Qwen2.5-1.5B-Instruct_*/; do
    rate=$(python3 -c "import json; d=json.load(open('$dir/metrics.json')); print(d.get('phase1_structural/tax_valid_rate','N/A'))")
    echo "$rate  $(basename $dir)"
done | sort -rn
```

**Windows:**
```powershell
Get-ChildItem -Directory "outputs/reports/sweeps/Qwen2.5-1.5B-Instruct_*" | ForEach-Object {
    $metrics = "$($_.FullName)/metrics.json"
    $rate = python -c "import json; d=json.load(open(r'$metrics')); print(d.get('phase1_structural/tax_valid_rate','N/A'))"
    [PSCustomObject]@{ Rate = $rate; Name = $_.Name }
} | Sort-Object Rate -Descending | Format-Table
```

---

## 28. Sweep Results

**21 trials completed — top results:**

| Rank | Config | Valid Output | Schema OK | Steps Match |
|---|---|---|---|---|
| 1 | lora-r16 (0052) | **96.7%** | 96.7% | 75.9% |
| 2 | lora-r8 (0037) | 93.3% | 96.7% | 69.0% |
| 3 | lora-r8 (1122) | 93.3% | 93.3% | 67.9% |
| 4 | lora-r64 (0058) | 93.3% | 93.3% | 64.3% |

**LoRA rank analysis:**

| Rank | Trainable Params | Outcome |
|---|---|---|
| r8 | ~21M (1.4%) | Slight underfitting |
| **r16** | **~42M (2.7%)** | **Best — won the sweep** |
| r64 | ~168M (10.9%) | Overfit — truncates 2/30 benchmark questions |

**Winning hyperparameters:**

| Parameter | Default | Winner | Why it helped |
|---|---|---|---|
| `lora_r` | 16 | **16** | Sweet spot — r8 underfits, r64 truncates |
| `learning_rate` | 2e-4 | **1.19e-4** | Conservative updates — stable structure learning |
| `per_device_train_batch_size` | 2 | **4** | More samples per update |
| `gradient_accumulation_steps` | 1 | **16** | Effective batch of 64 — 32× larger than default |
| `lr_scheduler_type` | cosine | **constant_with_warmup** | Stable LR after warmup |
| `weight_decay` | 0.01 | **0.1** | Stronger regularization |

> **Honest caveat:** The difference between r16 (96.7%) and r8 (93.3%) is one prediction out of 30 — within the margin of statistical noise for a 30-sample benchmark.

> **What 96.7% actually measures:** Structural validation — valid JSON with correct `workflow.steps` format. It does not confirm the model selected the right tool or the right parameter values. That is the next evaluation layer.

---

---

# Phase 3 — Robustness & Slice Evaluation

Phase 3 stress-tests the best checkpoint to answer what Phases 1–2.75 could not: does the model break on inputs it was not trained on?

**Two mechanisms:**
1. **Perturbation testing** — modify the same 30 benchmark inputs in 5 ways, re-run the model, measure performance drop vs clean baseline.
2. **Slice-based evaluation** — group clean predictions into meaningful subsets and compute metrics per group to find failure concentrations hidden by aggregate metrics.

---

## 29. Run the Robustness Test

The model is loaded once and reused for all 6 inference passes (1 clean + 5 perturbed).

**Mac / Linux:**
```bash
python scripts/run_robustness.py \
    --config     configs/eval/json_eval.yaml \
    --checkpoint outputs/checkpoints/best_model
```

**Windows:**
```powershell
python scripts\run_robustness.py `
    --config     configs\eval\json_eval.yaml `
    --checkpoint outputs\checkpoints\best_model
```

**Run only specific perturbations (faster iteration):**
```bash
python scripts/run_robustness.py \
    --config          configs/eval/json_eval.yaml \
    --checkpoint      outputs/checkpoints/best_model \
    --perturbations   typo paraphrase
```

**Custom benchmark (e.g. full test set):**
```bash
python scripts/run_robustness.py \
    --config     configs/eval/json_eval.yaml \
    --checkpoint outputs/checkpoints/best_model \
    --benchmark  data/splits/test.jsonl
```

**What happens internally:**
1. Load 30 samples from `gold_benchmark.jsonl`
2. Load model and tokenizer once
3. Run generation on clean samples → compute 4-phase baseline metrics
4. For each of 5 perturbation types: perturb → generate → compute metrics → log regressions
5. Build delta summary table
6. Run slice evaluation on clean predictions across 4 dimensions
7. Write all 8 output artifacts

---

## 30. Perturbation Types

All perturbations modify **only the user message content**. The reference answer is unchanged so existing metrics score perturbed outputs against the same ground truth.

### `typo` — Character-level noise

For each alphabetic character, with 5% probability: swap with the next character, delete it, or replace it with a QWERTY-adjacent key.

```
original : "The pod is stuck in CrashLoopBackOff after the latest deploy"
perturbed: "The pdo is stuxk in CrashLoopBackOf aftdr the latset deploy"
```

**What it catches:** Whether the model degrades on realistic typing errors. A model that learned exact token patterns from training data will be more sensitive.

---

### `noise` — Irrelevant context injection

Prepends one randomly selected boilerplate sentence from a fixed list of 10 support-ticket phrases.

```
original : "Latency on the inference endpoint has spiked to 8s P99"
perturbed: "High-priority incident — SLA breach imminent. Latency on the inference endpoint has spiked to 8s P99"
```

**What it catches:** Whether the model correctly ignores task-irrelevant preamble. Real support tickets frequently contain boilerplate added by ticketing systems or escalation annotations.

---

### `truncation` — Incomplete input

Drops the last 30% of words from the user message. Always preserves at least 3 words.

```
original : "The Spark job is failing with OutOfMemoryError. Executor logs show heap exhaustion. Increase executor memory."
perturbed: "The Spark job is failing with OutOfMemoryError. Executor logs show heap"
```

**What it catches:** Whether the model can still produce a valid response when the description is cut off. Simulates front-end bugs, mobile keyboard dismissal, or copy-paste truncation.

---

### `case_lower` — Lowercased input

Converts the entire user message to lowercase.

```
original : "Pod OOMKilled — increase memory limit on the inference-worker container"
perturbed: "pod oomkilled — increase memory limit on the inference-worker container"
```

**What it catches:** Whether the model relies on capitalization as a structural signal. If `case_lower` degrades step count match but not JSON validity, the model understood the task but misidentified specific tools.

---

### `paraphrase` — Sentence order shuffle

Splits the user message on sentence boundaries and shuffles order. Deterministic — no LLM required.

```
original : "Executor logs show heap exhaustion. The Spark job is failing with OOMError. Increase executor memory."
perturbed: "Increase executor memory. Executor logs show heap exhaustion. The Spark job is failing with OOMError."
```

**What it catches:** Whether the model relies on sentence position rather than semantic content. The most realistic perturbation — users write in any order.

---

## 31. Slice Dimensions

Slice evaluation runs on **clean predictions only** to get a pure signal on input-type sensitivity.

Four dimensions are implemented. A fifth (`error_category`) is planned — see §39.

### `archetype` — Output type

Groups by the structure of the reference answer: `multi_step`, `single_step`, `refusal`.

> A model scoring 96.7% overall but only 70% on refusals is not production-safe — it will hallucinate workflows for invalid requests.

> **Note on param valid for refusal rows:** Refusal responses have `steps: []` so there are no parameters to validate. The validator returns `0.0` when its denominator is zero. Read `0.0% param valid` for refusal rows as **not applicable**, not a failure.

### `dataset` — Source dataset

Groups by `sample.metadata.source`. Each of the 6 source datasets may have different prompt styles and should be evaluated independently.

> **Current status:** All gold benchmark samples resolve to `"unknown"` because the benchmark JSONL was built without `metadata.source` labels. Add source tags to `gold_benchmark.jsonl` to activate this dimension. See §39 — Gap 1.

### `input_length` — User message length

| Bucket | Range |
|---|---|
| `short` | < 100 characters |
| `medium` | 100–300 characters |
| `long` | > 300 characters |

### `complexity` — Step count in reference

| Slice | Step count |
|---|---|
| `refusal` | 0 steps |
| `simple` | 1 step |
| `moderate` | 2–3 steps |
| `complex` | 4+ steps |

### `error_category` — Phase 2.5 taxonomy label *(planned)*

Would group predictions by the Phase 2.5 error taxonomy label applied to the clean generation: `VALID`, `EMPTY`, `TRUNCATED`, `MISSING_WORKFLOW`, etc. Lets you measure whether certain failure modes cluster in specific archetypes or input lengths.

> Not yet implemented in `slice_eval.py`. Requires adding `_get_error_category()` extractor. See §39 — Gap 2.

---

## 32. Phase 3 Output Files

All written to `outputs/reports/robustness/<checkpoint_name>/`:

| File | Contents | When to use |
|---|---|---|
| `clean_predictions.jsonl` | Raw outputs on unperturbed benchmark | Baseline inspection |
| `clean_metrics.json` | Full 54-metric dict for clean baseline | Programmatic comparison |
| `{pert}_predictions.jsonl` | Raw outputs per perturbation type (×5) | Manual error inspection |
| `{pert}_metrics.json` | Full 54-metric dict per perturbation (×5) | Detailed metric drill-down |
| `robustness_summary.json` | Delta table + worst perturbation identifier | Key result |
| `slice_report.json` | Per-slice metrics across all 4 dimensions | Per-dimension drill-down |
| `failure_log.json` | Every VALID→fail regression with original + perturbed I/O | Debugging |
| `robustness_report.md` | Human-readable Markdown summary | Presentations, reviews |

---

## 33. Phase 3 Results

**Checkpoint:** `Qwen2.5-1.5B-Instruct_4bit_lora-r16_200samples_20260323-0052`

### Clean Baseline

| Metric | Value |
|---|---|
| JSON parse rate | 96.7% |
| Valid output rate | **96.7%** |
| Schema valid rate | 96.7% |
| Step count match rate | 75.9% |
| Param validity rate | 100.0% |

### Robustness Deltas

> Positive delta = performance drop. Negative = noise on 30 samples (not meaningful).

| Perturbation | Valid Rate | JSON Parse | Schema Valid | Step Match | Param Valid | Verdict |
|---|---|---|---|---|---|---|
| `typo` | +0.0% | -3.3% | -3.3% | -0.8% | +0.0% | Robust — negatives are 1-sample noise |
| `noise` | +0.0% | +0.0% | +0.0% | +0.0% | +0.0% | **Fully robust** |
| `truncation` | +3.3% | +0.0% | +0.0% | +6.9% | +0.0% | Mild — loses step accuracy on incomplete inputs |
| `case_lower` | +0.0% | +0.0% | +0.0% | +3.5% | +0.0% | Mild — JSON valid but step count degrades |
| `paraphrase` | +3.3% | +3.3% | +3.3% | +4.4% | +0.0% | **Worst** — sentence order matters |

**Total regressions (VALID → fail):** 4 across all 5 perturbation types (2.7% of 150 total)

**Key findings:**
- `noise` had **zero degradation** — the model correctly ignores irrelevant prefix text
- `paraphrase` is the worst perturbation — the model learned sentence-order patterns from training data
- `truncation` hurts step count match (+6.9%) but not JSON validity — model still outputs valid structure on incomplete inputs
- `case_lower` shows the same pattern — valid JSON but reduced semantic accuracy

### Slice Results

**By archetype:**

| Slice | N | Valid Rate | Schema Valid | Param Valid |
|---|---|---|---|---|
| `multi_step` | 10 | 100.0% | 100.0% | 100.0% |
| `single_step` | 10 | 100.0% | 100.0% | 100.0% |
| `refusal` | 10 | 90.0% | 90.0% | N/A* |

**By input_length:**

| Slice | N | Valid Rate | Schema Valid | Param Valid |
|---|---|---|---|---|
| `short` (<100 chars) | 22 | 100.0% | 100.0% | 100.0% |
| `medium` (100–300) | 3 | 100.0% | 100.0% | 100.0% |
| `long` (>300 chars) | 5 | 80.0% | 80.0% | N/A* |

> *Param valid = 0.0% means no parameters to validate (empty steps or no tool schemas extractable).

**Actionable findings:**
1. **Refusal slice is the weak point** — 90% vs 100% on tool-call archetypes. 1/10 refusal cases the model failed to refuse correctly. Highest-risk production failure mode.
2. **Long inputs degrade** — 80% vs 100% on short inputs. Inspect `failure_log.json` for the failing long sample. May require increasing `max_new_tokens`.
3. **Dataset slice is uninformative** — all samples show `unknown` because the gold benchmark lacks `metadata.source`. Add source labels to unlock this dimension.

---

---

# Reference

---

## 34. Configuration Reference

### `configs/data/track_b_chatml.yaml`

| Key | Default | Description |
|---|---|---|
| `artifact_path` | `data/processed/track_B_combined.jsonl` | Raw artifact (relative to AutoMend root) |
| `splits_dir` | `data/splits` | Split output dir |
| `train_ratio` | `0.80` | Training fraction |
| `val_ratio` | `0.10` | Validation fraction |
| `test_ratio` | `0.10` | Test fraction |
| `shuffle_seed` | `42` | Reproducibility seed |
| `max_seq_length` | `2048` | Token length cap |
| `malformed_row_strategy` | `"skip"` | `"skip"` or `"raise"` |
| `stratify_by` | `[source_dataset]` | Stratify splits by this metadata field |
| `max_train_samples` | `null` | Cap training samples (`200` for smoke tests) |
| `max_val_samples` | `null` | Cap val samples (`50` for smoke tests) |
| `max_test_samples` | `null` | Cap test samples (`50` for smoke tests) |

### `configs/model/qwen_baseline.yaml`

| Key | Value | Description |
|---|---|---|
| `model_name` | `Qwen/Qwen2.5-1.5B-Instruct` | HuggingFace model ID |
| `quantization` | `"4bit"` | CUDA: `"4bit"` / `"8bit"` / `null`. MPS/CPU: ignored. |
| `device_map` | `"auto"` | CUDA: used as-is. MPS/CPU: overridden. |
| `lora_target_modules` | 7 projection layers | CUDA/CPU only |

### `configs/train/qlora_sft.yaml`

| Key | Default | Sweep Winner | Description |
|---|---|---|---|
| `num_train_epochs` | `3` | `2` | Training passes |
| `per_device_train_batch_size` | `2` | `4` | Samples per step |
| `gradient_accumulation_steps` | `8` | `16` | Effective batch multiplier |
| `learning_rate` | `2e-4` | `1.19e-4` | Initial LR |
| `warmup_ratio` | `0.05` | `0.05` | Warmup fraction |
| `lr_scheduler_type` | `"cosine"` | `"constant_with_warmup"` | LR decay pattern |
| `weight_decay` | `0.01` | `0.1` | L2 regularization |
| `lora_r` | `16` | `16` | LoRA rank |
| `lora_alpha` | `32` | `32` | LoRA scaling |
| `lora_dropout` | `0.05` | `0.05` | Dropout on LoRA layers |
| `report_to` | `"wandb"` | — | Set to `"none"` to disable W&B |

### `configs/eval/json_eval.yaml`

| Key | Default | Description |
|---|---|---|
| `max_new_tokens` | `512` | Maximum generation tokens |
| `temperature` | `0.1` | Sampling temperature (do_sample=False → ignored) |
| `top_p` | `0.9` | Nucleus sampling |
| `do_sample` | `false` | Greedy decoding |
| `num_samples_to_save` | `50` | Max error/output samples to write |

---

## 35. Weights & Biases Tracking

W&B is integrated for training and evaluation runs. Each run is auto-named:

```
{model}_{quant}_lora-r{r}_{n_samples}samples_{datetime}
# CUDA:  Qwen2.5-1.5B-Instruct_4bit_lora-r16_200samples_20260319-2008
# MPS:   Qwen2.5-1.5B-Instruct_mlx_lora-r16_200samples_20260319-2008
```

**Setup:**
```bash
# In AutoMend/.env:
WANDB_API_KEY=your_key         # from wandb.ai/settings
WANDB_PROJECT=automend-model2
WANDB_ENTITY=your_username_or_team
```

`run_train.py`, `run_eval.py`, and `run_test.py` all call `load_dotenv()` at startup.

**Viewing eval metrics in W&B:** Evaluation scripts log a single snapshot (not a continuous series). Default line charts will appear empty. Go to the **Summary tab** of the run to view all 54+ metrics as a flat table.

**W&B coverage by script:**

| Script | W&B Logging | Status |
|---|---|---|
| `run_train.py` | Training loss, LR schedule, eval loss | Implemented |
| `run_eval.py` | All 54 Phase 1–2C metrics under `val/` | Implemented |
| `run_test.py` | All 54 Phase 1–2C metrics under `test/` | Implemented |
| `run_benchmark.py` | Benchmark metrics under `benchmark/` | Implemented |
| `run_sweep.py` | Per-trial metrics for Bayesian optimizer | Implemented |
| `run_robustness.py` | Not yet logged to W&B | **Planned** (see §39 — Gap 5) |

**Disable W&B:**
```yaml
# configs/train/qlora_sft.yaml
report_to: "none"
```

---

## 36. Complete Output Structure

```
outputs/
├── checkpoints/
│   ├── best_model/                          # Final adapter
│   │   ├── adapter_config.json              # LoRA config
│   │   ├── adapter_model.safetensors        # PEFT weights (CUDA/CPU)
│   │   │      OR
│   │   ├── adapters.npz                     # MLX weights (MPS)
│   │   ├── tokenizer.json
│   │   └── tokenizer_config.json
│   │
│   ├── checkpoint-N/                        # Intermediate checkpoints (CUDA/CPU)
│   ├── mlx_data/                            # MLX-formatted data (MPS only)
│   ├── mlx_lora_config.yaml                 # mlx-lm training config (MPS only)
│   └── run_config_snapshot.json             # All configs + detected device
│
└── reports/
    ├── val/
    │   ├── metrics.json                     # All 54 Phase 1–2C metrics
    │   ├── metrics_summary.md               # Human-readable per-phase tables
    │   ├── sample_outputs.json              # Generated vs reference pairs
    │   ├── error_samples.json               # JSON parse failures
    │   ├── param_errors.json                # Parameter validation failures
    │   └── validation_predictions.jsonl     # Full prediction log
    │
    ├── test/                                # Same structure as val/
    │
    ├── benchmark/<checkpoint_name>/         # Phase 2.5
    │   ├── metrics.json
    │   ├── metrics_summary.md
    │   └── benchmark_predictions.jsonl
    │
    ├── sweeps/<run_name>/                   # Phase 2.75 — one dir per trial
    │   └── metrics.json
    │
    └── robustness/<checkpoint_name>/        # Phase 3
        ├── clean_predictions.jsonl
        ├── clean_metrics.json
        ├── {pert}_predictions.jsonl         # ×5 perturbation types
        ├── {pert}_metrics.json              # ×5 perturbation types
        ├── robustness_summary.json
        ├── slice_report.json
        ├── failure_log.json
        └── robustness_report.md
```

---

## 37. Sample Results

### Exact match — multi-step tool call (index 21)

| | Content |
|--|--|
| **Generated** | `{"workflow": {"steps": [{"tool": "get_stock_price", "params": {"symbol": "AAPL"}}, {"tool": "get_stock_price", "params": {"symbol": "MSFT"}}]}}` |
| **Reference** | *(identical)* |
| **Result** | Exact match |

### Correct refusal (index 1)

| | Content |
|--|--|
| **Generated** | `{"workflow": {"steps": []}, "message": "I'm sorry, but I can't assist with that. My current capabilities allow me to translate words and phrases between languages."}` |
| **Reference** | `{"workflow": {"steps": []}, "message": "I'm sorry, but I'm unable to perform external tasks like ordering a pizza..."}` |
| **Result** | Semantically correct (different wording, same intent and structure) |

### Over-calling — main failure mode with 200 training samples

| | Steps |
|--|--|
| **Generated** | 2 calls: `calculate_tip(50, 15%)` and `calculate_tip(75, 20%)` |
| **Reference** | 1 call: `calculate_tip(50, 15%)` |
| **Result** | Extra tool call — resolves significantly with full dataset training |

---

## 38. Known Issues & Fixes Applied

### 1. Blackwell GPU — CUDA kernel error

**Error:** `CUDA error: no kernel image is available for execution on the device`
**Cause:** Stable PyTorch (cu126) has no kernels for sm_120 (RTX 5070/5080/5090).
**Fix:** Install PyTorch nightly cu128. See §7.

### 2. Transformers 5.x — `evaluation_strategy` renamed

**Error:** `TypeError: TrainingArguments.__init__() got unexpected keyword argument 'evaluation_strategy'`
**Fix:** `trainer_factory.py` uses `eval_strategy=` (new name). The YAML key remains `evaluation_strategy` — the factory maps it.

### 3. Transformers 5.x — `tokenizer` renamed in Trainer

**Error:** `TypeError: Trainer.__init__() got unexpected keyword argument 'tokenizer'`
**Fix:** `trainer_factory.py` passes `processing_class=tokenizer`.

### 4. W&B not connecting

**Symptom:** W&B prompts for login or run doesn't appear on wandb.ai.
**Fix:** Ensure `AutoMend/.env` exists (copied from `.env.example`) and has `WANDB_API_KEY` set.

### 5. bitsandbytes on MPS / CPU

**Error:** `CUDA not found` when trying to use BnB on non-CUDA devices.
**Fix:** `device.py` + `load_qwen.py` detect MPS/CPU and skip quantization. MPS routes to MLX; CPU loads in fp32.

### 6. `AttributeError: 'dict' object has no attribute 'size'` during MLX inference

**Cause:** Original MLX parameter counting called `.size` on nested dicts.
**Fix:** Replaced with recursive `_count_mlx_params()`. Already applied — noted here for older checkouts.

### 7. `HFValidationError: Repo id must be in the form 'repo_name'` on MPS/MLX

**Cause:** `mlx_lm.load()` interprets non-absolute paths as HuggingFace repo IDs.
**Fix:** Scripts now resolve `--checkpoint` to an absolute path automatically.

---

## 39. Known Gaps & Planned Work

Five gaps were identified between the original Phase 3 specification and the current implementation. They are documented here so they can be tracked and prioritised. None affect the correctness of existing outputs — they represent missing features, not bugs.

---

### Gap 1 — Dataset slice is non-functional (data gap)

**Status:** Data missing
**Impact:** `slice_report.json` shows all 30 benchmark samples as `"unknown"` under the `dataset` dimension.

**Root cause:** `gold_benchmark.jsonl` was built by `build_benchmark.py` which reads from `track_B_combined.jsonl`. The source file has `metadata.source_dataset` (e.g. `"ds5"`, `"ds6"`) but `build_benchmark.py` does not copy this field into the benchmark rows.

**Fix:** Add `metadata.source` to each benchmark sample:
```python
# In build_benchmark.py — when copying a sample into the benchmark:
sample["metadata"] = sample.get("metadata", {})
sample["metadata"]["source"] = sample["metadata"].get("source_dataset", "unknown")
```
Then rebuild the benchmark (bump version in manifest, invalidates prior comparisons).

**Why it matters:** Each source dataset has a distinct prompt style. A model that scores 100% on ds5 but 70% on ds3 needs targeted retraining on ds3 data. The dataset slice is the primary tool for catching this.

---

### Gap 2 — Missing: slice by Phase 2.5 error taxonomy (code gap)

**Status:** Not implemented
**Impact:** The `slice_report.json` has 4 dimensions: `archetype`, `dataset`, `input_length`, `complexity`. The original spec called for a 5th: **by error taxonomy label** (`VALID`, `EMPTY`, `TRUNCATED`, etc.).

**What it would reveal:** Whether certain failure modes (`TRUNCATED`, `MISSING_WORKFLOW`) concentrate in specific archetypes or input lengths. For example: are all `TRUNCATED` outputs coming from long-input samples? If so, increasing `max_new_tokens` would fix those regressions.

**Fix (code-only, no data changes):**
- Add `_get_error_category(pred)` to `slice_eval.py` — calls `_classify(pred["generated"], pred["reference"])` to get the taxonomy label
- Add `"error_category": _get_error_category` to `_SLICE_EXTRACTORS`
- Update `compute_all_slices()` to include it automatically

---

### Gap 3 — Missing: combined perturbation × slice analysis (code gap)

**Status:** Not implemented
**Impact:** Perturbations run on the full benchmark. There is no breakdown of "how does paraphrase affect multi_step predictions vs refusal predictions?"

**What it would reveal:** Whether specific failure modes cluster at the intersection of perturbation type and input characteristics. For example: `paraphrase` might degrade refusal recall specifically (model relies on sentence order to detect invalid requests).

**Fix (code-only):**
- After each perturbed generation in `robustness_runner.py`, call `compute_all_slices(pert_preds)` and store the result
- Add a `perturbed_slice_report` key to the output dict
- Add a `_save_perturbed_slice_markdown()` section to the report writer
- Output file: `{pert}_slice_report.json` per perturbation type

---

### Gap 4 — Missing: paraphrase consistency metric (code gap)

**Status:** Not implemented
**Impact:** The original spec called for a "Consistency" metric for paraphrase: run multiple paraphrase seeds per sample and measure output agreement rate. This distinguishes a model that picks a consistent answer (robust) from one that produces random outputs when sentence order changes (brittle).

**Current behavior:** `paraphrase` runs with one seed per sample. The delta table shows aggregate pass/fail, not output consistency.

**Fix (code-only):**
- Run `apply_paraphrase` 3× per sample with seeds 42, 123, 456
- For each sample, compare all 3 generated outputs
- Consistency = fraction of sample-triplets where all 3 outputs have the same `_classify()` label
- Add `paraphrase_consistency_rate` to the Phase 3 output metrics

---

### Gap 5 — No W&B logging for Phase 3 (code gap)

**Status:** Not implemented
**Impact:** `run_robustness.py` produces no W&B run. All 5 phases (train, val, test, benchmark, sweep) log to W&B; Phase 3 is the only exception.

**What it would enable:** Tracking robustness metrics across checkpoint versions, comparing perturbation deltas between sweep trials, alerting on regressions using W&B alerts.

**Fix (code-only, 3 additions to `robustness_runner.py`):**
```python
from track_b_architect.src.tracking import wandb_logger

# At start of run_robustness_eval():
wandb_logger.init_run(
    project="automend-model2",
    run_name=f"robustness_{checkpoint_path.name}",
    tags=["phase3", "robustness"],
    config={"n_samples": len(samples), "perturbations": perturbation_types},
)

# After clean baseline:
wandb_logger.log_eval_metrics(clean_metrics, split="phase3/clean")

# After each perturbation:
wandb_logger.log_eval_metrics(pert_metrics, split=f"phase3/{pert_type}")

# At end:
wandb_logger.finish_run()
```

---

### Gap summary

| # | Gap | Type | Severity | Fix location |
|---|---|---|---|---|
| 1 | Dataset slice shows all `unknown` | Data | Medium | `build_benchmark.py` |
| 2 | No slice by error taxonomy | Code | Low | `slice_eval.py` (~20 lines) |
| 3 | No combined perturbation × slice | Code | Low | `robustness_runner.py` |
| 4 | No paraphrase consistency metric | Code | Low | `robustness_runner.py` + `perturbations.py` |
| 5 | No W&B logging for Phase 3 | Code | Medium | `robustness_runner.py` (~10 lines) |

All existing Phase 3 outputs are correct. These gaps add coverage, not correctness.

---

## 40. Reproducing the Smoke Test (CUDA)

Exact reproduction of the 2026-03-19 run: 200 train / 50 val / 50 test, 1 epoch, RTX 5070.

**Step 1 — Verify environment:**
```bash
conda activate mlops_project_model
python -c "import torch; print(torch.__version__); print(torch.cuda.get_device_name(0))"
```

**Step 2 — Set smoke test caps** in `configs/data/track_b_chatml.yaml`:
```yaml
max_train_samples: 200
max_val_samples:    50
max_test_samples:   50
```

And in `configs/train/qlora_sft.yaml`:
```yaml
num_train_epochs: 1
per_device_train_batch_size: 1
```

**Step 3 — Run:**
```bash
python scripts/run_split.py --config configs/data/track_b_chatml.yaml

python scripts/run_train.py \
  --data-config  configs/data/track_b_chatml.yaml \
  --model-config configs/model/qwen_baseline.yaml \
  --train-config configs/train/qlora_sft.yaml

python scripts/run_eval.py \
  --config     configs/eval/json_eval.yaml \
  --checkpoint outputs/checkpoints/best_model
```

**Expected:** Step 10 loss ~0.578, Step 20 loss ~0.428. JSON parse rate ~96%. Training time ~5 minutes.

---

## 41. Reproducing on Apple Silicon (MPS)

```bash
# Verify environment
conda activate mlops_project_model
python -c "import mlx.core as mx; print(mx.default_device())"
# Expected: Device(gpu, 0)

# Same commands as CUDA — device is detected automatically
python scripts/run_split.py --config configs/data/track_b_chatml.yaml

python scripts/run_train.py \
  --data-config  configs/data/track_b_chatml.yaml \
  --model-config configs/model/qwen_baseline.yaml \
  --train-config configs/train/qlora_sft.yaml
```

**What happens differently on MPS:**
- `device.py` returns `"mps"` → `train_loop.py` routes to `_run_mlx_training()`
- Data is converted to MLX chat format in `outputs/checkpoints/mlx_data/`
- `mlx_lora_config.yaml` is written and `python -m mlx_lm lora` is invoked
- Adapter saved in MLX format to `best_model/`
- Eval inference uses `mlx_lm.load()` + `mlx_lm.generate()` instead of HF

**Memory:** 1.5B model in fp32 → ~6 GB unified memory → works on M1 16 GB and up.

---

## 42. Full Training Run

Set all caps to `null` and use winning hyperparameters for production-quality results.

**`configs/data/track_b_chatml.yaml`:**
```yaml
max_train_samples: null
max_val_samples:   null
max_test_samples:  null
```

**`configs/train/qlora_sft.yaml`** (sweep winner settings):
```yaml
num_train_epochs: 2
per_device_train_batch_size: 4
gradient_accumulation_steps: 16
learning_rate: 1.19e-4
lr_scheduler_type: constant_with_warmup
weight_decay: 0.1
lora_r: 16
lora_alpha: 32
```

**Full pipeline (Phases 1 → 2 → 2.5 → 3):**
```bash
# Phase 1 — Train
python scripts/run_split.py --config configs/data/track_b_chatml.yaml
python scripts/run_train.py \
  --data-config  configs/data/track_b_chatml.yaml \
  --model-config configs/model/qwen_baseline.yaml \
  --train-config configs/train/qlora_sft.yaml

# Phase 2 — Validate (all 4 phases run automatically)
python scripts/run_eval.py \
  --config     configs/eval/json_eval.yaml \
  --checkpoint outputs/checkpoints/best_model

# Phase 2 — Final test (run once only)
python scripts/run_test.py \
  --config     configs/eval/json_eval.yaml \
  --checkpoint outputs/checkpoints/best_model

# Phase 2.5 — Build benchmark (once only) and score
python scripts/build_benchmark.py
python scripts/run_benchmark.py \
  --config     configs/eval/json_eval.yaml \
  --checkpoint outputs/checkpoints/best_model

# Phase 3 — Robustness + slice evaluation
python scripts/run_robustness.py \
  --config     configs/eval/json_eval.yaml \
  --checkpoint outputs/checkpoints/best_model
```

---

## 43. Troubleshooting

**`ModuleNotFoundError: No module named 'pydantic'`**
Run: `pip install "pydantic>=2.0"`

**`ModuleNotFoundError: No module named 'track_b_architect'`**
Run commands from the `AutoMend/` root directory (not from inside `track_b_architect/`).

**`FileNotFoundError: outputs/reports/val/sample_outputs.json`**
Run `run_eval.py` with a trained checkpoint first to generate predictions.

**`param_type_correctness_rate` is always 0.0 (n=0)**
Expected. Current training data uses flat list schemas with no type info. Type checking activates automatically when JSON Schema-format tool definitions are injected via RAG.

**`correct_shape_rate` is below `schema_valid_rate`**
The model is choosing the wrong response type for some inputs (tool call when it should refuse, or vice versa). This is a training data distribution issue.

**`dataset` slice shows all `unknown`**
The benchmark JSONL lacks `metadata.source` fields. All 30 samples resolve to `"unknown"`. Add source labels to the benchmark to activate this slice dimension. See §39 — Gap 1 for the exact fix.

**`0.0% param valid` in refusal / long slice rows**
Not a failure — `steps: []` means there are no parameters to validate. The validator returns `0.0` when its denominator is zero. Read as not applicable.

**W&B eval charts appear empty (single dot at step 0)**
Evaluation logs one snapshot, not a series. Open the run in W&B and check the **Summary tab** — all 54 metrics are listed there as a flat table.

**`CUDA error: no kernel image` on RTX 50xx**
See §7 — install PyTorch nightly cu128 before all other packages.

---

*AutoMend — Model 2 Training Pipeline*
*Backends: HuggingFace Transformers + PEFT (CUDA/CPU) · MLX + mlx-lm (Apple Silicon)*
*Phases: Baseline → Correctness → Benchmark → Sweep → Robustness*
