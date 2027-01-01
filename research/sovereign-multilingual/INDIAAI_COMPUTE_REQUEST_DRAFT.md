# SOVEREIGN — IndiaAI compute request (application draft)

**Status:** Draft for applicant and institute review. This is not a submitted application or an institutional endorsement.

## Project title

SOVEREIGN: An auditable, open multilingual speech-recognition research pilot for Indian languages.

## Applicant and institutional details to complete

- Applicant: [Student applicant name]
- Programme / year: B.Tech, Information Technology, third year
- Institution: Bharati Vidyapeeth College of Engineering, Pune
- Faculty endorser: [Faculty member authorized by the institute]
- Institute email / applicant contact: [Complete inside the official portal; do not commit personal details here]
- Proposed project duration: 8–10 weeks after compute access is granted

## Executive summary

SOVEREIGN is an academic research effort to build a reproducible, resource-efficient automatic speech-recognition (ASR) system for Indian languages. The immediate pilot focuses on Hindi, Bengali, Assamese and Gujarati. The objective is to measure whether supervised adaptation of a compact multilingual speech model, combined with teacher–student logit distillation, can improve recognition quality while keeping inference and deployment costs manageable.

The current implementation uses the openly released Whisper Small checkpoint as teacher and Whisper Base as the compact student, with LoRA adaptation and token-level KL distillation. The initial training/evaluation corpus is the official Google FLEURS train, validation and test splits. The pipeline checks audio-feature compatibility and exact tokenizer token-to-ID alignment before training. It reports per-language word error rate (WER), character error rate (CER), and prediction samples.

This is a staged pilot, not a claim that a new foundation model has already been trained from scratch. The funded work will establish a credible baseline, train and evaluate a compact student, document failure cases, and decide whether a larger independent Indic ASR architecture and consented conversational dataset are justified.

## Problem and public-interest value

Speech interfaces remain difficult to deploy reliably across India's linguistic diversity, particularly where language coverage, code-switching, device constraints, and real-world speaking conditions differ from standard read-speech benchmarks. A transparent, reproducible Indian-language ASR research track can help students and local developers evaluate quality, latency, and deployment trade-offs with openly documented methods.

The pilot is deliberately limited to four languages so that quality can be assessed by language instead of hiding failures inside one aggregate score. Subsequent languages will be added only after tokenizer support, data licensing and evaluation methodology are verified.

## Technical approach

1. **Reproducible baseline:** evaluate Whisper Small (teacher) and Whisper Base (unadapted student) on identical FLEURS validation and held-out test examples for each selected language.
2. **Training:** LoRA adaptation of Whisper Base with supervised cross-entropy against human transcripts and KL distillation from a frozen Whisper Small teacher.
3. **Data partitioning:** use the official FLEURS train, validation and test splits; keep the held-out test split out of model-selection and promotion decisions.
4. **Promotion rule:** require a positive macro validation WER improvement and cap per-language validation regression. Report held-out test metrics only after the validation gate is computed.
5. **Error analysis:** inspect per-language prediction samples and categorize errors such as omissions, substitutions, script/normalization issues, and named entities.
6. **Reproducibility:** publish the training recipe, versions, configuration, metrics, prediction samples, checkpoint hashes and limitations. Any public release will follow license and provenance review.

## Dataset and responsible-use plan

- Initial dataset: Google FLEURS, using only its official train, validation and test splits.
- Dataset license: CC-BY-4.0; attribution and applicable license terms will be preserved.
- Model licenses: the selected Whisper Small and Whisper Base model cards declare Apache-2.0.
- The pilot does not use CoSHE-500, which belongs to a separate non-commercial evaluation experiment.
- No private customer recordings, call recordings or personal voice data are included in this training request.
- Any later collection of conversational speech will require documented informed consent, speaker-diverse sampling, a clear retention policy, access controls and separate review before collection or use.
- Raw audio is not included in the training artifacts. Only model files, aggregate metrics and carefully reviewed prediction text will be retained in the experiment output.

## Requested compute bill of materials (BOQ)

| Resource | Requested quantity | Purpose |
|---|---:|---|
| GPU accelerator (preferred) | 1 × NVIDIA L40S.1x, up to 40 instance/GPU-hours | Baseline inference, teacher–student training, evaluation and one controlled repeat/ablation |
| GPU memory | 48 GB VRAM | The portal price list identifies the L40S.1x as a single-card, 48 GB instance. Profile the pipeline before committing the full allocation |
| GPU accelerator (fallback) | 1 × NVIDIA L4.1x, up to 60 instance/GPU-hours | Use if the L40S.1x is unavailable or the provider/portal BOM makes L4 more suitable; 24 GB VRAM |
| Host CPU | 8 vCPU preferred | Audio processing, dataset streaming, evaluation and checkpoint handling |
| Host RAM | 32 GB preferred | Cache processed feature tensors and run model/evaluation jobs |
| Fast temporary storage | 100 GB | Model weights, dataset cache, checkpoints, logs and evaluation outputs |
| Persistent artifact storage | 10–20 GB | Final adapter/merged checkpoint, metrics and reproducibility package |

### GPU-hour allocation

| Work package | GPU-hours |
|---|---:|
| Hardware validation, model load and baseline profiling | 4 |
| Teacher and unadapted-student baseline evaluation | 8 |
| Four-language LoRA + distillation training pilot | 28 |
| Validation, held-out test and error analysis | 12 |
| One controlled ablation/repeat and final export checks | 8 |
| **Total requested** | **60** |

