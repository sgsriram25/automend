"""
train.py - Fine-tuning RoBERTa for Track A Trigger Engine
MLflow experiment tracking integrated for every run
"""

import torch
import numpy as np
import logging
import os
import json
import mlflow
import mlflow.pytorch
import pandas as pd
from collections import Counter
from sklearn.metrics import f1_score, recall_score, classification_report

from dataset import get_dataloaders, NUM_LABELS
from model import get_model, get_focal_loss

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

PARQUET_PATH     = "track_A_combined.parquet"
NUM_LABELS       = 6
DEVICE           = torch.device("cuda" if torch.cuda.is_available() else "cpu")
OUTPUT_DIR       = "outputs"
MLFLOW_TRACKING  = "mlruns"  # local mlflow tracking directory
EXPERIMENT_NAME  = "trigger_engine_track_a"

os.makedirs(OUTPUT_DIR, exist_ok=True)

# ── MLflow setup ──────────────────────────────────────────────────────────────
mlflow.set_tracking_uri(f"file://{os.path.abspath(MLFLOW_TRACKING)}")
mlflow.set_experiment(EXPERIMENT_NAME)


def train_one_epoch(model, loader, optimizer, loss_fn, device):
    model.train()
    total_loss = 0
    all_preds, all_labels = [], []

    for batch in loader:
        input_ids      = batch["input_ids"].to(device)
        attention_mask = batch["attention_mask"].to(device)
        labels         = batch["labels"].to(device)

        optimizer.zero_grad()
        logits = model(input_ids, attention_mask)
        loss   = loss_fn(logits, labels)
        loss.backward()
        optimizer.step()

        total_loss += loss.item()
        preds = logits.argmax(dim=-1).cpu().numpy()
        all_preds.extend(preds)
        all_labels.extend(labels.cpu().numpy())

    avg_loss = total_loss / len(loader)
    macro_f1 = f1_score(all_labels, all_preds, average="macro", zero_division=0)
    return avg_loss, macro_f1


def evaluate(model, loader, loss_fn, device):
    model.eval()
    total_loss = 0
    all_preds, all_labels = [], []

    with torch.no_grad():
        for batch in loader:
            input_ids      = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)
            labels         = batch["labels"].to(device)

            logits = model(input_ids, attention_mask)
            loss   = loss_fn(logits, labels)

            total_loss += loss.item()
            preds = logits.argmax(dim=-1).cpu().numpy()
            all_preds.extend(preds)
            all_labels.extend(labels.cpu().numpy())

    avg_loss  = total_loss / len(loader)
    macro_f1  = f1_score(all_labels, all_preds, average="macro", zero_division=0)
    recall    = recall_score(all_labels, all_preds, average="macro", zero_division=0)

    return avg_loss, macro_f1, recall, all_preds, all_labels


def train_with_config(config, num_epochs=3):
    """
    Train model with given hyperparameter config.
    Logs everything to MLflow automatically.
    """
    lr           = config["lr"]
    batch_size   = config["batch_size"]
    weight_decay = config["weight_decay"]

    log.info(f"Training with config: lr={lr}, batch_size={batch_size}, weight_decay={weight_decay}")

    # ── Start MLflow run ──────────────────────────────────────────────────────
    with mlflow.start_run():

        # Log hyperparameters
        mlflow.log_params({
            "lr":            lr,
            "batch_size":    batch_size,
            "weight_decay":  weight_decay,
            "num_epochs":    num_epochs,
            "num_labels":    NUM_LABELS,
            "model":         "roberta-base",
            "loss_function": "FocalLoss",
            "device":        str(DEVICE),
        })

        # Log dataset info
        df = pd.read_parquet(PARQUET_PATH)
        label_counts = dict(Counter(df["label"].tolist()))
        mlflow.log_params({
            "dataset":       PARQUET_PATH,
            "total_rows":    len(df),
            "label_counts":  str(label_counts),
        })

        # Load data
        train_loader, val_loader, test_loader, test_df = get_dataloaders(
            PARQUET_PATH, batch_size=batch_size
        )

        # Model + Loss + Optimizer
        model     = get_model(num_labels=NUM_LABELS, pretrained=True).to(DEVICE)
        loss_fn   = get_focal_loss(num_labels=NUM_LABELS, label_counts=label_counts)
        optimizer = torch.optim.AdamW(
            model.parameters(), lr=lr, weight_decay=weight_decay
        )

        best_val_f1  = 0
        best_metrics = {}

        for epoch in range(num_epochs):
            train_loss, train_f1 = train_one_epoch(
                model, train_loader, optimizer, loss_fn, DEVICE
            )
            val_loss, val_f1, val_recall, _, _ = evaluate(
                model, val_loader, loss_fn, DEVICE
            )

            log.info(f"  Epoch {epoch+1}/{num_epochs} | "
                     f"train_loss={train_loss:.4f} train_f1={train_f1:.4f} | "
                     f"val_loss={val_loss:.4f} val_f1={val_f1:.4f} val_recall={val_recall:.4f}")

            # ── Log metrics to MLflow per epoch ──────────────────────────────
            mlflow.log_metrics({
                "train_loss":  train_loss,
                "train_f1":    train_f1,
                "val_loss":    val_loss,
                "val_f1":      val_f1,
                "val_recall":  val_recall,
            }, step=epoch)

            if val_f1 > best_val_f1:
                best_val_f1  = val_f1
                best_metrics = {
                    "epoch":      epoch + 1,
                    "val_loss":   val_loss,
                    "val_f1":     val_f1,
                    "val_recall": val_recall,
                    "config":     config
                }
                # Save best model checkpoint
                model_path = f"{OUTPUT_DIR}/best_model.pt"
                torch.save(model.state_dict(), model_path)
                log.info(f"  New best model saved! val_f1={val_f1:.4f}")

                # Log model to MLflow
                mlflow.pytorch.log_model(model, "best_model")

        # Log final best metrics
        mlflow.log_metrics({
            "best_val_f1":    best_metrics.get("val_f1", 0),
            "best_val_recall": best_metrics.get("val_recall", 0),
        })

        # Log best metrics as artifact
        metrics_path = f"{OUTPUT_DIR}/training_results.json"
        with open(metrics_path, "w") as f:
            json.dump(best_metrics, f, indent=2)
        mlflow.log_artifact(metrics_path)

        log.info(f"MLflow run logged — experiment: {EXPERIMENT_NAME}")

    return best_metrics


def run_single_training():
    """
    Run training with a single fixed config for testing.
    Uses pretrained=False and 1 epoch for CPU.
    """
    config = {
        "lr":           2e-5,
        "batch_size":   16,
        "weight_decay": 0.01,
    }
    log.info("Running single training with fixed config...")
    metrics = train_with_config(config, num_epochs=1)
    log.info(f"Final metrics: {metrics}")
    return metrics


if __name__ == "__main__":
    log.info(f"Device: {DEVICE}")
    log.info(f"MLflow tracking: {os.path.abspath(MLFLOW_TRACKING)}")
    log.info("Note: Using pretrained=True — will download roberta-base (~500MB)")
    log.info("Change to pretrained=False for quick CPU testing")

    run_single_training()

    print(f"\nView MLflow UI by running:")
    print(f"  mlflow ui --backend-store-uri file://{os.path.abspath(MLFLOW_TRACKING)}")
    print(f"  Then open http://localhost:5000")