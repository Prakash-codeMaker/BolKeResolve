# SOVEREIGN — multilingual teacher/student ASR pilot

This is an isolated research track. It does not change the deployed BolKeResolve application or its Gnani speech integration.

## Initial language cohort

| FLEURS config | Language |
|---|---|
| `hi_in` | Hindi |
| `bn_in` | Bengali |
| `as_in` | Assamese |
| `gu_in` | Gujarati |

This cohort is based on language tokens exposed by the selected multilingual Whisper tokenizer. Odia is not included because the selected tokenizer does not expose an Odia language token; it requires a different verified tokenizer or architecture.

## Method

- **Teacher:** `openai/whisper-small` (Apache-2.0 model-card license).
- **Student:** `openai/whisper-base` (Apache-2.0 model-card license).
- **Data:** `google/fleurs`, official train/validation/test splits only; FLEURS is CC-BY-4.0.
- **Training:** LoRA on the student with token-level KL distillation from the frozen teacher and supervised cross-entropy on human transcripts.
- **Objective:** `CE_WEIGHT * CE + (1 - CE_WEIGHT) * T² * KL(teacher || student)`, with padding masked.
- **Compatibility:** both selected checkpoints use an 80-bin audio frontend and 51,865-token multilingual vocabulary. The trainer additionally compares the complete token-to-ID mappings and processor feature sizes before training. It fails closed on any mismatch.
- **Evaluation:** teacher and unadapted-student validation and test baselines, then adapted-student validation and held-out test, all on the same split examples. The validation promotion gate uses only validation results and never reads test metrics.
- **Promotion gate:** adapted student must improve macro validation WER by more than the configured minimum (default: any positive improvement) and must not regress by more than 0.02 absolute WER in any language. A failed gate still saves the research checkpoint, but marks `release_gate_passed=false`.
- **Outputs:** LoRA adapter, merged checkpoint, tokenizer/feature extractor, metrics, prediction CSVs and run summary.

**Why not Large-v3-Turbo as teacher here?** Its released configuration uses 128 mel bins and vocabulary size 51,866, whereas Whisper Base uses 80 mel bins and vocabulary size 51,865. The current logit-distillation implementation requires aligned audio features and identical token IDs. Large-v3-Turbo needs a separate feature/token alignment design before it can be used safely.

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

Before training, the workflow runs a lightweight preflight that downloads model configs and tokenizer/processor files (not model weights) and confirms that the default Whisper Small/Base pair has identical token IDs and compatible 80-bin input features:

```bash
python research/sovereign-multilingual/train_distill.py --check-model-compatibility
```

Training is restart-safe. Checkpoints include the LoRA adapter, optimizer, mixed-precision scaler, training history and RNG states; they are saved at optimizer boundaries. The final partial gradient-accumulation window is rescaled correctly. A resumed run must use the same model/data/language/optimizer settings, the same output directory (which contains the original baseline metrics), and a larger `--max-steps` value:

```bash
# Start or continue a run; checkpoint every 100 steps.
python research/sovereign-multilingual/train_distill.py \
  --languages hi_in,bn_in,as_in,gu_in \
  --train-per-language 1500 --validation-per-language 128 \
  --test-per-language 128 --max-steps 1500 \
  --batch-size 2 --gradient-accumulation 4 \
  --checkpoint-every-steps 100 \
  --output-dir outputs/sovereign-multilingual-pilot

# Resume from the latest complete checkpoint.
python research/sovereign-multilingual/train_distill.py \
  --languages hi_in,bn_in,as_in,gu_in \
  --train-per-language 1500 --validation-per-language 128 \
  --test-per-language 128 --max-steps 1500 \
  --batch-size 2 --gradient-accumulation 4 \
  --checkpoint-every-steps 100 \
  --output-dir outputs/sovereign-multilingual-pilot \
  --resume-from outputs/sovereign-multilingual-pilot/checkpoints/step-000800
```

`--max-steps` counts **training micro-steps** (forward/backward batches), not optimizer updates and not additional steps. With `--gradient-accumulation 4`, 1,500 micro-steps result in 375 optimizer updates. Checkpoint intervals are also measured in micro-steps and must be divisible by the accumulation factor. Choose a checkpoint directory that exists and has a matching `trainer_state.pt` and `adapter/` subdirectory. The smoke workflow tests an actual stop-and-resume cycle.

For all calibration and diagnostic results, see [CALIBRATION_REPORT_20270101.md](CALIBRATION_REPORT_20270101.md). For a free-first GPU route and the current costed fallback, see [COMPUTE_RUNBOOK.md](COMPUTE_RUNBOOK.md).

## Current diagnostic status