**Indicative portal-rate calculation (checked 1 January 2027):** the live price list shows NVIDIA L40S.1x (one 48 GB GPU) at ₹67.50 per on-demand hour. A 40-hour profiling-and-pilot ceiling is therefore **₹2,700.00** compute-only. The same price list shows NVIDIA L4.1x (one 24 GB GPU) at ₹44.86/hour; 60 hours is **₹2,691.60** compute-only. These alternatives are close in cost; the L40S has twice the listed memory and a higher listed FP16 figure, but no speedup is assumed until measured on this workload. Prefer L40S only if available in the portal's final BOM; otherwise use L4 and recalibrate batch/accumulation settings.

These figures are compute-only estimates: storage, additional platform services, taxes/fees if applicable, rate changes, provider availability and any subsidy decision are excluded. Re-check the live calculator and final empanelled-provider rate before preparing the actual BOM. The planning ceiling will be refined after a short hardware profile. No multi-GPU allocation is requested. Intermediate checkpoints, job timeouts and usage monitoring will limit waste. This draft is not a binding quote or a commitment to purchase compute.

## Milestones and deliverables

| Milestone | Target | Deliverable |
|---|---|---|
| M1 — Reproducibility and baseline | Weeks 1–2 | Environment record, baseline WER/CER by language, data and license manifest |
| M2 — Student training | Weeks 3–5 | LoRA adapter, merged checkpoint, training curves and run configuration |
| M3 — Independent evaluation | Weeks 6–7 | Held-out test metrics by language, reviewed prediction samples, error taxonomy |
| M4 — Final research package | Weeks 8–10 | Model card, reproducibility README, checkpoint hashes, compute-usage report and demo |

## Success criteria

- All four configured languages complete the end-to-end pipeline without tokenizer or feature-shape mismatch.
- Baseline teacher and student are measured on identical validation and test clips.
- The adapted student passes the predeclared validation gate before it is considered for promotion.
- Held-out test results show no material per-language regression relative to the base student; any regression is disclosed rather than hidden.
- Training and evaluation are reproducible from the committed code and recorded configuration.
- A public technical report documents both positive and negative findings.

No numerical WER target is promised before the baseline run. The initial CI smoke checks execution only and is not a model-quality benchmark.

## Current readiness evidence

- An isolated research branch contains the multilingual data pipeline, teacher–student distillation trainer, evaluation code, unit tests and smoke workflow.
- The actual default Whisper Small/Base tokenizer and audio-front-end compatibility preflight has passed in GitHub Actions.
- Ten unit tests and syntax checks have passed in the latest completed CI stages. A dedicated checkpoint/resume smoke is under verification; its outcome must be checked before citing it as passed.
- No full GPU training has been run yet. This application seeks compute for the first real training experiment.

## IndiaAI student-category eligibility and verification route

The official End-User Policy's student category is intended for students with AI/ML projects. The stated student-document requirement is an APAAR ID plus a student profile covering major/minor subjects, publication records and/or AI/ML projects. Students must be endorsed through the portal by the institution-appointed academic faculty verifier/endorser (or the IndiaAI CEO). A generic faculty reference letter is not a substitute for this appointed-verifier workflow.

The policy separately describes onboarding for faculty/staff who wish to act as verifiers: the faculty/staff member needs an institutional endorsement letter from the HOD, Director, Dean, Registrar or equivalent. That is an institutional authorization process for the verifier, not a letter the student should manufacture or sign for them.

**Routing matters:**
- A project request within the stated small-allocation ceiling (up to 5,000 GPU-hours and up to 50 GPUs) that does not request subsidy is routed through the ordinary eligibility-verification workflow.
- Any request that seeks subsidy, as well as requests exceeding the stated limits, is routed to the Project Management and Evaluation Committee (PMEC) for review.
- The policy's subsidy-cap wording is not internally consistent across the document. Do not assume a subsidy percentage. Confirm the current applicable cap and eligibility in the portal or with IndiaAI support before selecting a subsidy option.
- A Bill of Materials must use the service codes, descriptions, units, quantities and current empanelled-provider rates published by the portal. The requested GPU-hours in this draft are planning quantities only; they are not a provider quote or a claim that the selected hardware is currently available.

**Institutional contact request:** identify the currently appointed faculty verifier for the College of Engineering, Pune. The student should use the institution's official process to identify its currently appointed verifier. No faculty member's participation as the appointed verifier is assumed.

## Submission checklist

- [ ] Confirm the student category's current instructions and APAAR ID requirement on the portal.
- [ ] Complete the student profile accurately, including major/minor subjects, verified publications (if any) and AI/ML projects.
- [ ] Ask the college to identify the appointed academic faculty verifier/endorser; do not assume that an ordinary project supervisor is automatically the verifier.
- [ ] Complete the profile and upload only the documents requested by the portal.
- [ ] Decide whether to request subsidy only after checking the current scheme rules and the PMEC route.
- [ ] Populate the BOM using the portal's current empanelled-provider service codes, units and rates rather than estimated market prices.
- [ ] Review the final provider, GPU type, total cost, subsidy decision, payment terms, allocation period and data-handling conditions before accepting compute.
- [ ] After approval, record the allocated provider, GPU type, approved GPU-hours and expiry date before launching jobs.

## Official references

- IndiaAI Compute Portal: https://compute.indiaai.gov.in/
- Portal registration and eligibility FAQ: https://compute.indiaai.gov.in/login
- IndiaAI Compute End-User Policy: https://www.compute.indiaai.gov.in/files/end-user-policy.pdf
- IndiaAI live price list: https://compute.indiaai.gov.in/pricelist
- IndiaAI price calculator: https://compute.indiaai.gov.in/indiaaipricecalculator
- Hugging Face Whisper Small: https://huggingface.co/openai/whisper-small
- Hugging Face Whisper Base: https://huggingface.co/openai/whisper-base
- Google FLEURS dataset: https://huggingface.co/datasets/google/fleurs
