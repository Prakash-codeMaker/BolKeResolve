# ShopVoice commerce ASR pilot — protocol and rights

## Objective
Evaluate the leading Hinglish Whisper candidate against general Whisper Base on an original, scripted Hindi/Hinglish commerce-support test set. This branch does not reuse CoSHE-500 audio or transcripts.

## Test material
- 48 original phrases authored for this repository.
- Six scenarios: tracking/delivery, returns/refunds, product catalogue, payments/pricing, account support and code-switching.
- Includes product/model names, sizes, order IDs, OTPs, transaction IDs, PIN codes, prices, dates and discount codes.
- Synthetic audio generated locally using Indus-Labs/indus-pocket-tts. The model card specifies Hindi/Hinglish customer-service speech and CC-BY-4.0 for the model weights. Attribution is included in the report.
- One synthetic voice. No voice cloning, customer recordings or private information.

## Evaluation
Each phrase is evaluated as clean audio and with deterministic algorithmic 15 dB phone-band noise plus a 50 Hz hum. Both Whisper checkpoints receive identical audio. Metrics: ITRANS-normalized WER/CER, category-level scores, exact transcript match, exact critical-anchor phrase recall, CPU latency and real-time factor. Anchor recall is only a phrase-preservation proxy, not semantic slot extraction.

## Rights and limitations
- Text is original and not scraped from customers.
- Attribute Indus-Labs and indus-pocket-tts (CC-BY-4.0): https://huggingface.co/Indus-Labs/indus-pocket-tts. The model card states that it inherits Kyutai prohibited-use terms. Keep synthetic speech clearly labelled; never use it for impersonation or deceptive calls.
- No CoSHE-500 (CC-BY-NC-4.0), Common Voice or customer recordings are used in this experiment.
- A single synthetic voice cannot represent Indian speaker, accent, age, gender, device or speaking-rate diversity.
- Algorithmic noise is not real shop, street, call-centre or mobile-network noise.
- Synthetic results do not establish customer-level accuracy or production readiness.
- The Hinglish ASR candidate's training-data provenance has not been independently cleared; its model-card MIT tag is not a complete data-rights audit.

## Next validation gate
Collect consented recordings under documented data-use agreements, with spontaneous speech, interruptions, overlaps, diverse Indian accents, low-end microphones and permission-cleared background conditions. Hold out entire speakers. Evaluate exact semantic slots for IDs, quantities, amounts, product variants and requested actions, not only WER/CER.