The first completed Small-to-Base CPU calibration (run #4) executed successfully but **failed the predeclared validation promotion gate**: macro validation WER worsened by 1.35 percentage points, with Bengali and Gujarati each regressing beyond the allowed 2-point language threshold. The adapted student's held-out test WER also worsened, though test data did not control the gate. No adapter has been promoted.

Two generation-only diagnostics compared the normal Transformers `language/task` generation arguments with explicit decoder prompt IDs on the same 12 FLEURS validation clips. The methods produced identical WER/CER and expected-script fractions for both Whisper Small and Base, at both 128 and 384 new tokens.

At 384 tokens, none of the 48 generated outputs reached the cap. Expected-script output remained 25% for Whisper Small and 0% for Base; macro WER worsened to 100.81% and 123.80%, respectively. This makes both a simple prompt-interface mismatch and the 128-token generation ceiling unlikely explanations for the wrong-script outputs on this sample. Do not run more training with this Small/Base pair until a better Indic baseline and evaluation protocol are established.

These CPU runs are diagnostic only; the 12-clip validation sample is too small for reliable quality claims and does not establish production readiness.

To run the prompt and decode-cap diagnostic locally:

```bash
python research/sovereign-multilingual/diagnose_generation.py
```

The current diagnostic script uses 384 new tokens and validation clips only. It performs no training and does not access the held-out test split. The completed run is [GitHub Actions run #6](https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53141515581).

## Candidate data and Indic baselines

The planned progression from this baseline to a trainable model is documented in [INDIC_ASR_TRAINING_PLAN.md](INDIC_ASR_TRAINING_PLAN.md). It covers rights-cleared data sources, speaker-disjoint splits, CTC/RNNT adaptation, a compact distilled student, and release gates. It is a design plan only; no fine-tuning or paid compute has been started.


The next work should prioritize a substantially larger, speaker-diverse Indic corpus and a native-script Indic ASR comparator rather than further Whisper Base LoRA tuning.

**Primary data lead: [AI4Bharat IndicVoices](https://huggingface.co/datasets/ai4bharat/IndicVoices).** Its current dataset card lists 23.7K hours of audio, 11.2K transcribed hours, 51K speakers, 400+ districts and 22 languages, with read, extempore and conversational material. The four pilot configurations expose these published train/valid example counts:

| Language | Train examples | Valid examples |
|---|---:|---:|
| Assamese | 469,187 | 5,062 |
| Bengali | 335,367 | 4,009 |
| Gujarati | 216,331 | 2,970 |
| Hindi | 445,160 | 5,530 |

The dataset card lists CC BY 4.0 and supports streaming, but access requires an authenticated Hugging Face token and acceptance of the repository conditions. No acceptance or download has been performed. Before training, verify transcript-field semantics, verification reports and speaker separation. See [INDICVOICES_DATA_AUDIT.md](INDICVOICES_DATA_AUDIT.md) for the data, access, split and license audit.

**IndicConformer paired baseline completed:** the AI4Bharat 600M hybrid adapter loads with NeMo 2.7.2 and its multi-softmax patches. Greedy CTC inference on 12 FLEURS validation clips (3 per target language) produced **macro WER 13.74%, CER 4.62%, and 100% expected-script fraction**. Per-language WER: Assamese 24.07%, Bengali 15.38%, Gujarati 6.67%, Hindi 8.82%. [IndicConformer workflow](https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53161431148) · [Metrics and predictions](https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53161431148/artifacts/18410322409).

A paired comparison then evaluated Whisper Small and Base on the exact same 12 sample IDs, with 384-token generation and identical WER/CER normalization:

| Model | Macro WER | Macro CER | Expected-script fraction |
|---|---:|---:|---:|
| **IndicConformer 600M** | **13.74%** | **4.62%** | **100%** |
| Whisper Small | 93.11% | 84.47% | 25% |
| Whisper Base | 109.72% | 108.44% | 0% |

[Paired Whisper workflow](https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53162420983) · [Paired metrics and predictions](https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53162420983/artifacts/18410323293).

IndicConformer reduced macro WER by 85.25% versus Whisper Small and 87.48% versus Whisper Base on these exact clips. This is strong enough to stop treating Whisper Small/Base as the foundation for this four-language native-script target. **It is not enough to claim production readiness:** only 3 read-speech clips per language on FLEURS validation were evaluated. No training has yet been performed with IndicVoices or an IndicConformer student. See [CALIBRATION_REPORT_20270101.md](CALIBRATION_REPORT_20270101.md) and [INDICVOICES_DATA_AUDIT.md](INDICVOICES_DATA_AUDIT.md).

**Expanded evaluation round underway:** the next run evaluates **50 clips per language (200 total)** with a frozen ID manifest. The scoring reports macro and micro WER/CER, 95% stratified bootstrap intervals, native-script pass rate, empty outputs and per-utterance errors. [IndicConformer benchmark workflow](https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53165740051). The paired Whisper run is deliberately guarded until the manifest is produced and committed; its first guard check stopped before inference. The detailed protocol and status are in [CALIBRATION_REPORT_20270101.md](CALIBRATION_REPORT_20270101.md).

**Additional data leads:** Mozilla Common Voice 28.0 has CC0 scripted ASR data for Assamese, Bengali and Hindi but no verified Gujarati v28 dataset; the similarly named Gujari release is a different language. Common Voice is distributed through Mozilla Data Collective and cannot be re-hosted. OpenSLR SLR78 offers Gujarati multi-speaker recordings and SLR53 offers about 196K Bengali ASR utterances, both CC BY-SA 4.0. LDC-IL has Assamese and Gujarati corpora with formal user undertakings; AI4Bharat Kathbath covers Bengali, Gujarati and Hindi but is gated and its rights/packaging need reconciliation. No gated or undertaking-controlled corpus has been downloaded or accepted. See [INDICVOICES_DATA_AUDIT.md](INDICVOICES_DATA_AUDIT.md).

Candidates currently under review:
- [Bodhan AI / AI4Bharat Indic-Transcribe-core](https://huggingface.co/bodhan-ai/indic-transcribe-core): 25 listed languages including this cohort, native-script output; access is gated and the Indic Open Model License has product-hosting and derivative conditions.
- [AI4Bharat IndicConformer-600M-Multi](https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual): 22 listed Indian languages, MIT license, with access-gated files.
- [AI4Bharat IndicSeamless](https://huggingface.co/ai4bharat/indic-seamless): not an assumed commercial choice because its model card specifies CC-BY-NC-4.0.

No gated weights have been downloaded or accepted, and none of these candidates has been integrated. Verify the complete model and upstream license stack before adoption.

A ready-to-import Kaggle notebook is available at [SOVEREIGN_Kaggle_GPU.ipynb](SOVEREIGN_Kaggle_GPU.ipynb); it defaults to a calibration run and keeps the full pilot separate.

A bounded four-language CPU calibration mode also runs the **actual Whisper Small teacher and Whisper Base student** on small FLEURS samples. It trains for a few steps and records teacher, baseline-student and adapted-student WER/CER. It is intended to measure whether the data/model path works end-to-end on free CPU compute, not to claim useful model quality or replace the GPU pilot:

```bash
python research/sovereign-multilingual/train_distill.py --cpu-calibration \
  --cpu-calibration-steps 32 \
  --cpu-calibration-train-per-language 16 \
  --cpu-calibration-validation-per-language 3 \
  --cpu-calibration-test-per-language 3 \
  --cpu-calibration-max-new-tokens 128 \
  --cpu-calibration-output-dir outputs/sovereign-multilingual-cpu-calibration-v2
```

This mode is run in [the free public-repository GitHub Actions CPU calibration workflow](../../.github/workflows/sovereign-multilingual-cpu-calibration.yml). Public-repository standard GitHub-hosted runners are documented as free and unlimited; they are CPU runners, not GPUs. See [GitHub's runner documentation](https://docs.github.com/en/actions/reference/runners/github-hosted-runners). The full four-language training run still requires CUDA.

The CPU end-to-end smoke path uses Whisper-tiny on a tiny Hindi/Bengali sample:

```bash
python research/sovereign-multilingual/train_distill.py --smoke
```

The smoke test checks the data/model/training/export pipeline; it is not a quality benchmark. The full four-language run requires an operator-managed self-hosted CUDA runner. No hosted GPU spending is started automatically.

**GPU workflow availability:** the opt-in workflow file is currently kept on this isolated feature branch. GitHub only enables `workflow_dispatch` when that workflow file also exists on the repository's default branch. We have deliberately not copied it to `main`, because the default branch is connected to the live Render deployment. Treat the GPU workflow as a prepared template until a safe default-branch or separate runner-trigger arrangement is chosen.

## Release gates

Do not promote a checkpoint unless identical held-out clips show improvement over the base student, no material per-language regression, and teacher/student/prediction outputs pass error review. FLEURS is read speech and does not establish conversational Hinglish, phone-call noise robustness or real-time serving quality. A separate consented, speaker-diverse conversational benchmark, latency/VRAM profiling, licence/provenance review and independent evaluation are mandatory before production.

The pilot does not establish all-22-language coverage. Expand only after dataset rights and tokenizer support are verified for each language. Raw audio is not written to artifacts; only metrics and prediction text are exported.
