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

## Additional rights-aware speech-data leads

### Mozilla Common Voice 28.0 — useful three-language supplement

The Mozilla Data Collective catalogue lists Common Voice Scripted Speech 28.0 datasets for Assamese, Bengali and Hindi, with CC0-1.0 licensing and MP3 audio. It is not currently a verified all-four-language replacement for IndicVoices.

- Assamese: the v28 catalogue lists a 161.98 MB dataset.
- Bengali: the v28 dataset is 24.86 GB. Its card reports 1,052,649 clips, 1,278.32 recorded hours, 49.31 validated hours and 23,026 speakers.
- Hindi: the v28 dataset is 548.66 MB. Its card reports 19,118 clips, 26.84 recorded hours, 15.33 validated hours and 491 speakers.
- Gujarati: I did not find a Gujarati v28 ASR dataset in the current catalogue. The similarly named **Gujari** dataset is Gojri (locale gju), not Gujarati (gu); it must not be substituted.

Common Voice v28.0 was released 14 December 2026. The official Common Voice documentation says releases from v23 onward are distributed exclusively through Mozilla Data Collective. Dataset-specific pages specify CC0-1.0 and prohibit attempting to identify speakers; the catalogue also prohibits re-hosting/re-sharing the datasets. Use the MCD download and license/usage terms as the source of truth for any accepted corpus.

Sources:
- https://commonvoice.github.io/common-voice-docs/en/datasets/
- https://mozilladatacollective.com/datasets/cmxnx10l300fv07o00x3agpve
- https://mozilladatacollective.com/datasets/cmxnvf0jj00a107o0f9rcrwis
- https://commonvoice.mozilla.org/lss/datasets

The Common Voice catalogue also lists a Bengali Spontaneous Speech v6.0 ASR dataset (about 5.11 MB), but this is a small supplement, not a substitute for broad conversational coverage. Any spontaneous-speech split must be checked for actual clip counts, duration and speaker independence before use.

### OpenSLR SLR78 — Gujarati, multi-speaker, CC BY-SA 4.0

The official OpenSLR page describes a manually quality-checked, crowdsourced Gujarati multi-speaker corpus containing native-speaker WAV recordings and a TSV with anonymized file IDs and transcripts. It is distributed under Creative Commons Attribution-ShareAlike 4.0 International. The download page lists separate female and male archives, approximately 875 MiB and 788 MiB, respectively.

This is a strong candidate for a Gujarati read-speech supplement, subject to the exact license terms and attribution/share-alike implications being reviewed for the intended product. It is not a conversational corpus and has possible transcript errors.

Source:
- https://openslr.org/78/

### OpenSLR SLR53 — Bengali, approximately 196K utterances

The official OpenSLR page lists about 196,000 Bengali ASR utterances, with audio and an utterance/speaker/transcript TSV, under CC BY-SA 4.0. This could supplement Common Voice Bengali and IndicVoices after review of the source's speaker split, transcript quality and license requirements.

Source:
- https://openslr.org/53/

### LDC-IL sentence-aligned corpora — possible but terms-controlled

- **Assamese Sentence Aligned Speech Corpus:** 21,716 segments, approximately 30 hours, released 8 January 2024. The page lists general LDC-IL terms plus commercial and non-commercial user undertakings.
- **Gujarati Raw Speech (Mono):** 26,223 segments, approximately 64.7 hours, 233 speakers across four dialect groupings. The page also lists commercial and non-commercial user undertakings.

These are not assumed to be free/open commercial data. Obtain and review the specific undertaking, fee/permission terms and derivative model conditions before use.

Sources:
- https://data.ldcil.org/assamese-sentence-aligned-speech-corpus
- https://data.ldcil.org/gujarati-raw-speech-corpus-mono

### Gated Gujarati aggregate — do not access without permission

The Hugging Face card [Cossale/gujarati-speech-corpus](https://huggingface.co/datasets/Cossale/gujarati-speech-corpus) describes a merged corpus of 1,115 hours and 365,000 samples from nine source datasets. The Hub currently marks it gated while showing Apache-2.0 metadata. Because it is an aggregate of multiple source corpora, inspect all upstream provenance and redistribution rights before treating Apache-2.0 metadata as sufficient. No access condition has been accepted and no files have been downloaded.

### AI4Bharat Kathbath — three target languages, gated

The official [ai4bharat/Kathbath](https://huggingface.co/datasets/ai4bharat/Kathbath) card describes 1,684 hours of human-labeled speech from 1,218 contributors across 203 districts and 12 Indian languages. It includes Bengali, Gujarati and Hindi, but **not Assamese**.

The repository is currently marked gated. Its Hub metadata tags the dataset as CC-BY-4.0, while the card's licensing text says the dataset packaging is CC0 and separately notes that the underlying raw text comes from IndicCorp and is not owned by the dataset authors. This distinction needs rights review; do not infer that every underlying text/audio component is unrestricted. It could be an important three-language supplement after access and license review, but cannot complete the four-language cohort by itself.

Source:
- https://huggingface.co/datasets/ai4bharat/Kathbath
- https://arxiv.org/abs/2208.11761

No Common Voice or Kathbath files have been downloaded, and no access or usage conditions have been accepted.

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
