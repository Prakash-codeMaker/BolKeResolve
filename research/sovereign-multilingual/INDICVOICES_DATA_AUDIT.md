# IndicVoices dataset audit for SOVEREIGN

Audit date: 1 January 2027  
Purpose: identify a rights-aware, native-Indic speech source to replace the tiny CPU calibration subset. This is a metadata audit only. No gated audio or model weights were downloaded.

## Executive finding

IndicVoices is a far more relevant data candidate than the 16-training-clip-per-language FLEURS calibration used in the current Whisper Small/Base pilot. Its current Hugging Face dataset card states 23.7K total audio hours, 11.2K transcribed hours, 51K speakers, 400+ Indian districts and 22 languages. The mix is reported as 8% read, 76% extempore and 15% conversational speech. The card's update for 11,200 transcribed hours is dated 23 December 2025.

Source: https://huggingface.co/datasets/ai4bharat/IndicVoices

## Target-language split inventory

The published dataset metadata exposes language-specific train and valid splits. The following counts are example counts, not hours:

| Language | Config | Train examples | Valid examples |
|---|---|---:|---:|
| Assamese | assamese | 469,187 | 5,062 |
| Bengali | bengali | 335,367 | 4,009 |
| Gujarati | gujarati | 216,331 | 2,970 |
| Hindi | hindi | 445,160 | 5,530 |
| **Total** | | **1,466,045** | **17,571** |

Source: the per-config dataset_info metadata in the linked dataset card. The visible card lists train and valid splits for these configurations; do not assume that a separate public test split exists.

## Available fields and data hygiene

The dataset card declares audio plus text and metadata fields including:

- Audio and transcript: audio_filepath, text, duration, lang, samples.
- Transcript variants: verbatim, normalized, unsanitized_verbatim, unsanitized_normalized.
- Speaker/context metadata: speaker_id, scenario, task_name, gender, age_group, job_type, qualification, area, district, state, occupation.
- Quality/verification metadata: verification_report.

Do not select a transcript field by guesswork. Read the provider's annotation guidelines and measure the effect of text, verbatim and normalized before fixing the training target. Treat speaker and demographic/location metadata as controlled research metadata: use it for aggregation and split audits, but do not put speaker identifiers or unnecessary demographic fields into released model artifacts.

The first data audit should check:
1. missing/empty audio or transcript;
2. duration outliers and sample-rate/channel assumptions;
3. duplicate audio and near-duplicate transcripts;
4. language/config correctness and native-script distribution;
5. verification_report status and transcript normalization differences;
6. speaker overlap between train and valid using speaker_id;
7. balance by district, scenario and speech type without leaking speaker identifiers.

If the provider's existing train/valid speaker separation is not guaranteed, create a speaker-disjoint split from train and keep the official valid split intact for the first round of comparison. Hold out FLEURS test or a separate untouched benchmark for final reporting; never tune on that held-out set.

## License, access and size constraints

- Dataset card license: **CC BY 4.0**. Include attribution and the dataset citation in any derived dataset/model documentation; review the complete license and the provider's dataset terms before redistribution.
- Hugging Face access requires an active access token and acceptance of the repository's access conditions. The dataset card instructs users to use an authenticated token; the model account in this workflow has not accepted the gate.
- The full card reports approximately 745 GB total file size. The card supports streaming=True through the datasets library, which is preferable to pulling the full corpus into a hosted runner.
- The AI4Bharat website currently says it is moving datasets to Hugging Face. The dataset card is the actionable current location, subject to its access gate.

No token, gate acceptance, or download was attempted in this audit. Do not bypass the gate or use an unapproved mirror.

## Candidate ASR checkpoints

### AI4Bharat IndicConformer-600M-Multi

- Architecture: multilingual Conformer with hybrid CTC + RNNT decoding.
- Coverage: 22 scheduled Indian languages, including Assamese, Bengali, Gujarati and Hindi.
- Model card declares MIT license, but the Hugging Face repository requires accepting an access condition. The AI4Bharat GitHub repository also links to a public .nemo multilingual checkpoint and specifies its NeMo-based inference path.
- The provider's newer model card says Indic-Transcribe is now available and has better transcription quality, so treat IndicConformer as a permissive benchmark candidate, not an assumed top performer.

Sources:
- https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual
- https://github.com/AI4Bharat/IndicConformerASR

### Bodhan AI / AI4Bharat Indic-Transcribe-core

- Model card lists 25 Indian languages, including all four target languages, native-script output and code-mixing.
- Architecture: 1.2B-parameter FastConformer encoder plus Transformer decoder.
- Its model card publishes Voice of India OIWER values. These are provider-reported results on a different benchmark and are not comparable to the project's FLEURS WER/CER; they must be reproduced on a common benchmark.
- Access is gated. The Indic Open Model License v1.0 permits internal-use fine-tuning/distillation, but imposes conditions on third-party hosted inference and derivatives made available to others. Check the upstream nvidia/canary-1b-v2 license as well before adopting it.

Sources:
- https://huggingface.co/bodhan-ai/indic-transcribe-core
- https://github.com/Bodhan-AI/bodhan-model-info/blob/main/licenses/indic-open-model-license/v1/Indic_Open_Model_License.md

### IndicSeamless

Not a default commercial candidate: its model card specifies CC-BY-NC-4.0. Avoid integrating it into a commercial product unless separate rights are obtained.

Source: https://huggingface.co/ai4bharat/indic-seamless

## Recommended next work sequence

1. Freeze the current Whisper Small/Base pilot. Do not spend more training cycles on this pair for the four-language native-script objective; run #4 failed the validation promotion gate and the 384-token diagnostic found no generation-cap hits on its sample.
2. Once IndicVoices access is properly accepted, run a streaming metadata-only audit first. Record exact config revisions, sample counts, durations, script proportions, transcript-field differences, and speaker overlap before downloading audio or starting training.
3. Use an Indic-native model as the first comparator. Prefer a license-clear IndicConformer checkpoint if its complete model and code provenance is confirmed. Compare it to Indic-Transcribe-core only after its gate and license conditions are reviewed.
4. Evaluate on the same untouched audio with WER, CER, native-script accuracy, and an orthographically-informed/transliteration-aware score. Report each score separately; transliteration-tolerant scoring must not mask native-script failures.
5. Only then design self-owned training: speaker-disjoint, language-balanced, multi-domain training; validation-only checkpoint selection; untouched test; robust augmentation for telephony/noise; and a fresh, consented code-mixed conversational evaluation.
6. Full training will require CUDA capacity. Do not launch paid compute or accept gated terms without explicit authorization.

## Current state

- This audit is based on published dataset/model metadata only.
- No IndicVoices audio or Indic model weights have been downloaded.
- No Hugging Face access condition has been accepted.
- No paid compute, production deployment, or main-branch change has been made.
