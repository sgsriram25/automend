"""
validate.py - Validation for Track A Trigger Engine
Computes Macro F1, Recall per class, confusion matrix,
and Fairlearn bias detection across slices
"""

import torch
import numpy as np
import pandas as pd
import json
import os
import logging
import matplotlib.pyplot as plt
import matplotlib
matplotlib.use("Agg")  # non-interactive backend for WSL

from collections import Counter
from sklearn.metrics import (
    f1_score, recall_score, classification_report,
    confusion_matrix, ConfusionMatrixDisplay
)
from fairlearn.metrics import MetricFrame, selection_rate, count
from torch.utils.data import DataLoader

from dataset import get_dataloaders, TriggerEngineDataset, NUM_LABELS
from model import get_model, get_focal_loss

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

PARQUET_PATH = "track_A_combined.parquet"
OUTPUT_DIR   = "outputs"
NUM_LABELS   = 6
DEVICE       = torch.device("cuda" if torch.cuda.is_available() else "cpu")

LABEL_NAMES = {
    0: "Normal",
    1: "Resource_Exhaustion",
    2: "System_Crash",
    3: "Network_Failure",
    4: "Data_Drift",
    5: "Unknown_Anomaly"
}

os.makedirs(OUTPUT_DIR, exist_ok=True)


def load_model(model_path=None):
    """Load model — from saved checkpoint or fresh init for testing"""
    model = get_model(num_labels=NUM_LABELS, pretrained=False)
    if model_path and os.path.exists(model_path):
        model.load_state_dict(torch.load(model_path, map_location=DEVICE))
        log.info(f"Loaded model from {model_path}")
    else:
        log.warning("No saved model found — using random weights (for testing only)")
    model.to(DEVICE)
    model.eval()
    return model


def run_inference(model, loader):
    """Run model on dataloader, return predictions and true labels"""
    all_preds, all_labels, all_probs = [], [], []

    with torch.no_grad():
        for batch in loader:
            input_ids      = batch["input_ids"].to(DEVICE)
            attention_mask = batch["attention_mask"].to(DEVICE)
            labels         = batch["labels"]

            logits = model(input_ids, attention_mask)
            probs  = torch.softmax(logits, dim=-1)
            preds  = logits.argmax(dim=-1).cpu().numpy()

            all_preds.extend(preds)
            all_labels.extend(labels.numpy())
            all_probs.extend(probs.cpu().numpy())

    return np.array(all_preds), np.array(all_labels), np.array(all_probs)


def compute_metrics(preds, labels):
    """Compute Macro F1, per-class Recall, full classification report"""
    log.info("Computing validation metrics...")

    macro_f1  = f1_score(labels, preds, average="macro",  zero_division=0)
    macro_rec = recall_score(labels, preds, average="macro", zero_division=0)

    # Per-class recall — critical for anomaly classes
    per_class_recall = recall_score(
        labels, preds, average=None, zero_division=0
    )
    per_class_f1 = f1_score(
        labels, preds, average=None, zero_division=0
    )

    # Full report
    present_labels = sorted(list(set(labels)))
    target_names   = [LABEL_NAMES.get(l, f"Label_{l}") for l in present_labels]
    report = classification_report(
        labels, preds,
        labels=present_labels,
        target_names=target_names,
        zero_division=0
    )

    log.info(f"  Macro F1:     {macro_f1:.4f}")
    log.info(f"  Macro Recall: {macro_rec:.4f}")
    log.info(f"\nClassification Report:\n{report}")

    metrics = {
        "macro_f1":        round(macro_f1, 4),
        "macro_recall":    round(macro_rec, 4),
        "per_class_recall": {
            LABEL_NAMES.get(i, f"Label_{i}"): round(float(r), 4)
            for i, r in enumerate(per_class_recall)
        },
        "per_class_f1": {
            LABEL_NAMES.get(i, f"Label_{i}"): round(float(f), 4)
            for i, f in enumerate(per_class_f1)
        }
    }

    return metrics, report


def plot_confusion_matrix(preds, labels):
    """Save confusion matrix as PNG"""
    present_labels = sorted(list(set(labels)))
    target_names   = [LABEL_NAMES.get(l, f"Label_{l}") for l in present_labels]

    cm = confusion_matrix(labels, preds, labels=present_labels)
    disp = ConfusionMatrixDisplay(confusion_matrix=cm, display_labels=target_names)

    fig, ax = plt.subplots(figsize=(10, 8))
    disp.plot(ax=ax, cmap="Blues", colorbar=True)
    ax.set_title("Trigger Engine — Confusion Matrix")
    plt.xticks(rotation=45, ha="right")
    plt.tight_layout()

    path = f"{OUTPUT_DIR}/confusion_matrix.png"
    plt.savefig(path)
    plt.close()
    log.info(f"  Confusion matrix saved -> {path}")


