# ShopVoice Lab — preliminary Hinglish model selection

**Decision:** Use `abhishekgautamm/whisper-base-hinglish` as the leading prototype candidate for Hinglish conversational ASR. This is a pilot model-selection decision, not a production or commercial clearance.

## Measured comparison

Run: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/49124780444  
Artifact: `shopvoice-hinglish-compare-49124780444.zip`  
Dataset: 24 shuffled samples from `Trelis/CoSHE-500` evaluation split.  
Licence: CC-BY-NC-4.0; evaluation-only, non-commercial. No CoSHE data was used for training.

| Model | Clean WER | Clean CER | Noisy WER | Noisy CER |
|---|---:|---:|---:|---:|
| `abhishekgautamm/whisper-base-hinglish` | **43.22%** | **19.88%** | **48.13%** | **24.08%** |
| `openai/whisper-base` | 56.72% | 40.84% | 58.00% | 41.75% |
| `zindagi-technologies/whisper-small-hindi` | 91.04% | 74.18% | 90.07% | 72.72% |

All model predictions used the same 24 audio clips and same deterministic 20 dB SNR noise/channel variant. No model was fine-tuned in this comparison.

## Interpretation

- The Hinglish-specific model has the best measured performance on this conversational sample.
- Its WER rose by 4.91 percentage points and CER by 4.20 percentage points under the synthetic noisy condition. Real phone recordings still need testing.
- The Hindi-specialized model performed poorly on this mixed Hindi-English benchmark. Do not continue adapting it as the primary Hinglish candidate without stronger evidence.
- The general Whisper-base model is a useful open baseline, but it trails the Hinglish-specialized checkpoint in this pilot.

## Scoring caveat

The pipeline romanizes Devanagari using ITRANS, lowercases Latin characters, removes punctuation and computes corpus WER/CER. The Hinglish checkpoint's publisher uses a different LIPI normalization. Our 24-clip scores therefore must not be compared directly with its published headline metrics. Script/romanization variants can also affect the score. Predictions are included in the artifact for manual review.

This is a small sample, not a full CoSHE-500 score, confidence interval or independent test of the model's full training-data provenance.

## Prototype-use and licensing caution

The model repository is tagged MIT. However, its model metadata references several upstream speech corpora, including a non-commercial CoSHE dataset. A model-card license tag is not a substitute for verifying training-data rights and redistribution terms. Use the candidate for local research/prototyping only until model provenance and commercial-use rights are confirmed. CoSHE-500 itself is not permitted for commercial use under its CC-BY-NC-4.0 terms.

## Next validation gates

1. Increase the held-out sample from 24 to at least 100–200 clips, stratified by Hindi/English mix, speaker and utterance length.
2. Score using a validated LIPI-compatible normalization and report separate Hindi-span and English-span errors.
3. Test recordings from actual phones and customer environments, with consent and no personal-data retention by default.
4. Measure latency, peak memory, chunk-boundary failures, named-entity accuracy and hallucination rate.
5. Confirm upstream dataset licenses and the checkpoint's complete training provenance before commercial deployment.

## Reproducibility

- Script: `research/shopvoice-lab/evaluate_hinglish_models.py`
- Prototype inference: `research/shopvoice-lab/inference_hinglish.py`
- Comparison workflow: `shopvoice-lab-hinglish-compare-20261213`
- Predictions and metrics: attached Actions artifact (14-day retention).
