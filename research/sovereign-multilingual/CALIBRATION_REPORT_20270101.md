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

The next experiment is a **longer-decoding-cap diagnostic**, not another training run. The initial 128-token generation comparison is complete (see below); it is being extended to 384 tokens with per-clip token-cap hit tracking. Any future final comparison must use a fresh or official benchmark split and keep the existing test split out of tuning.

### Run 5: generation-only prompt comparison at 128 tokens — completed

- GitHub Actions run: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53140955515
- Artifact: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53140955515/artifacts/18401933791
- Models: Whisper Small and Whisper Base.
- Data: same 12 FLEURS validation clips as run 4 (3 per language); no training and no held-out test access.
- Compared generation using the Transformers `language/task` arguments against explicit tokenizer-produced decoder prompt IDs.

The two prompt methods produced identical WER, CER and script profiles for both models. This rules against a simple difference between those two generation interfaces as the explanation for the output problem; it does not prove the broader Whisper decoding stack is flawless.

| Model | Macro WER | Macro CER | Expected-script letter fraction |
|---|---:|---:|---:|
| Whisper Small | 96.95% | 88.81% | 25% |
| Whisper Base | 108.17% | 108.06% | 0% |

On this sample, Whisper Small's expected-script output was limited to Hindi; Bengali, Assamese and Gujarati output was not in the expected script. Whisper Base had zero expected-script letter fraction across this cohort. Token IDs were checked against the tokenizer: Hindi `<|hi|>` = 50276, Bengali `<|bn|>` = 50302, Assamese `<|as|>` = 50350 and Gujarati `<|gu|>` = 50333. These tokens exist and the explicit prompt route produced no measurable change.

### Run 6: 384-token generation and truncation check — completed

- GitHub Actions run: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53141515581
- Artifact: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53141515581/artifacts/18402861415
- Both generation prompt paths, both models and all 12 FLEURS validation clips were evaluated at 384 new tokens. No training and no held-out test access occurred.
- The workflow completed successfully and recorded decoder sequence lengths and token-cap hits for every output.

| Model | Macro WER | Macro CER | Expected-script fraction | 384-token cap hits |
|---|---:|---:|---:|---:|
| Whisper Small | 100.81% | 85.76% | 25% | 0 / 24 |
| Whisper Base | 123.80% | 108.06% | 0% | 0 / 24 |

The prompt methods again produced identical outputs and metrics. By language, Whisper Small's WER was Hindi 68.00%, Bengali 103.85%, Assamese 123.08%, and Gujarati 108.33%. Its expected-script fraction remained 100% only for Hindi and 0% for the other three languages. Whisper Base's WER was Hindi 100.00%, Bengali 115.38%, Assamese 108.97%, and Gujarati 170.83%; its expected-script fraction was 0% in all four.

No output reached the 384-token cap. Mean decoder sequence lengths per language ranged from about 62 to 179 tokens for Small and 48 to 167 tokens for Base. Thus, on this sample, the 128-token generation cap was not truncating outputs; raising it to 384 did not improve script correctness and increased macro WER versus the 128-token run by 3.86 pp for Small and 15.63 pp for Base. Small's CER improved by 3.05 pp, while Base's CER was unchanged. These inconsistent changes reinforce that this tiny subset is diagnostic only, not a stable benchmark.

**Conclusion:** a simple decoder-prompt-interface mismatch and a 128-token output ceiling are both unlikely to explain the observed wrong-script outputs on these clips. Whisper Small/Base are currently unsuitable as the student/teacher pair for this four-language native-script target. Stop spending training cycles on this exact pair until a stronger, license-cleared Indic baseline and evaluation pipeline are established.

### Candidate Indic baselines to review — not integrated

### Primary future data source: IndicVoices

The metadata audit is saved in [INDICVOICES_DATA_AUDIT.md](INDICVOICES_DATA_AUDIT.md). The current Hugging Face card lists 23.7K total audio hours, of which 11.2K hours are transcribed, across 22 languages, 51K speakers and 400+ districts. Speech composition is listed as 76% extempore, 15% conversational and 8% read. This is far closer to SOVEREIGN's real-world Indian-language target than tiny read-speech-only calibration samples.

Published train/valid example counts for the four pilot languages:

| Language | Train | Valid |
|---|---:|---:|
| Assamese | 469,187 | 5,062 |
| Bengali | 335,367 | 4,009 |
| Gujarati | 216,331 | 2,970 |
| Hindi | 445,160 | 5,530 |

These are examples, not hours. The card shows CC BY 4.0 and supports streaming, but gated access requires an authenticated Hugging Face token and acceptance of the repository conditions. No dataset weights or audio were downloaded and no gate was accepted. Before training, inspect transcript variants, verification metadata and speaker overlap between splits. Use the provider's official validation split for model selection only after verifying its provenance; keep a separate untouched test source.

