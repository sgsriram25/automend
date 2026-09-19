"""
dataset.py - Data loading and preprocessing for Track A Trigger Engine
Loads Format A parquet file and prepares PyTorch DataLoader for RoBERTa fine-tuning
"""

import pandas as pd
import torch
from torch.utils.data import Dataset, DataLoader
from torch.utils.data import WeightedRandomSampler
import ast
import logging
import os
from collections import Counter
from sklearn.model_selection import train_test_split

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

MAX_SEQ_LEN = 128
NUM_LABELS  = 5
LABEL_NAMES = {
    0: "Normal",
    1: "Resource_Exhaustion",
    2: "System_Crash",
    3: "Network_Failure",
    4: "Data_Drift"
}


class TriggerEngineDataset(Dataset):
    def __init__(self, records, max_len=MAX_SEQ_LEN):
        self.records = records
        self.max_len = max_len

    def __len__(self):
        return len(self.records)

    def __getitem__(self, idx):
        row = self.records[idx]

        seq_ids = row["sequence_ids"]
        if isinstance(seq_ids, str):
            seq_ids = ast.literal_eval(seq_ids)
        seq_ids = [int(x) for x in seq_ids]

        seq_ids = seq_ids[: self.max_len - 2]
        input_ids = [0] + seq_ids + [2]
        pad_len = self.max_len - len(input_ids)
        attention_mask = [1] * len(input_ids) + [0] * pad_len
        input_ids = input_ids + [1] * pad_len

        return {
            "input_ids":      torch.tensor(input_ids,      dtype=torch.long),
            "attention_mask": torch.tensor(attention_mask, dtype=torch.long),
            "labels":         torch.tensor(row["label"],   dtype=torch.long),
        }


def load_parquet(path):
    log.info(f"Loading parquet from {path}")
    df = pd.read_parquet(path)
    log.info(f"  Loaded {len(df)} rows")
    log.info(f"  Columns: {df.columns.tolist()}")
    log.info(f"  Label distribution: {dict(Counter(df['label'].tolist()))}")
    return df


def split_data(df, train_ratio=0.8, val_ratio=0.1, seed=42):
    # Remove labels with only 1 sample — can't stratify on them
    label_counts = Counter(df["label"].tolist())
    valid_labels = [label for label, count in label_counts.items() if count >= 2]
    removed = df[~df["label"].isin(valid_labels)]
    df = df[df["label"].isin(valid_labels)].reset_index(drop=True)

    if len(removed) > 0:
        log.warning(f"  Removed {len(removed)} rows with rare labels: {removed['label'].unique().tolist()}")

    train_val, test = train_test_split(
        df, test_size=1 - train_ratio - val_ratio,
        stratify=df["label"], random_state=seed
    )

    val_size = val_ratio / (train_ratio + val_ratio)
    train, val = train_test_split(
        train_val, test_size=val_size,
        stratify=train_val["label"], random_state=seed
    )

    log.info(f"  Train: {len(train)} | Val: {len(val)} | Test: {len(test)}")
    return train.reset_index(drop=True), val.reset_index(drop=True), test.reset_index(drop=True)


def get_weighted_sampler(train_df):
    label_counts = Counter(train_df["label"].tolist())
    total = len(train_df)
    class_weights = {label: total / count for label, count in label_counts.items()}
    sample_weights = [class_weights[label] for label in train_df["label"].tolist()]
    sampler = WeightedRandomSampler(
        weights=sample_weights,
        num_samples=len(sample_weights),
        replacement=True
    )
    log.info(f"  Class weights: { {k: round(v, 2) for k, v in class_weights.items()} }")
    return sampler


def get_dataloaders(parquet_path, batch_size=16, max_len=MAX_SEQ_LEN):
    df = load_parquet(parquet_path)
    train_df, val_df, test_df = split_data(df)

    train_dataset = TriggerEngineDataset(train_df.to_dict("records"), max_len)
    val_dataset   = TriggerEngineDataset(val_df.to_dict("records"),   max_len)
    test_dataset  = TriggerEngineDataset(test_df.to_dict("records"),  max_len)

    sampler = get_weighted_sampler(train_df)

    train_loader = DataLoader(train_dataset, batch_size=batch_size, sampler=sampler)
    val_loader   = DataLoader(val_dataset,   batch_size=batch_size, shuffle=False)
    test_loader  = DataLoader(test_dataset,  batch_size=batch_size, shuffle=False)

    log.info(f"  Train batches: {len(train_loader)} | Val batches: {len(val_loader)} | Test batches: {len(test_loader)}")

    return train_loader, val_loader, test_loader, test_df


if __name__ == "__main__":
    path = "track_A_combined.parquet"
    train_loader, val_loader, test_loader, test_df = get_dataloaders(path)

    batch = next(iter(train_loader))
    print(f"\nBatch input_ids shape:      {batch['input_ids'].shape}")
    print(f"Batch attention_mask shape: {batch['attention_mask'].shape}")
    print(f"Batch labels:               {batch['labels']}")