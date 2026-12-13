# ShopVoice numeric-slot evaluation

## Purpose
The first WER/CER pass compared numeric digits in the written references with spoken Hindi/English number forms produced by the TTS system. This supplemental metric separately evaluates manually annotated numbers in customer-commerce scenarios.

## Coverage
32 manually annotated slots across order IDs, PINs, dates, delivery times, product variants, sizes, prices, transaction IDs, OTPs, phone numbers, ticket IDs, serial-number fragments and wallet balance.

## Scoring
- Identifier slots are scored against literal digits or contiguous English/Hindi-ITRANS digit names.
- Cardinal slots are scored against literal digits or selected Hindi/English cardinal phrases.
- Each exact target candidate is counted once per slot and condition.
- The scorer runs self-tests covering Hindi digit strings, Hindi cardinal numbers and English cardinal numbers.

## Preliminary post-hoc score on workflow 49134214846
| Model | Clean | Synthetic 15 dB noise |
|---|---:|---:|
| Hinglish Whisper Base | 13/32 (40.6%) | 14/32 (43.8%) |
| General Whisper Base | 2/32 (6.3%) | 0/32 (0%) |

Hinglish checkpoint by slot type:
| Slot type | Clean | Synthetic noise |
|---|---:|---:|
| Identifier digit sequences | 4/13 (30.8%) | 1/13 (7.7%) |
| Cardinal amounts, sizes, dates and times | 9/19 (47.4%) | 13/19 (68.4%) |

## Important limitations
This is a transparent heuristic, not a validated spoken-number parser. A candidate number anywhere in the transcript can match a slot; the parser does not prove that the model associated it with the correct field. Unrecognized pronunciation variants count as misses and require manual review against the audio. Do not present these figures as field accuracy.

The key operational conclusion is that the Hinglish model's relative advantage over general Whisper does not make it safe for transactional identifiers. Long order IDs, OTPs, phone numbers, PINs and serial numbers remain unreliable, especially under noise. A product must require read-back / confirmation for high-impact numbers and must never silently submit a low-confidence identifier.

## Reproducibility
The workflow now runs score_commerce_slots.py after ASR inference and places numeric_slot_summary.json plus numeric_slot_detail.csv in the downloadable artifact.