def plot_per_class_metrics(metrics):
    """Bar chart of per-class F1 and Recall"""
    classes = list(metrics["per_class_f1"].keys())
    f1_vals = list(metrics["per_class_f1"].values())
    rc_vals = list(metrics["per_class_recall"].values())

    x = np.arange(len(classes))
    width = 0.35

    fig, ax = plt.subplots(figsize=(12, 6))
    ax.bar(x - width/2, f1_vals, width, label="F1 Score",  color="steelblue")
    ax.bar(x + width/2, rc_vals, width, label="Recall",    color="darkorange")

    ax.set_xlabel("Class")
    ax.set_ylabel("Score")
    ax.set_title("Per-Class F1 and Recall — Trigger Engine Validation")
    ax.set_xticks(x)
    ax.set_xticklabels(classes, rotation=45, ha="right")
    ax.legend()
    ax.axhline(y=0.5, color="red", linestyle="--", alpha=0.5, label="0.5 threshold")
    plt.tight_layout()

    path = f"{OUTPUT_DIR}/per_class_metrics.png"
    plt.savefig(path)
    plt.close()
    log.info(f"  Per-class metrics chart saved -> {path}")


def run_fairlearn_bias_detection(preds, labels, test_df):
    """
    Fairlearn MetricFrame bias detection on validation set.
    Slices by source_dataset if available.
    """
    log.info("Running Fairlearn bias detection on validation set...")

    # Use source_dataset as sensitive feature if available
    if "source_dataset" in test_df.columns:
        sensitive = test_df["source_dataset"].values[:len(preds)]
        sensitive_name = "source_dataset"
    else:
        # Fall back to label-based slicing
        sensitive = labels.astype(str)
        sensitive_name = "true_label"

    # Binary anomaly flag — Normal=0 vs Anomaly=1
    binary_labels = (labels != 0).astype(int)
    binary_preds  = (preds  != 0).astype(int)

    mf = MetricFrame(
        metrics={
            "selection_rate": selection_rate,
            "count":          count,
        },
        y_true=binary_labels,
        y_pred=binary_preds,
        sensitive_features=sensitive
    )

    log.info(f"  Fairlearn slice by {sensitive_name}:")
    for group, row in mf.by_group.iterrows():
        log.info(f"    {group}: anomaly_rate={row['selection_rate']:.2%}, count={int(row['count'])}")

    disparity = mf.difference(method="between_groups")
    log.info(f"  Disparity (selection_rate): {disparity['selection_rate']:.4f}")

    bias_detected = disparity["selection_rate"] > 0.1
    if bias_detected:
        log.warning(f"  BIAS DETECTED across {sensitive_name} groups!")
    else:
        log.info("  No significant bias detected")

    bias_report = {
        "sensitive_feature": sensitive_name,
        "disparity":         float(disparity["selection_rate"]),
        "bias_detected":     bool(bias_detected),
        "by_group":          {
            str(g): {
                "anomaly_rate": round(float(row["selection_rate"]), 4),
                "count":        int(row["count"])
            }
            for g, row in mf.by_group.iterrows()
        }
    }

    return bias_report


def run_validation(model_path=None):
    """Full validation pipeline"""
    log.info("=" * 60)
    log.info("Starting Trigger Engine Validation")
    log.info("=" * 60)

    # Load data
    _, val_loader, test_loader, test_df = get_dataloaders(PARQUET_PATH, batch_size=16)

    # Load model
    model = load_model(model_path)

    # Run inference on test set
    log.info("Running inference on test set...")
    preds, labels, probs = run_inference(model, test_loader)

    # Compute metrics
    metrics, report = compute_metrics(preds, labels)

    # Plots
    plot_confusion_matrix(preds, labels)
    plot_per_class_metrics(metrics)

    # Fairlearn bias detection
    bias_report = run_fairlearn_bias_detection(preds, labels, test_df)

    # Save full validation report
    full_report = {
        "metrics":     metrics,
        "bias":        bias_report,
        "model_path":  model_path or "random_weights"
    }

    report_path = f"{OUTPUT_DIR}/validation_report.json"
    with open(report_path, "w") as f:
        json.dump(full_report, f, indent=2)

    log.info(f"\nValidation report saved -> {report_path}")
    log.info(f"Macro F1: {metrics['macro_f1']} | Macro Recall: {metrics['macro_recall']}")

    return full_report


if __name__ == "__main__":
    # Run validation — pass model path if you have a trained model
    # e.g. run_validation("outputs/best_model.pt")
    report = run_validation(model_path=None)
    print(f"\nMacro F1:     {report['metrics']['macro_f1']}")
    print(f"Macro Recall: {report['metrics']['macro_recall']}")
    print(f"Bias detected: {report['bias']['bias_detected']}")