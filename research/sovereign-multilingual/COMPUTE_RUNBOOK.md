# SOVEREIGN compute runbook

**Status as of 1 January 2027.** This is a practical execution plan, not a claim that a GPU session has been provisioned. No cloud account has been accessed, no paid instance has been started, and no payment or institutional message has been sent.

## 1. Recommended order

1. **Kaggle free GPU first.** Use it to run a short four-language calibration, profile memory/steps per second, and decide whether the full pilot fits the available quota.
2. **IndiaAI L40S 1x if free compute is insufficient and a paid budget is approved.** The current public price list shows a 48 GB L40S at ₹67.50/hour. A 40-hour ceiling is ₹2,700 compute-only.
3. **IndiaAI L4 1x as the lower hourly-cost fallback.** It has 24 GB and is listed at ₹44.86/hour; 60 hours is ₹2,691.60 compute-only.
4. **Colab free as a fallback for short jobs**, not as the main execution dependency. Its GPU allocation and usage limits are dynamic and not guaranteed.

## 2. Kaggle: free-first route

Official references:
- Kaggle notebook documentation: https://www.kaggle.com/docs/notebooks
- Kaggle GPU tips: https://www.kaggle.com/page/GPU-tips-and-tricks

Kaggle's notebook documentation currently describes free access to one NVIDIA Tesla P100, a queue when capacity is busy, a 12-hour execution limit, 20 GB of auto-saved `/kaggle/working` output, and a P100 notebook profile of 4 CPU cores and 29 GB RAM. Hardware availability and any account quota can change; check the quota shown in the signed-in Kaggle account rather than relying on a fixed weekly allowance.

### Setup

1. Create a Kaggle Notebook.
2. In Notebook Settings, select **Accelerator → GPU** and enable Internet access so the public GitHub repository, Hugging Face models and FLEURS can be downloaded.
3. Run:

```bash
cd /kaggle/working
git clone --single-branch --branch sovereign-multilingual-student-20270101 \
  https://github.com/Prakash-codeMaker/BolKeResolve.git
cd /kaggle/working/BolKeResolve

python - <<'PY'
import torch
print("torch", torch.__version__)
print("cuda available", torch.cuda.is_available())
if torch.cuda.is_available():
    print(torch.cuda.get_device_name(0))
    print("VRAM GiB", round(torch.cuda.get_device_properties(0).total_memory / 1024**3, 2))
else:
    raise SystemExit("Enable a GPU accelerator before training.")
PY

python -m pip install -r research/sovereign-multilingual/requirements.txt
python research/sovereign-multilingual/train_distill.py --check-model-compatibility
```

Do not reinstall PyTorch if the Kaggle image already has a working CUDA-enabled build. The requirements file intentionally leaves PyTorch to the environment so it does not accidentally replace a CUDA wheel with a CPU-only build.

### Calibration run

Start with a smaller run to establish actual step time and VRAM rather than spending the entire quota immediately:

```bash
python research/sovereign-multilingual/train_distill.py \
  --languages hi_in,bn_in,as_in,gu_in \
  --train-per-language 300 \
  --validation-per-language 64 \
  --test-per-language 64 \
  --max-steps 200 \
  --batch-size 1 \
  --gradient-accumulation 8 \
  --checkpoint-every-steps 40 \
  --output-dir /kaggle/working/sovereign-calibration
```

The validation/test sample sizes in this calibration are for engineering feedback only. They are not sufficient for a final quality claim. Record the GPU name, peak memory, training seconds, macro/per-language WER and CER, and whether the validation gate passed.

### Full pilot and recovery

After calibration, use 1,500 training clips per language, 128 validation clips and 128 test clips per language. With a P100, begin at batch size 1 and accumulation 8; only increase batch size after a successful memory check.

```bash
python research/sovereign-multilingual/train_distill.py \
  --languages hi_in,bn_in,as_in,gu_in \
  --train-per-language 1500 --validation-per-language 128 \
  --test-per-language 128 --max-steps 1500 \
  --batch-size 1 --gradient-accumulation 8 \
  --checkpoint-every-steps 80 \
  --output-dir /kaggle/working/sovereign-pilot
```

