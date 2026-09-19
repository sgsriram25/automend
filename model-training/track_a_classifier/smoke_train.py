import pandas as pd
from dataset import TriggerEngineDataset
from torch.utils.data import DataLoader
from model import get_model, get_focal_loss
import torch

df = pd.read_parquet("track_A_combined.parquet").head(50)
dataset = TriggerEngineDataset(df.to_dict("records"))
loader = DataLoader(dataset, batch_size=8, shuffle=True)

model = get_model(num_labels=6, pretrained=False)
loss_fn = get_focal_loss(num_labels=6)
optimizer = torch.optim.AdamW(model.parameters(), lr=2e-5)

for i, batch in enumerate(loader):
    logits = model(batch["input_ids"], batch["attention_mask"])
    loss = loss_fn(logits, batch["labels"])
    loss.backward()
    optimizer.step()
    print(f"Batch {i+1} loss: {loss.item():.4f}")

print("Training loop works!")