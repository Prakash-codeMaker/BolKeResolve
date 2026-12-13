# ShopVoice synthetic commerce Hinglish benchmark — results review

**Workflow:** https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/49134214846
**Branch:** shopvoice-commerce-synthetic-20261213
**Result:** successful; all workflow steps passed.

## Main finding

The Hinglish-specialized Whisper Base checkpoint outperformed general Whisper Base on all six scripted categories and both synthetic audio conditions under the ITRANS-normalized scoring. Its absolute error rates remain high. A numeric-reference normalization flaw also means the first WER/CER and anchor results should be treated as a preliminary comparison, not a final accuracy claim.

## Corpus-level metrics as executed

Lower WER/CER is better. WER can exceed 100% when insertions exceed the number of reference words.

| Model | Condition | WER | CER | Exact transcripts | Median latency | RTF |
|---|---|---:|---:|---:|---:|---:|
| Hinglish Whisper Base | Clean | 70.04% | 39.19% | 1/48 | 1.470s | 0.343 |
| General Whisper Base | Clean | 89.48% | 58.28% | 1/48 | 1.382s | 0.323 |
| Hinglish Whisper Base | Synthetic 15 dB noise | 74.01% | 39.56% | 1/48 | 1.483s | 0.345 |
| General Whisper Base | Synthetic 15 dB noise | 103.17% | 66.92% | 1/48 | 1.395s | 0.327 |

Relative to general Whisper, the Hinglish checkpoint's as-scored WER was 21.7% lower on clean speech and 28.3% lower on noisy speech. CER was 32.7% and 40.9% lower. Median inference latency was about 6.4% slower. RTF measures model generation time only, not complete serving latency.

## Category WER

| Category | Hinglish clean | General clean | Hinglish noisy | General noisy |
|---|---:|---:|---:|---:|
| Account support | 80.0% | 83.8% | 75.0% | 87.5% |
| Code-switching | 44.6% | 91.3% | 46.7% | 106.5% |
| Payments and pricing | 78.6% | 85.7% | 79.8% | 103.6% |
| Product catalogue | 72.8% | 85.2% | 80.2% | 98.8% |
| Returns and refunds | 70.4% | 101.2% | 75.3% | 113.6% |
| Tracking and delivery | 76.7% | 89.5% | 89.5% | 108.1% |

The clearest advantage is natural code-switching. Product names, model numbers, tracking identifiers, payment amounts and some support terms remain error-prone.

## Numeric scoring caveat

The workflow's critical-anchor metric used literal phrase matching. The TTS expands many numerals into spoken Hindi: order IDs and OTPs may be read digit by digit, while amounts become Hindi number words. Thus an ASR transcript such as 'chaar aath do...' can reflect the spoken order ID 482719 but fail an anchor check expecting the literal digits. The TTS model card documents these number transformations and warns that 9+ digit identifiers can be slurred or dropped: https://huggingface.co/Indus-Labs/indus-pocket-tts

Do not use the raw critical-anchor recall as an ID-accuracy metric. A supplementary offline diagnostic excluded all anchors containing digits and used a simplified transliteration pass for the remaining text anchors:

| Condition | Hinglish | General |
|---|---:|---:|
| Clean, text-only anchors | 57/84 (67.9%) | 39/84 (46.4%) |
| Noisy, text-only anchors | 49/84 (58.3%) | 21/84 (25.0%) |

This is a diagnostic, not the workflow's official metric or a validated benchmark. The next version should use the TTS normalizer on the reference, manually spot-check synthesized clips, and score ID-digit accuracy, price/amount accuracy and product-variant slots separately.

## Examples and interpretation

- The Hinglish model preserved several natural mixed-language requests substantially better, including the yesterday-payment / confirmation-message utterance.
- It still mangled product names such as Samsung Galaxy M55 5G and Noise Buds X Prime.
- Some long identifiers and product codes were misrecognized. Both models achieved only 1/48 exact full-transcript matches.
- One TTS voice and algorithmic noise do not represent real callers, Indian accent diversity or call-centre acoustic conditions.

## Decision

Keep the Hinglish checkpoint as the leading research candidate for another evaluation round, especially for code-switching. Do not call it production-ready or claim validated customer accuracy. Next gates: TTS-aware number normalization, exact slot metrics, audio spot checks, consented speaker-diverse real recordings, speaker-held-out evaluation, and a separate provenance audit of the Hinglish ASR model's training data.

## Method and attribution

48 original project-authored Hindi/Hinglish phrases across six commerce categories. The audio was generated using Indus-Labs/indus-pocket-tts (model weights CC-BY-4.0; attribution required), followed by deterministic 15 dB phone-band noise. No customer, CoSHE-500 or Common Voice audio was used, and no ASR fine-tuning took place. The ASR model's MIT model-card tag is not by itself a complete training-data rights clearance.