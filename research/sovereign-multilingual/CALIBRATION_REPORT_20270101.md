# SOVEREIGN calibration report — 1 January 2027

## Run 1: bounded CPU execution calibration

- GitHub Actions run: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53137168790
- Commit: `ff4d2f6135aa0fece876e68ec7c154184dbc2d9e`
- Result: workflow completed successfully; all eight steps passed.
- Runtime: CPU; 8 training micro-steps; 8 training, 2 validation and 2 test clips per language.
- Models: `openai/whisper-small` teacher and `openai/whisper-base` student.
- Languages: Hindi, Bengali, Assamese, Gujarati (FLEURS configs `hi_in,bn_in,as_in,gu_in`).
- Dataset: Google FLEURS, CC-BY-4.0.
- Training elapsed time reported by the trainer: 45.33 seconds.

### Observed metrics (not suitable as final quality estimates)

| Split / model | Macro WER | Macro CER | Clips |
|---|---:|---:|---:|
| Validation — teacher | 99.75% | 94.55% | 8 |
| Validation — base student | 99.34% | 99.90% | 8 |
| Validation — adapted student | 99.34% | 99.65% | 8 |
| Test — teacher | 98.48% | 96.94% | 8 |
| Test — base student | 100.00% | 98.10% | 8 |
| Test — adapted student | 99.62% | 97.90% | 8 |

Validation improvement was 0.00 absolute WER, so `release_gate_passed=false`. The test comparison showed a 0.00379 absolute macro-WER reduction for the adapted student relative to the base student, but that is not model-selection evidence and is not statistically meaningful with only two test utterances per language.

### Why these metrics are not a performance claim

The initial CPU calibration constrained generation to 32 new tokens. The reviewed prediction CSVs show many transcripts truncated after only a small prefix. The validation/test sample is also only two utterances per language. These conditions make the absolute error rates dominated by decode truncation and sampling noise. The run verifies training/evaluation mechanics, not useful ASR quality.

### Corrective experiment: Run 3 — failed before completing training

- GitHub Actions run: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53138316808
- Artifact: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53138316808/artifacts/18401018933
- Result: environment setup and Small/Base compatibility checks passed; calibration failed during the training step.
- Runtime: CPU; 32 planned training micro-steps; 16 train, 3 validation and 3 test clips per language; 128-token generation cap.
- Root cause: one sampled training transcript tokenized to 475 decoder tokens, but Whisper Small/Base support at most 448 target positions. The trainer passed the oversized labels to the teacher model, which raised: `ValueError: Labels' sequence length 475 cannot exceed the maximum allowed length of 448 tokens.`
- The first training micro-step was logged; the run did not finish training, produce an adapted checkpoint, run post-training validation, or produce a release decision.

The artifact contains only pre-training baseline metrics and prediction CSVs. On this tiny 12-clip validation sample, the teacher macro WER was 96.95% and the base student's was 108.17%; these are diagnostic outputs only, not model-quality estimates. The prediction examples include severe script/transliteration and incomplete-output issues even at the 128-token decode cap. This indicates that generation/evaluation behavior also needs investigation before treating WER as a meaningful signal. No model was promoted.

### Fixes applied after Run 3

The isolated research branch now:
- caps training target sequences at Whisper's 448 decoder positions while preserving the terminal token (normally EOT);
- keeps the original, complete transcription text as the evaluation reference;
- adds unit tests for long-label truncation, terminal-token preservation and unchanged short labels;
- adds `max_new_tokens` to the checkpoint resume-configuration guard;
- makes periodic checkpoint timing relative to the resumed run's accumulation window, so a resumed final-partial-window checkpoint does not shift the expected checkpoint cadence.

The trainer change triggered a new bounded CPU calibration workflow on the research branch. Its result must be inspected before any claim is made about training or model quality.

## Current state

- Teacher/student compatibility preflight passes for Whisper Small/Base (80 mel bins, 51,865 vocabulary IDs and identical token-to-ID mappings).
- The checkpoint-and-resume smoke test passed in CI run #33.
- CPU calibration run #1 completed but failed its validation promotion gate; its decode cap made the metrics unsuitable as a quality estimate.
- CPU calibration run #3 failed during training because a FLEURS target had 475 tokens, above Whisper's 448-position decoder limit. The error is fixed on the research branch and covered by unit tests.
- Baseline predictions from run #3 also show that generation/evaluation behavior requires more debugging before WER can be trusted.
- No full GPU training has been performed, and no adapter has been promoted.
- No production code, `main` branch, paid compute, live deployment or faculty outreach was touched.
