# SOVEREIGN Indic ASR training and release plan

Status: design only; no fine-tuning or paid compute has been started.  
Target cohort: Assamese (`as`), Bengali (`bn`), Gujarati (`gu`), Hindi (`hi`).

## 1. Evidence-based starting point

The current best baseline candidate is AI4Bharat IndicConformer 600M multilingual hybrid, loaded through the pinned NVIDIA NeMo Curator adapter with NeMo 2.7.2 and its documented multi-softmax compatibility patches.

The initial paired FLEURS validation pilot (3 utterances per language) gave:
- IndicConformer CTC: macro WER 13.74%, macro CER 4.62%, expected-script fraction 100%.
- Whisper Small: macro WER 93.11%, macro CER 84.47%, expected-script fraction 25%.
- Whisper Base: macro WER 109.72%, macro CER 108.44%, expected-script fraction 0%.

This is a model-selection signal, not a production-quality estimate. The 200-utterance benchmark (50 per language), with exact paired Whisper comparisons and stratified bootstrap intervals, is the next gate. FLEURS is predominantly read speech; the conversational/code-mixed target still needs its own consented evaluation.

## 2. Data strategy and rights gates

Use a source registry and record every source's license, original source, revision, access terms, language, duration, speakers, transcript field, and allowed redistribution. Never merge corpora without preserving source attribution at utterance level.

| Source | Language coverage in this plan | Status / use |
|---|---|---|
| Google FLEURS | All four | CC BY 4.0. Use train split for initial supervised experiments; keep validation for model selection and test untouched. Pin revision `70bb2e84b976b7e960aa89f1c648e09c59f894dd`. |
| Mozilla Common Voice 28.0 | Assamese, Bengali, Hindi | CC0 dataset cards; no speaker identification, voice cloning, or re-hosting. Use through Mozilla Data Collective terms. Gujarati v28 is not present in the verified catalogue; Gujari is a different language. |
| OpenSLR SLR53 | Bengali | About 196K utterances, CC BY-SA 4.0. Review attribution/share-alike obligations and source split integrity before training. |
| OpenSLR SLR78 | Gujarati | Multi-speaker Gujarati WAV plus transcript TSV, CC BY-SA 4.0. Review attribution/share-alike obligations and source split integrity before training. |
| AI4Bharat IndicVoices | All four | 11.2K transcribed hours, but gated. CC BY 4.0 metadata; access conditions must be accepted before use. No acceptance or download has occurred. |
| AI4Bharat Kathbath | Bengali, Gujarati, Hindi | Gated; Hub license metadata and card's underlying-text rights need reconciliation. Do not use until rights are reviewed and gate is accepted. |
| LDC-IL Assamese/Gujarati corpora | Assamese, Gujarati | Formal commercial/non-commercial user undertakings; obtain terms and permission before any use. |
| Cossale Gujarati Speech Corpus | Gujarati | Gated aggregate with Apache-2.0 metadata. Audit every upstream component before use; no gate acceptance or download. |

The detailed metadata and links are in [INDICVOICES_DATA_AUDIT.md](INDICVOICES_DATA_AUDIT.md). No gated data, access controls, or licensing conditions may be bypassed.

### Data quality and split rules

1. Decode audio to mono 16 kHz float32 for the initial NeMo recipe; retain original source metadata and never overwrite originals.
2. Preserve `verbatim`, `normalized`, and provider transcript fields separately until reviewed. Do not silently normalize away code-switches, numerals, names or morphology.
3. Deduplicate exact audio using content hashes and near-duplicates using acoustic/text similarity; preserve source references.
4. Split by speaker within each language wherever speaker IDs are valid. If a source has no usable speaker identifiers, keep its official split and do not claim speaker-disjoint validation.
5. Use temperature-balanced sampling (initially proportional to (N_l^{0.5}), then tune on validation) so larger Hindi/Bengali sources do not dominate the shared encoder.
6. Keep FLEURS test untouched. Use a separate speaker-disjoint validation set from training sources for training decisions; reserve an additional final evaluation set for release claims.