If the session ends, preserve the entire `sovereign-pilot/` output directory. It contains the checkpoint folders **and** the original baseline metric JSON files needed to compare the resumed model with the original student. Save a notebook version or export the output directory as a private Kaggle Dataset before the session is discarded. In the next session, attach that saved output, copy it back to `/kaggle/working/sovereign-pilot`, and resume from the highest complete `step-XXXXXX` folder:

```bash
python research/sovereign-multilingual/train_distill.py \
  --languages hi_in,bn_in,as_in,gu_in \
  --train-per-language 1500 --validation-per-language 128 \
  --test-per-language 128 --max-steps 1500 \
  --batch-size 1 --gradient-accumulation 8 \
  --checkpoint-every-steps 80 \
  --output-dir /kaggle/working/sovereign-pilot \
  --resume-from /kaggle/working/sovereign-pilot/checkpoints/step-000800
```

Replace `step-000800` with the newest complete checkpoint. Keep the run configuration identical. `--max-steps 1500` means continue until 1,500 total steps, not 1,500 extra steps.

## 3. IndiaAI: costed fallback

Official live price list and calculator:
- https://compute.indiaai.gov.in/pricelist
- https://compute.indiaai.gov.in/indiaaipricecalculator
- Portal: https://compute.indiaai.gov.in/login

Current displayed on-demand entries include:

| Instance | GPU memory | FP16 figure in price list | On-demand rate | Example cap | Compute-only estimate |
|---|---:|---:|---:|---:|---:|
| L4.1x | 24 GB | 242 | ₹44.86/hour | 60 hours | ₹2,691.60 |
| L40S.1x | 48 GB | 733 | ₹67.50/hour | 40 hours | ₹2,700.00 |

At approximately the same ₹2,700 compute-only ceiling, L40S offers twice the listed memory and a materially higher listed FP16 figure. That makes it the better first instance to benchmark if it is selectable and the budget is approved; it does **not** prove a three-times speedup on this particular pipeline. Compare measured end-to-end step time before committing the remaining budget.

These are price-list estimates, not a binding quote. Instance availability, storage, platform services, taxes and the portal's actual bill of materials may change the total. Use the live calculator before provisioning. Start with a 2–4 hour profiling allocation; do not reserve 40–60 hours until measured throughput is known.

The current research request draft is in `INDIAAI_COMPUTE_REQUEST_DRAFT.md`; it is not submitted. The student-category portal path may require institution-side verification. This runbook does not depend on sending faculty messages.

## 4. Why not use the other free GPU routes as the main trainer?

- **Google Colab free:** Google states that GPU access is heavily restricted, resources are not guaranteed, and resource limits change dynamically. The free tier's runtime can be up to 12 hours, but the actual GPU type/availability is not guaranteed. Useful as a fallback, not as the only plan. https://research.google.com/colaboratory/faq.html
- **Hugging Face ZeroGPU:** the current docs describe Gradio-only Spaces integration and a free-account daily quota of five GPU minutes. It is excellent for lightweight inference demos, not a multi-hour training job. https://huggingface.co/docs/hub/spaces-zerogpu
- **NVIDIA Academic Grant:** NVIDIA currently says the Academic Grant Program is not accepting new applications; its listed applicant requirements also specify a full-time faculty member at a qualifying research-degree institution. It is not a direct student application route right now. https://www.nvidia.com/en-in/industries/higher-education-research/academic-grant-program/

## 5. Evidence required before claiming improvement

A completed run must preserve:
- Teacher, unadapted student and adapted student results on the **same** validation and held-out test clips.
- Macro and per-language WER/CER for Hindi, Bengali, Assamese and Gujarati.
- Training settings, seed, hardware, runtime, peak GPU memory and complete checkpoint history.
- Validation-only promotion gate result; the test set must not select a checkpoint.
- Prediction samples for manual error review, without exporting raw audio.

A tiny smoke run proves only that the pipeline runs. A calibration run measures engineering feasibility. Only the full held-out evaluation can support a claim about this pilot's recognition performance. FLEURS is read speech, so this still does not establish robust conversational, noisy-call, code-switched Hinglish or production performance.
