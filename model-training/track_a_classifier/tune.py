"""
tune.py - Bayesian Hyperparameter Tuning
Ray Tune + Optuna sweep for Track A Trigger Engine
Search space per scoping doc:
  - lr: 1e-5 to 5e-5
  - batch_size: 16, 32, 64
  - weight_decay: 0.01 to 0.1
"""

import torch
import json
import os
import logging
import pandas as pd
from collections import Counter
from sklearn.metrics import f1_score, recall_score
from sklearn.model_selection import train_test_split
from torch.utils.data import DataLoader

from dataset import TriggerEngineDataset
from model import get_model, get_focal_loss

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

PARQUET_PATH    = "track_A_combined.parquet"
NUM_LABELS      = 6
DEVICE          = torch.device("cuda" if torch.cuda.is_available() else "cpu")
OUTPUT_DIR      = "outputs"
CPU_SUBSET_SIZE = 50  # rows for CPU testing — remove limit on GPU
os.makedirs(OUTPUT_DIR, exist_ok=True)


def get_loaders_for_trial(batch_size):
    df = pd.read_parquet(PARQUET_PATH)

    label_counts = Counter(df["label"].tolist())
    valid_labels = [l for l, c in label_counts.items() if c >= 2]
    df = df[df["label"].isin(valid_labels)].reset_index(drop=True)

    if DEVICE.type == "cpu":
        df = df.head(CPU_SUBSET_SIZE)

    train_df, val_df = train_test_split(df, test_size=0.2, random_state=42)

    train_loader = DataLoader(
        TriggerEngineDataset(train_df.to_dict("records")),
        batch_size=batch_size, shuffle=True
    )
    val_loader = DataLoader(
        TriggerEngineDataset(val_df.to_dict("records")),
        batch_size=batch_size, shuffle=False
    )
    return train_loader, val_loader


def train_and_eval(config, num_epochs=1):
    lr           = config["lr"]
    batch_size   = config["batch_size"]
    weight_decay = config["weight_decay"]

    train_loader, val_loader = get_loaders_for_trial(batch_size)

    df = pd.read_parquet(PARQUET_PATH)
    label_counts = dict(Counter(df["label"].tolist()))

    model     = get_model(num_labels=NUM_LABELS, pretrained=False).to(DEVICE)
    loss_fn   = get_focal_loss(num_labels=NUM_LABELS, label_counts=label_counts)
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=lr, weight_decay=weight_decay
    )

    best_val_f1 = 0
    best_recall = 0

    for epoch in range(num_epochs):
        model.train()
        for batch in train_loader:
            input_ids      = batch["input_ids"].to(DEVICE)
            attention_mask = batch["attention_mask"].to(DEVICE)
            labels         = batch["labels"].to(DEVICE)
            optimizer.zero_grad()
            logits = model(input_ids, attention_mask)
            loss   = loss_fn(logits, labels)
            loss.backward()
            optimizer.step()

        model.eval()
        all_preds, all_labels = [], []
        with torch.no_grad():
            for batch in val_loader:
                input_ids      = batch["input_ids"].to(DEVICE)
                attention_mask = batch["attention_mask"].to(DEVICE)
                logits = model(input_ids, attention_mask)
                preds  = logits.argmax(dim=-1).cpu().numpy()
                all_preds.extend(preds)
                all_labels.extend(batch["labels"].numpy())

        val_f1     = f1_score(all_labels, all_preds, average="macro", zero_division=0)
        val_recall = recall_score(all_labels, all_preds, average="macro", zero_division=0)
        log.info(f"  Epoch {epoch+1} | val_f1={val_f1:.4f} val_recall={val_recall:.4f}")

        if val_f1 > best_val_f1:
            best_val_f1 = val_f1
            best_recall = val_recall

    # Free memory after each trial
    del model
    torch.cuda.empty_cache() if DEVICE.type == "cuda" else None

    return best_val_f1, best_recall


def run_optuna_sweep(n_trials=1):
    import optuna
    optuna.logging.set_verbosity(optuna.logging.WARNING)

    log.info(f"Starting Optuna Bayesian sweep — {n_trials} trial(s)")
    log.info("Search space:")
    log.info("  lr:           1e-5 to 5e-5 (log scale)")
    log.info("  batch_size:   16, 32, 64")
    log.info("  weight_decay: 0.01 to 0.1")

    results = []

    def objective(trial):
        config = {
            "lr":           trial.suggest_float("lr", 1e-5, 5e-5, log=True),
            "batch_size":   trial.suggest_categorical("batch_size", [16, 32, 64]),
            "weight_decay": trial.suggest_float("weight_decay", 0.01, 0.1),
        }
        log.info(f"\nTrial {trial.number + 1}/{n_trials}: {config}")
        val_f1, val_recall = train_and_eval(config, num_epochs=1)

        results.append({
            "trial":      trial.number + 1,
            "config":     config,
            "val_f1":     round(val_f1, 4),
            "val_recall": round(val_recall, 4),
        })
        return val_f1

    study = optuna.create_study(
        direction="maximize",
        sampler=optuna.samplers.TPESampler(seed=42)
    )
    study.optimize(objective, n_trials=n_trials)

    best_config = study.best_params
    best_val_f1 = study.best_value

    log.info(f"\nBest config: {best_config}")
    log.info(f"Best val_f1: {best_val_f1:.4f}")

    sweep_results = {
        "best_config":  best_config,
        "best_val_f1":  round(best_val_f1, 4),
        "all_trials":   results,
        "search_space": {
            "lr":           "loguniform(1e-5, 5e-5)",
            "batch_size":   "[16, 32, 64]",
            "weight_decay": "uniform(0.01, 0.1)"
        },
        "note": "CPU run on 50-row subset. Re-run on GPU with full dataset and n_trials=20."
    }

    path = f"{OUTPUT_DIR}/sweep_results.json"
    with open(path, "w") as f:
        json.dump(sweep_results, f, indent=2)

    log.info(f"Sweep results saved -> {path}")
    return best_config, best_val_f1


if __name__ == "__main__":
    log.info(f"Device: {DEVICE}")
    log.info("CPU mode — 1 trial on 50 rows. Increase n_trials and remove CPU_SUBSET_SIZE on GPU.")

    best_config, best_f1 = run_optuna_sweep(n_trials=1)

    print(f"\nBest config: {best_config}")
    print(f"Best val F1: {best_f1:.4f}")