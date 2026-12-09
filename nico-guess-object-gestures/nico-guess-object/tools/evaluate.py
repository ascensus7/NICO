import argparse
import json
from pathlib import Path
import time
import cv2
import numpy as np
from nico_game.app import ROOT, load_config
from nico_game.catalog import Catalog
from nico_game.dataset import read_manifest
from nico_game.vision import ClipRecognizer, MobileNetRecognizer


def wilson_interval(successes, total):
    if total == 0:
        return None
    z = 1.96
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    half = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5) / denominator
    return [max(0.0, center - half), min(1.0, center + half)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=ROOT / "data" / "manifest.csv")
    parser.add_argument("--checkpoint", type=Path, default=ROOT / "artifacts" / "model_state.pt")
    parser.add_argument("--backend", choices=["clip", "mobilenet"], default="mobilenet")
    parser.add_argument("--split", choices=["validation", "test"], default="test")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "metrics.json")
    args = parser.parse_args()
    catalog = Catalog.load(ROOT / "catalog" / "objects.json")
    classes = list(catalog.cards) + ["other"]
    rows = [r for r in read_manifest(args.manifest.resolve(), classes) if r["split"] == args.split]
    if not rows or set(r["class_id"] for r in rows) != set(classes):
        raise ValueError("The evaluation split must contain every class including other")
    raw_config = json.loads((ROOT / "configs" / "app.json").read_text(encoding="utf-8"))
    thresholds = raw_config["gate"]
    clip_dir = (ROOT / "configs" / raw_config["clip_directory"]).resolve()
    model = ClipRecognizer(clip_dir, catalog) if args.backend == "clip" else MobileNetRecognizer(args.checkpoint, catalog)
    matrix = np.zeros((len(classes), len(classes)), dtype=int)
    known = accepted_known = correct_accepted = unknown = false_accepts = 0
    delays = []
    for index, row in enumerate(rows):
        image = cv2.imread(str(row["absolute_path"]))
        if image is None:
            raise ValueError(f"Invalid image: {row['path']}")
        # Collected images are already ROI crops; do not crop a second time.
        started = time.perf_counter()
        prediction = model.predict(image, index, time.monotonic())
        elapsed = time.perf_counter() - started
        if index > 0:
            delays.append(elapsed)
        matrix[classes.index(row["class_id"]), classes.index(prediction.class_id)] += 1
        accepted = prediction.class_id != "other" and prediction.score >= thresholds["min_score"] and prediction.margin >= thresholds["min_margin"] and prediction.similarity >= thresholds["min_similarity"]
        if row["class_id"] == "other":
            unknown += 1
            false_accepts += int(accepted)
        else:
            known += 1
            accepted_known += int(accepted)
            correct_accepted += int(accepted and prediction.class_id == row["class_id"])
    f1 = []
    for i in range(len(classes) - 1):
        tp = matrix[i, i]
        denominator = matrix[i, :].sum() + matrix[:, i].sum()
        f1.append(float(2 * tp / denominator) if denominator else 0.0)
    metrics = {"backend": args.backend, "split": args.split, "samples": len(rows), "class_ids": classes,
               "confusion_matrix": matrix.tolist(), "macro_f1_known_images": float(np.mean(f1)),
               "known_images": known, "accepted_known_images": accepted_known, "correct_accepted_known_images": correct_accepted,
               "accepted_known_image_precision": correct_accepted / accepted_known if accepted_known else None,
               "known_image_coverage": accepted_known / known if known else None,
               "other_images": unknown, "false_accepts_other_images": false_accepts,
               "other_image_false_accept_rate": false_accepts / unknown if unknown else None,
               "other_image_far_wilson95": wilson_interval(false_accepts, unknown),
               "warm_inference_seconds_p50": float(np.percentile(delays, 50)) if delays else None,
               "warm_inference_seconds_p95": float(np.percentile(delays, 95)) if delays else None,
               "scope": "Single-image metrics. Round stability and unseen-object reliability require separate camera trials."}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
