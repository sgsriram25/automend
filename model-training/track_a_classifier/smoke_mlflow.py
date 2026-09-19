"""Quick test to verify MLflow logging works"""
import mlflow
import os

mlflow.set_tracking_uri(f"file://{os.path.abspath('mlruns')}")
mlflow.set_experiment("trigger_engine_track_a")

with mlflow.start_run():
    mlflow.log_params({
        "lr": 2e-5,
        "batch_size": 16,
        "weight_decay": 0.01,
        "model": "roberta-base",
        "loss_function": "FocalLoss"
    })
    mlflow.log_metrics({
        "train_loss": 0.85,
        "train_f1":   0.42,
        "val_loss":   0.91,
        "val_f1":     0.38,
        "val_recall": 0.35,
    }, step=0)
    mlflow.log_metrics({
        "train_loss": 0.71,
        "train_f1":   0.55,
        "val_loss":   0.78,
        "val_f1":     0.51,
        "val_recall": 0.48,
    }, step=1)
    mlflow.log_metrics({
        "best_val_f1":     0.51,
        "best_val_recall": 0.48,
    })

print("MLflow run logged successfully!")
print(f"\nView UI: mlflow ui --backend-store-uri file://{os.path.abspath('mlruns')}")
print("Then open http://localhost:5000")