A promising benchmark candidate is [Bodhan AI / AI4Bharat Indic-Transcribe-core](https://huggingface.co/bodhan-ai/indic-transcribe-core), a 1.2B FastConformer/Transformer model card listing 25 Indian languages, including all four in this pilot, with native-script output. Its published Voice of India figures are vendor-reported OIWER scores, not comparable to this project's FLEURS WER and not independently reproduced here. Access is gated and requires accepting its Indic Open Model License v1.0; the license allows internal-use modification/distillation but places conditions on third-party hosted inference and derivatives made available to others. Its upstream base-model terms must also be checked before any product use.

[AI4Bharat IndicConformer-600M-Multi](https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual) is a second possible baseline: the model card states 22 Indian languages, including the four target languages, and an MIT license, but the files are access-gated on Hugging Face. The model card itself points users toward Indic-Transcribe as the higher-quality successor.

[AI4Bharat IndicSeamless](https://huggingface.co/ai4bharat/indic-seamless) is not a default commercial candidate: its model card lists CC-BY-NC-4.0. No gated model has been downloaded, accepted, or added to the repository.


### IndicConformer 600M CTC FLEURS validation baseline — completed

The NeMo runtime and model adapter are verified:

- Runtime verification run: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53147160953
- NeMo: 2.7.2; PyTorch: 2.6.0+cpu.
- Pinned NeMo Curator source: `5e0163b6f5a7ab9228e51d8dea51f43c5a69190b`.
- Multi-softmax compatibility patches applied; language routes `as,bn,gu,hi` verified.

The first real baseline run #53148199525 downloaded the full official model, but stopped on incorrect FLEURS config IDs before inference. The config IDs were corrected to `as_in`, `bn_in`, `gu_in`, `hi_in`.

The corrected four-language baseline completed successfully:

- Workflow: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53161431148
- Artifact: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53161431148/artifacts/18410322409
- Model: AI4Bharat IndicConformer 600M multilingual hybrid.
- Decode: greedy CTC on CPU.
- Dataset: Google FLEURS validation; 3 clips per language, 12 total.
- Model load: 23.92 seconds; total decoding: 23.86 seconds on the GitHub-hosted CPU runner.
- Checkpoint SHA-256: `5d33cd4c21b5ec60c51e292b9d8af065b67ad1e80135266a0546ec5c60148426`.
- The model weights are cached by the workflow; no weights are added to Git or uploaded as artifacts.

#### IndicConformer pilot metrics

| Language | WER | CER | Expected-script fraction |
|---|---:|---:|---:|
| Assamese | 24.07% | 6.95% | 100% |
| Bengali | 15.38% | 4.90% | 100% |
| Gujarati | 6.67% | 1.09% | 100% |
| Hindi | 8.82% | 5.54% | 100% |
| **Macro average** | **13.74%** | **4.62%** | **100%** |

The 12 sample IDs were:
- Assamese: `1599, 1551, 1617`
- Bengali: `1597, 1592, 1534`
- Gujarati: `1562, 1559, 1516`
- Hindi: `1607, 1593, 1524`

All outputs used the expected script: Bengali script for Assamese and Bengali, Gujarati script for Gujarati, and Devanagari for Hindi. This is encouraging evidence that the native-Indic model is a much better starting point for this target than the Whisper Small/Base pair tested earlier. However, 3 clips per language are far too few to estimate production quality, dialect coverage or robust performance. Several predictions also contain lexical/orthographic differences, especially in Assamese; the result is a pilot, not a promotion gate.

#### Exact-clip Whisper comparison — completed

The paired comparison used the exact same 12 FLEURS validation clips and the same references for all three models. Whisper Small and Base used language/task generation with a 384-token cap; IndicConformer used greedy CTC. All scores use the same project WER/CER normalization.

- Workflow: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53162420983
- Artifact: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53162420983/artifacts/18410323293
- Combined local comparison package: `SOVEREIGN_paired_ASR_results.zip` (metrics, exact sample IDs and all three models' text predictions).

| Model | Macro WER | Macro CER | Expected-script fraction |
|---|---:|---:|---:|
| **IndicConformer 600M** | **13.74%** | **4.62%** | **100%** |
| Whisper Small | 93.11% | 84.47% | 25% |
| Whisper Base | 109.72% | 108.44% | 0% |

IndicConformer reduced macro WER by 85.25% relative to Whisper Small and 87.48% relative to Whisper Base on this sample. Its expected-script fraction was 100% for all four languages; Whisper Small produced expected-script output only for Hindi, and Whisper Base did not produce expected-script output for any target language.

Per-language WER comparison:

| Language | IndicConformer | Whisper Small | Whisper Base |
|---|---:|---:|---:|
| Assamese | 24.07% | 107.41% | 105.56% |
| Bengali | 15.38% | 98.08% | 115.38% |
| Gujarati | 6.67% | 106.67% | 115.00% |
| Hindi | 8.82% | 60.29% | 102.94% |

Whisper Small decode time was 51.38 seconds for the 12 clips; Whisper Base was 13.59 seconds. IndicConformer decode time was 23.86 seconds, with 23.92 seconds model load. These are measurements from separate hosted CPU jobs and are not controlled hardware latency benchmarks.

**Interpretation:** these paired results strongly reject Whisper Small/Base as the current teacher/student foundation for this four-language native-script objective. IndicConformer is the better baseline candidate to build around. But this is still only 3 read-speech clips per language, on FLEURS validation. It does not establish dialect coverage, conversational/code-mixed robustness, noise robustness, generalization or production readiness. CTC and Whisper language/task generation are also different decoding approaches; the comparison is of deployed baseline outputs, not an architecture-controlled experiment.

No model is promoted. A larger, speaker-diverse evaluation and a separate untouched test benchmark are still required before any release or training decision.

### Expanded 200-clip benchmark — in progress

The 12-clip pilot was useful for choosing a baseline, but its confidence is limited. The next benchmark round expands to 50 clips per language (200 total) and introduces:
- deterministic FLEURS validation sampling with a frozen JSON ID manifest;
- identical clip IDs across IndicConformer, Whisper Small and Whisper Base;
- both equal-language macro and pooled micro WER/CER;
- 2,000-resample, per-language stratified bootstrap 95% confidence intervals;
- expected-script letter fraction, per-utterance script-pass rate and empty-output rate;
- per-utterance WER/CER and reference token/character counts.

Initial IndicConformer benchmark workflow #53165740051:
https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53165740051

It passed NeMo 2.7.2 installation, pinned adapter checkout, Python compilation and checkpoint-cache restoration, but the unbounded 200-waveform batch held the CPU inference step for an extended period without visible progress logs. A bounded 8-clip batch implementation was added so duration-sorted utterances are decoded in memory-safe batches, with a progress record after each batch.

The bounded-batch retry is workflow #53168960490:
https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53168960490

It is rebuilding the verified NeMo environment and will reuse the cached checkpoint. The original run has not yet released its runner; the retry uses a separate concurrency group. No expanded metrics or manifest are available yet.

The paired Whisper workflow was intentionally blocked by its preflight because the frozen manifest had not yet been produced:
https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53165765002

Once run #53165740051 uploads the manifest, commit that exact manifest to `fleurs_benchmark_manifest_50.json`; the paired workflow will then evaluate Small/Base on those exact 200 clips. The first guard failure is expected and did not load Whisper weights or run inference.

## Current state

- Teacher/student compatibility preflight passes for Whisper Small/Base (80 mel bins, 51,865 vocabulary IDs and identical token-to-ID mappings).
- Unit tests and two end-to-end checkpoint/resume smoke runs after the 448-token fix passed. Latest smoke: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53141515583.
- CPU calibration run #1 completed but its 32-token decode cap made its metrics unsuitable as a quality estimate.
- CPU calibration run #3 failed on a 475-token decoder target. The 448-position guard was added and unit-tested.
- CPU calibration run #4 completed, but adaptation worsened macro validation WER by 1.35 pp and macro test WER by 3.08 pp. Promotion was correctly blocked.
- Run #5 showed identical results for `language/task` kwargs and explicit decoder prompts at 128 tokens; Whisper Small native-script fraction was 25%, and Base was 0% on the 12-clip sample.
- Run #6 completed a 384-token generation diagnostic: none of 48 outputs reached the cap; expected-script fraction stayed at 25% for Small and 0% for Base. A simple token-cap explanation is unlikely on this sample.
- IndicVoices is the preferred next data-source audit: metadata lists large train/valid splits for all four languages and 11.2K transcribed hours overall. Its CC BY 4.0 dataset is access-gated; no access condition has been accepted. See INDICVOICES_DATA_AUDIT.md.
- IndicConformer adapter runtime verification passed on NeMo 2.7.2 / CPU PyTorch 2.6.0; custom patches apply and all four target language codes are supported (run #53147160953).
- The first IndicConformer attempt #53148199525 downloaded the checkpoint but stopped before inference on invalid FLEURS config IDs. These are corrected.
- IndicConformer 600M CTC baseline run #53161431148 completed on 12 FLEURS validation clips: macro WER 13.74%, CER 4.62%, and 100% expected-script fraction. This is a small pilot, not a statistically reliable benchmark. Artifact: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53161431148/artifacts/18410322409.
- Exact-clip Whisper Small/Base comparison completed on the same 12 IDs (workflow #53162420983): Whisper Small macro WER 93.11%, Base 109.72%, versus IndicConformer 13.74%; expected-script fraction 25% and 0% for Whisper, 100% for IndicConformer. This is encouraging but only a 12-clip validation pilot.
- Expanded 200-clip IndicConformer benchmark is active on FLEURS validation (50 per language) with bootstrap and native-script metrics; paired Whisper run is gated on its frozen manifest.
- No full GPU training has been performed; no adapter has been promoted.
- No production code, `main` branch, paid compute, gated model access, live deployment or faculty outreach was touched.
