# ShopVoice Lab — Hinglish benchmark protocol

## Purpose
Compare three public Whisper checkpoints on the same 24 shuffled CoSHE-500 clips, with the same clean and simulated-noisy input waveforms:

- `abhishekgautamm/whisper-base-hinglish` — code-switch-specialized, Romanized output.
- `zindagi-technologies/whisper-small-hindi` — Hindi-specialized, Devanagari output.
- `openai/whisper-base` — general multilingual baseline.

This is an inference/model-selection comparison, not a fine-tuning experiment. All models are evaluated on exactly the same clips and noise realizations.

## Dataset
`Trelis/CoSHE-500`, split `eval`, 500 conversational Hindi-English code-switched clips, 16 kHz mono audio and mixed-script `transcription` references.

**Licence: CC-BY-NC-4.0.** Evaluation only; non-commercial use only. No CoSHE audio is used for training, adaptation, model packaging, or commercial distribution. Attribution: CoSHE / Soket Labs.

Source: https://huggingface.co/datasets/Trelis/CoSHE-500
Original source: https://huggingface.co/datasets/soketlabs/CoSHE-Eval

## Scoring
- Devanagari spans are romanized using the MIT-licensed `indic-transliteration` ITRANS scheme; punctuation is removed, Latin is lower-cased, and letters/marks/numbers are retained.
- Report corpus WER, CER and repeated-trigram fraction.
- This is **not** the LIPI normalization used by the Hinglish checkpoint's model card. Do not compare our small-sample scores directly with the model card's headline values.
- The sample is only 24 clips; confidence intervals and full-set scores are not claimed.

## Model provenance caution
The `abhishekgautamm/whisper-base-hinglish` model card reports 36.6% WER / 19.8% CER on CoSHE-Eval and says public benchmark test sets were not used in training. However, the Hugging Face model metadata also lists `soketlabs/CoSHE-Eval` among dataset tags. That may be an evaluation association rather than training use, but the complete training manifest is not independently verified here. Treat its CoSHE score as publisher-reported, and our CoSHE-500 comparison as exploratory until this provenance is confirmed.

Model card: https://huggingface.co/abhishekgautamm/whisper-base-hinglish

## Noise protocol
- Deterministic additive Gaussian noise at 20 dB SNR.
- Mild 120–6500 Hz band-pass channel simulation.
- The exact same noisy waveform is sent to every model for each clip.
- Synthetic noise is not a replacement for actual phone-call recordings.

## Reproducibility
- Seed: 42.
- CPU-only GitHub Actions runner.
- Script: `research/shopvoice-lab/evaluate_hinglish_models.py`.
- Workflow artifact includes per-clip predictions and model/condition metric JSON files.
