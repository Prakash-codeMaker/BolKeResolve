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

### Corrective experiment: Run 3

A second attempt (run #2) was superseded by the workflow update before its training step began; it was cancelled and produced no calibration output. The corrected run #3 fixes the truncated decoding preset and improves sample coverage:
- 128 maximum new tokens;
- 16 training clips, 3 validation clips and 3 test clips per language;
- 32 training micro-steps;
- separate output folder: `outputs/sovereign-multilingual-cpu-calibration-v2`.

Live run #3: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53138316808

At the latest check on 1 January 2027, run #3 had passed environment installation and Small/Base compatibility, and was still executing the calibration step. No run #3 metrics or artifact were available yet. It remains a bounded CPU calibration, not the full GPU pilot. Even if it completes, its sample size is too small for a publishable quality claim. Its purpose is to test whether the first run's extreme WER was principally caused by the decode cap, then decide what to benchmark next.

## Current state

- The teacher/student compatibility preflight is passing.
- The resumable checkpoint-and-resume smoke test passed in CI run #33.
- The first real Small-to-Base four-language CPU calibration completed and exported an adapter and metrics.
- No full GPU run has been performed.
- No checkpoint has been promoted; the first run failed the predeclared validation gate.
- No live deployment, paid compute, or faculty outreach was performed.
