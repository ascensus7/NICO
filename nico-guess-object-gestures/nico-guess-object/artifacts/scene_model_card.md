# Multi-object backend — 2.0

Grounding DINO Tiny: [IDEA-Research/grounding-dino-tiny](https://huggingface.co/IDEA-Research/grounding-dino-tiny), revision `a2bb814dd30d776dcf7e30523b00659f4f141c71`. Model card declares Apache-2.0. Safetensors weights: 689,359,096 bytes. Tested with transformers 4.57.3 and PyTorch 2.14.1+cpu. Local files only, no remote code or inference-time download.

24 catalog descriptions are split into groups of 12. The official postprocessor supplies pixel boxes; fast tokenizer offsets map model token scores to exact catalog phrases. The maximum phrase-token score avoids suppressing a class because a descriptive modifier has low confidence. Up to two close class hypotheses per query are verified. Same-class duplicate NMS uses IoU > .75; cross-class suppression is delayed until CLIP verification and uses IoU > .85. This still cannot reliably separate strongly overlapping objects.

Detector threshold .30; crop context 10%; CLIP similarity >= .20, negative margin >= .015, competing-known tolerance .03. These are development thresholds, not calibrated probabilities. The displayed detection score is from DINO, not a measured chance of correctness. The verifier and known limitations are described in model_card.md.

Separate instances retain separate IDs, scoped to the frozen snapshot. No persistent identity tracking, motion inference or per-instance attribute recognition is claimed. A selected instance is fixed for the game session; new snapshots invalidate old selections.

Evidence: catalog-image-smoke.json contains real COCO128 full scenes with annotation matching. additional-image-smoke.json adds real Wikimedia images, annotated crops, a THRISS ball photo, an explicitly composed two-copy diagnostic and a blank control. unknown-smoke.json records the mixed lemon/glasses scene and vehicle-only photos. Some positives are crops or presence-only checks: this is not a held-out accuracy benchmark. Labels image_checked/experimental describe this limited evidence only. See ../docs/validation-v2.md for final counts and remaining work.

CPU scanning is slower than camera display and can take many seconds per image. UI reports elapsed processing time, retains the source snapshot and allows disconnect/exit while inference finishes in the background. Small objects, similar utensils/fruit, occlusion and reflective surfaces remain unreliable. No physically connected NICO camera test or accuracy guarantee is supplied.
