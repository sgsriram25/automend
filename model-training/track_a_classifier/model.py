"""
model.py - RoBERTa model with classification head and Focal Loss
for Track A Trigger Engine anomaly classification
"""

import torch
import torch.nn as nn
import torch.nn.functional as F
from transformers import RobertaModel, RobertaConfig
import logging

log = logging.getLogger(__name__)


class FocalLoss(nn.Module):
    """
    Focal Loss — heavily penalizes missing anomaly classes.
    Addresses class imbalance where Normal (label 0) dominates.
    FL(p) = -alpha * (1-p)^gamma * log(p)
    gamma > 0 reduces loss for well-classified examples (Normal)
    and focuses training on hard examples (rare anomalies)
    """
    def __init__(self, num_classes, gamma=2.0, alpha=None):
        super().__init__()
        self.gamma = gamma
        self.num_classes = num_classes

        # Alpha weights per class — higher for minority classes
        if alpha is None:
            self.alpha = torch.ones(num_classes)
        else:
            self.alpha = torch.tensor(alpha, dtype=torch.float)

    def forward(self, logits, labels):
        # Move alpha to same device as logits
        alpha = self.alpha.to(logits.device)

        # Compute softmax probabilities
        probs = F.softmax(logits, dim=-1)

        # Get probability of the true class for each sample
        true_probs = probs.gather(1, labels.unsqueeze(1)).squeeze(1)

        # Focal weight: (1 - p)^gamma
        focal_weight = (1 - true_probs) ** self.gamma

        # Alpha weight for each sample's true class
        alpha_weight = alpha[labels]

        # Compute cross entropy loss
        ce_loss = F.cross_entropy(logits, labels, reduction="none")

        # Apply focal and alpha weights
        loss = alpha_weight * focal_weight * ce_loss

        return loss.mean()


class TriggerEngineModel(nn.Module):
    """
    RoBERTa-base with classification head for anomaly detection.
    Uses CLS token representation for sequence classification.
    """
    def __init__(self, num_labels, dropout=0.1, pretrained=True):
        super().__init__()
        self.num_labels = num_labels

        if pretrained:
            log.info("Loading pretrained roberta-base...")
            self.roberta = RobertaModel.from_pretrained("roberta-base")
        else:
            log.info("Initializing roberta-base from scratch (no pretrained weights)...")
            config = RobertaConfig()
            self.roberta = RobertaModel(config)

        hidden_size = self.roberta.config.hidden_size  # 768 for roberta-base

        # Classification head
        self.classifier = nn.Sequential(
            nn.Dropout(dropout),
            nn.Linear(hidden_size, hidden_size // 2),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, num_labels)
        )

        log.info(f"  Model initialized — {num_labels} classes, hidden_size={hidden_size}")

    def forward(self, input_ids, attention_mask, labels=None):
        # Get RoBERTa outputs
        outputs = self.roberta(
            input_ids=input_ids,
            attention_mask=attention_mask
        )

        # Use CLS token (first token) representation
        cls_output = outputs.last_hidden_state[:, 0, :]

        # Pass through classification head
        logits = self.classifier(cls_output)

        return logits


def get_model(num_labels, pretrained=True):
    """Load model — pretrained roberta-base or fresh init"""
    model = TriggerEngineModel(num_labels=num_labels, pretrained=pretrained)
    total_params = sum(p.numel() for p in model.parameters())
    trainable_params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    log.info(f"  Total params: {total_params:,} | Trainable: {trainable_params:,}")
    return model


def get_focal_loss(num_labels, label_counts=None, gamma=2.0):
    """
    Get Focal Loss with class-aware alpha weights.
    label_counts: dict of {label: count} from training data
    """
    if label_counts:
        total = sum(label_counts.values())
        # Alpha = inverse frequency, normalized
        alpha = [total / (label_counts.get(i, 1) * num_labels) for i in range(num_labels)]
        log.info(f"  Focal Loss alpha weights: {[round(a, 3) for a in alpha]}")
    else:
        alpha = None

    return FocalLoss(num_classes=num_labels, gamma=gamma, alpha=alpha)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    # Test model forward pass
    model = get_model(num_labels=6, pretrained=False)  # False = faster for testing

    # Dummy batch
    batch_size = 4
    seq_len    = 128
    input_ids      = torch.randint(0, 1000, (batch_size, seq_len))
    attention_mask = torch.ones(batch_size, seq_len, dtype=torch.long)
    labels         = torch.randint(0, 6, (batch_size,))

    logits = model(input_ids, attention_mask)
    print(f"\nLogits shape: {logits.shape}")  # Should be [4, 6]

    # Test Focal Loss
    loss_fn = get_focal_loss(num_labels=6)
    loss = loss_fn(logits, labels)
    print(f"Focal Loss: {loss.item():.4f}")
    print("model.py OK!")