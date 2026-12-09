# CLIP verifier — 2.0 / THRISS

Local ONNX CLIP ViT-B/32 image/text encoders and tokenizer from the prepared [THRISS distribution](https://github.com/andylucny/THRISS), model archive [clip.zip](https://www.agentspace.org/download/clip.zip). Files remain in the configured THRISS/project directory. Refer to that distribution and underlying model terms when redistributing weights.

The scene runtime verifies DINO proposals against 24 known category descriptions plus explicit negative descriptions. Supported catalog objects no longer appear among negatives. A lemon was added as an out-of-catalog negative after an observed lemon→orange error. This is an observed-case correction, not independent evidence of general unknown rejection.

Rectangular crops are padded to square with replicated edges, preserving the whole long object instead of center-cropping it. Embeddings are normalized. Acceptance uses raw cosine similarity and relative known/negative margins; enlarging the catalog therefore does not reduce acceptance simply by changing a softmax denominator. Similarities and DINO scores are not confidence probabilities.

Legacy single-crop predict remains for offline tools and returns its own softmax-based Prediction. The v2 game uses verify_region, not that legacy score or temporal StabilityGate. No classifier was trained on a real 24-class NICO dataset. MobileNetV3 data collection/training/evaluation tools remain, without a deployable trained checkpoint.

Only small image diagnostics and laptop camera plumbing have been run. There is no measured class-balanced deployment accuracy, reliable rejection of all unknowns or physical NICO calibration. Current evidence and failure cases: ../docs/validation-v2.md.
