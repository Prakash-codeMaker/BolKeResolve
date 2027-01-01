# SOVEREIGN — multilingual teacher/student ASR pilot

This is an isolated research track. It does not change the deployed BolKeResolve application or its Gnani speech integration.

## Initial language cohort

| FLEURS config | Language |
|---|---|
| `hi_in` | Hindi |
| `bn_in` | Bengali |
| `as_in` | Assamese |
| `gu_in` | Gujarati |

This cohort is based on the language metadata exposed by the selected Whisper Base student and Whisper Large-v3-Turbo teacher. Odia is not included because this pair does not expose an Odia language token; it requires a different verified teacher/tokenizer or architecture.

## Method

- **Teacher:** `openai/whisper-large-v3-turbo` (MIT model-card license).
- **Student:** `openai/whisper-base` (Apache-2.0 model-card license).
- **Data:** `google/fleurs`, official train/validation/test splits only; FLEURS is CC-BY-4.0.
- **Training:** LoRA on the student with token-level KL distillation from the frozen teacher and supervised cross-entropy on human transcripts.
- **Objective:** `CE_WEIGHT * CE + (1 - CE_WEIGHT) * T² * KL(teacher || student)`, with padding masked.
- **Evaluation:** teacher and unadapted-student validation baselines, then adapted-student validation and held-out test, reported per language and macro average.
- **Outputs:** LoRA adapter, merged checkpoint, tokenizer/feature extractor, metrics, prediction CSVs and run summary.

This is supervised fine-tuning plus teacher-logit distillation, not training a foundation model from scratch. CoSHE-500 is intentionally not loaded; it is non-commercial evaluation material in the separate ShopVoice experiments.

## Run

Install a CUDA-compatible PyTorch build, then:

```bash
python -m pip install -r research/sovereign-multilingual/requirements.txt
python research/sovereign-multilingual/train_distill.py \
  --languages hi_in,bn_in,as_in,gu_in \
  --train-per-language 1500 --validation-per-language 128 \
  --test-per-language 128 --max-steps 1500 \
  --batch-size 2 --gradient-accumulation 4
```

The CPU end-to-end smoke path uses Whisper-tiny on a tiny Hindi/Bengali sample:

```bash
python research/sovereign-multilingual/train_distill.py --smoke
```

The smoke test checks the data/model/training/export pipeline; it is not a quality benchmark. The full four-language run uses the separate manually dispatched workflow and requires an operator-managed self-hosted CUDA runner. No hosted GPU spending is started automatically.

## Release gates

Do not promote the checkpoint unless identical held-out clips show improvement over the base student, no material per-language regression, and teacher/student/prediction outputs pass error review. FLEURS is read speech and does not establish conversational Hinglish, phone-call noise robustness or real-time serving quality. A separate consented, speaker-diverse conversational benchmark, latency/VRAM profiling, licence/provenance review and independent evaluation are mandatory before production.

The pilot does not establish all-22-language coverage. Expand only after dataset rights and tokenizer support are verified for each language. Raw audio is not written to artifacts; only metrics and prediction text are exported.
