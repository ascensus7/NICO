import argparse
import hashlib
import json
from pathlib import Path
import random
import numpy as np
from PIL import Image
import torch
from torch import nn
from torch.utils.data import Dataset, DataLoader
from torchvision import transforms
from torchvision.models import mobilenet_v3_small, MobileNet_V3_Small_Weights
from nico_game.app import ROOT
from nico_game.catalog import Catalog
from nico_game.dataset import read_manifest


class Images(Dataset):
    def __init__(self, rows, class_ids, training=False):
        self.rows, self.class_ids = rows, class_ids
        self.preprocess = MobileNet_V3_Small_Weights.IMAGENET1K_V1.transforms()
        self.augment = transforms.Compose([transforms.RandomRotation(10), transforms.ColorJitter(brightness=0.15, contrast=0.15)]) if training else None

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        row = self.rows[index]
        with Image.open(row["absolute_path"]) as source:
            image = source.convert("RGB")
        if self.augment is not None:
            image = self.augment(image)
        return self.preprocess(image), self.class_ids.index(row["class_id"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=ROOT / "data" / "manifest.csv")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts")
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--learning-rate", type=float, default=0.001)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--no-pretrained", action="store_true", help="Diagnostic smoke tests only: randomly initialized backbone")
    args = parser.parse_args()
    if args.epochs < 1 or args.batch_size < 1 or args.learning_rate <= 0:
        parser.error("Invalid training parameters")
    torch.set_num_threads(2)
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)
    device = "cuda" if args.device == "auto" and torch.cuda.is_available() else "cpu" if args.device == "auto" else args.device
    class_ids = list(Catalog.load(ROOT / "catalog" / "objects.json").cards) + ["other"]
    rows = read_manifest(args.manifest.resolve(), class_ids)
    splits = {split: [r for r in rows if r["split"] == split] for split in ("train", "validation")}
    for split, selected in splits.items():
        if set(r["class_id"] for r in selected) != set(class_ids):
            raise ValueError(f"Every class including other must be present in {split}")
    loaders = {split: DataLoader(Images(selected, class_ids, training=split == "train"), batch_size=args.batch_size, shuffle=split == "train", num_workers=0) for split, selected in splits.items()}
    weights = None if args.no_pretrained else MobileNet_V3_Small_Weights.IMAGENET1K_V1
    model = mobilenet_v3_small(weights=weights)
    for parameter in model.features.parameters():
        parameter.requires_grad = False
    model.classifier[-1] = nn.Linear(model.classifier[-1].in_features, len(class_ids))
    model.to(device)
    optimizer = torch.optim.AdamW((p for p in model.parameters() if p.requires_grad), lr=args.learning_rate)
    args.output.mkdir(parents=True, exist_ok=True)
    best, history = float("inf"), []
    for epoch in range(args.epochs):
        losses = {}
        for split in ("train", "validation"):
            model.train(split == "train")
            if split == "train":
                model.features.eval()  # frozen batch-normalization statistics
            total, count = 0.0, 0
            for inputs, targets in loaders[split]:
                inputs, targets = inputs.to(device), targets.to(device)
                with torch.set_grad_enabled(split == "train"):
                    logits = model(inputs)
                    loss = nn.functional.cross_entropy(logits, targets)
                    if split == "train":
                        optimizer.zero_grad()
                        loss.backward()
                        optimizer.step()
                total += float(loss.detach()) * len(targets)
                count += len(targets)
            losses[split] = total / count
        history.append({"epoch": epoch + 1, **losses})
        print(history[-1], flush=True)
        if losses["validation"] < best:
            best = losses["validation"]
            checkpoint = {"architecture": "mobilenet_v3_small", "preprocessing": "MobileNet_V3_Small_Weights.IMAGENET1K_V1", "class_ids": class_ids,
                          "state_dict": {k: v.detach().cpu() for k, v in model.state_dict().items()}, "seed": args.seed,
                          "pretrained": not args.no_pretrained, "torch_version": str(torch.__version__), "validation_loss": best,
                          "manifest_sha256": hashlib.sha256(args.manifest.read_bytes()).hexdigest()}
            torch.save(checkpoint, args.output / "model_state.pt")
    (args.output / "classes.json").write_text(json.dumps(class_ids, indent=2), encoding="utf-8")
    (args.output / "preprocess.json").write_text(json.dumps({"weights": "MobileNet_V3_Small_Weights.IMAGENET1K_V1", "input": "RGB", "crop": "central square ROI"}, indent=2), encoding="utf-8")
    (args.output / "training.json").write_text(json.dumps({"history": history, "device": device, "pretrained": not args.no_pretrained, "seed": args.seed}, indent=2), encoding="utf-8")
    (args.output / "split_manifest.csv").write_bytes(args.manifest.read_bytes())
    (args.output / "model_card.md").write_text("# MobileNetV3 Small\n\nTrained on the supplied manifest, with an explicit other class.\n" +
        ("Diagnostic RANDOM-backbone training; not a deployable classifier.\n" if args.no_pretrained else "Pretrained IMAGENET1K_V1 backbone; frozen features.\n") +
        "No test accuracy is claimed. Run evaluate.py on the held-out test split and calibrate thresholds on validation.\n", encoding="utf-8")


if __name__ == "__main__":
    main()

