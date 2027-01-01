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


### Run 4: corrected CPU calibration — completed, promotion rejected

- GitHub Actions run: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53139204735
- Artifact: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53139204735/artifacts/18400479863
- Commit: `7ef912406116385d4b8798ac9f8f48b2b7057b73`
- Result: workflow succeeded; training completed and all run artifacts were uploaded.
- Runtime: CPU; 32 training micro-steps; 16 train, 3 validation and 3 test clips per language; 128-token generation cap.
- Languages: Hindi, Bengali, Assamese and Gujarati.
- Training time reported by the trainer: 224.34 seconds.
- Compatibility remained valid: 80 mel bins, 51,865 vocabulary entries and identical teacher/student token-to-ID mappings.
- The decoder-label guard prevented the earlier 475-token failure. A final step-32 checkpoint and LoRA adapter were written.

#### Run 4 metrics

Macro averages (each split: 12 clips, 3 per language):

| Split / model | Macro WER | Macro CER |
|---|---:|---:|
| Validation — teacher Small | 96.95% | 88.81% |
| Validation — Base student before adaptation | 108.17% | 108.06% |
| Validation — Base student after adaptation | 109.52% | 110.07% |
| Test — teacher Small | 107.78% | 96.71% |
| Test — Base student before adaptation | 106.55% | 102.51% |
| Test — Base student after adaptation | 109.63% | 106.62% |

Validation WER deltas (adapted minus base, percentage points):

| Language | Before | After | Delta |
|---|---:|---:|---:|
| Assamese | 108.97% | 106.41% | -2.56 pp |
| Bengali | 115.38% | 119.23% | +3.85 pp |
| Gujarati | 108.33% | 111.11% | +2.78 pp |
| Hindi | 100.00% | 101.33% | +1.33 pp |

Macro validation WER worsened by 1.35 percentage points and macro validation CER worsened by 2.01 points. Bengali and Gujarati exceeded the permitted 2-point WER regression. The release gate correctly returned `false`.

The test comparison is descriptive only: adapted-student macro WER worsened by 3.08 percentage points versus the base student (106.55% to 109.63%). The test set was not used for the promotion gate. With only three utterances per language in each split, these values are not statistically reliable estimates of deployment performance.

#### Prediction audit and next diagnosis

The prediction CSVs show serious baseline weaknesses, not just a training issue:
- The teacher often rendered Bengali, Assamese and Gujarati speech in Latin or Devanagari approximations rather than the reference script.
- Base-student examples include mixed Latin/Arabic output for Hindi, Latin transliteration for Bengali/Assamese/Gujarati, and occasional unrelated or repetitive tokens.
- Several outputs appear semantically incomplete or unrelated to the reference; increasing the generation cap from 32 to 128 did not make the outputs reliable.
- The training loss fell from 2.346 at micro-step 1 to 1.976 at micro-step 32, but validation and test error both worsened. Lower training loss is therefore not evidence of useful generalization.
- The workflow emitted a Whisper generation warning about a conflict between `task=transcribe` and pre-existing `forced_decoder_ids`; the attention-mask warning also appeared. These are concrete items to inspect in a generation-only diagnostic before doing more adaptation.

The next experiment should be a **decoding and baseline suitability diagnostic**, not a larger training run: verify language-token IDs and forced decoder prefixes per language; compare the Transformers `language/task` route against explicit decoder prompt IDs on the same held-out clips; inspect output script and early-EOS/repetition behavior; and benchmark a language-appropriate Indic ASR baseline. Keep the existing held-out test split out of tuning and use a fresh or official benchmark split for any later final comparison.

## Current state

- Teacher/student compatibility preflight passes for Whisper Small/Base (80 mel bins, 51,865 vocabulary IDs and identical token-to-ID mappings).
- The checkpoint-and-resume smoke test passes end-to-end, including the resumed step-3 to step-5 checkpoint run (CI run: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53139244853).
- CPU calibration run #1 completed but its short decode cap made its metrics unsuitable as a quality estimate.
- CPU calibration run #3 failed on a 475-token decoder target. The 448-position guard was added and unit-tested.
- CPU calibration run #4 completed, but adaptation worsened macro validation WER by 1.35 pp and macro test WER by 3.08 pp. Promotion was correctly blocked.
- Run #4 prediction audit found likely generation/language-prompt and baseline-suitability issues. A generation-only diagnostic is needed before another training attempt.
- No full GPU training has been performed; no adapter has been promoted.
- No production code, `main` branch, paid compute, live deployment or faculty outreach was touched.