## 3. Model development sequence

### Stage A — baseline selection (current)

- Evaluate CTC greedy and RNNT greedy/beam decode on identical utterances.
- Report macro and micro WER/CER, per-language WER/CER, native-script letter fraction, script-pass rate, empty output rate, and 95% stratified bootstrap intervals.
- Keep the model, tokenizer, NeMo version, adapter commit, checkpoint hash, decode configuration and dataset revision fixed in every run.

### Stage B — IndicConformer supervised adaptation

Only begin after an adequately sized, rights-cleared training set is available.

- Start from the official 600M checkpoint and verify tokenizer/vocabulary and language-head compatibility.
- First compare full fine-tuning against a constrained adaptation experiment (freeze early encoder blocks, tune later encoder blocks and CTC/RNNT prediction heads). Record all trainable parameters and the exact config.
- Use the hybrid model's CTC and RNNT objectives if supported by the loaded checkpoint. Compare one objective at a time before tuning weights in a joint objective.
- Keep training speaker-disjoint from validation; select checkpoints only on validation.
- Use early stopping, gradient clipping, mixed precision on GPU, periodic checkpoints and tested resume.
- Use a low learning rate for pretrained layers and a separately tuned head learning rate; choose schedules from a short, logged sweep rather than guessing a long run.

### Stage C — compact independent student

Only after Stage B shows stable gains on all four languages:
- Distill from the best IndicConformer teacher into a smaller Conformer/CTC student that has a verified compatible multilingual tokenizer and explicit language routing.
- Start with a 100–200M parameter engineering target only if the chosen architecture and vocabulary support it; treat the size as a design target, not an existing checkpoint.
- Use transcript CE/CTC loss plus teacher-logit distillation where token spaces and frame alignment are compatible. Add sequence-level pseudo-labeling only after human-audited teacher quality is adequate.
- Train/evaluate per language and macro; reject a compact student if it materially regresses any language or native script.

### Stage D — robust conversational performance

FLEURS alone is not enough. Build a separately consented evaluation with:
- spontaneous and code-mixed speech, including Assamese/Bengali/Gujarati/Hindi with English;
- mobile/telephony bandwidth, background noise, reverberation and overlapping speech;
- dialect, age, gender and regional balance using only consented, privacy-protected metadata;
- domain terms, names, numbers, currency and ASR punctuation/normalization;
- word/character errors, native-script quality, code-switch preservation, latency, real-time factor and peak memory.

Do not release any participant audio, voiceprints, speaker IDs or private metadata. Do not identify speakers or clone voices.

## 4. Release gates

No checkpoint is promoted unless:
1. it beats the fixed baseline on an untouched speaker-disjoint test set;
2. macro and per-language metrics are reported, with no severe regression in any one language;
3. expected-script fraction and script-pass rate meet declared thresholds;
4. predictions and error samples are manually reviewed by fluent speakers;
5. source, model, code and upstream licenses are documented and compatible with the intended distribution;
6. latency, memory, load behaviour and failure modes are measured on target serving hardware;
7. model card, data statement, training configuration, seeds, checksums and evaluation manifests are published.

## 5. Compute and operational constraints

- Free GitHub-hosted CPU runners are for data/logic checks and small inference only.
- The 600M model's 200-clip validation is being evaluated on CPU in bounded batches of eight.
- Full fine-tuning and student distillation require CUDA. Do not start a paid runner, cloud GPU, or gated data access without explicit approval.
- Keep every change on `sovereign-multilingual-student-20270101` until the research and release gates are met. Do not touch `main`, the live deployment or production app during research.

## Current state

- The 12-clip paired baseline established IndicConformer as the better current foundation, but is too small for performance claims.
- The 200-clip FLEURS validation benchmark is in progress with an audio-hash clip identity, pinned dataset revision and 8-clip CPU batches.
- The paired Whisper run waits on a committed frozen manifest.
- No IndicConformer fine-tuning, student training or model promotion has started.
