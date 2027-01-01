# SOVEREIGN — student profile for IndiaAI portal

**Draft only.** Enter identity and academic records only in the official IndiaAI portal. This file intentionally excludes personal identity numbers and contact details.

## Academic profile

- Programme: B.Tech, Information Technology
- Institution: Bharati Vidyapeeth (Deemed to be University), College of Engineering, Pune
- Current year: Third year
- Expected graduation: June 2028
- Major subjects: [Enter the subjects shown in the current academic record]
- Minor subjects: [Enter only if formally declared]
- APAAR ID: [Enter directly in the official portal; do not add it to this repository]
- Current cumulative CGPA: [Enter the latest official cumulative figure and its semester coverage]
- Publications: [List only formally published or accepted works with verifiable citations; otherwise state none]

**Academic-score caution:** An older CV in the applicant's records shows 9.74/10, but that figure was documented for Semesters I–II. Do not present it as the current cumulative CGPA unless a current official transcript confirms it.

## AI/ML project profile

### SOVEREIGN — multilingual speech-recognition research pilot
- Built an isolated teacher–student ASR training and evaluation pipeline for Hindi, Bengali, Assamese and Gujarati.
- Uses Google FLEURS official splits, Whisper Small teacher, Whisper Base student, LoRA adaptation, supervised cross-entropy and teacher-logit distillation.
- Added strict audio-feature and tokenizer-ID compatibility checks, identical validation/test baselines, per-language WER/CER reporting and a validation-only promotion gate.
- Verified on GitHub Actions: real Whisper Small/Base compatibility preflight passed; eight unit tests passed; a tiny CPU smoke pipeline passed.
- Current limitation: no full GPU training has been run; smoke metrics are plumbing evidence and not a quality claim.

### Other relevant projects and experience
- IDSIA/SUPSI research placement (Dec 2025–Jan 2026): data collection and augmentation for imitation learning and vision-language-action research workflows.
- LLM Safety Evaluator: automated red-teaming and evaluation workflow; older CV reports 85% detection accuracy on its adversarial test prompts.
- Anomaly detection in simulated LHC-style collision data: ML pipeline on synthetic data, with more than 100,000 observations.
- GAINN: multi-agent AI news pipeline; older CV reports more than 2,000 sign-ups.
- StoryLens: AI research-to-video pipeline; older CV reports more than 1,000 sign-ups.
- Penetration Tester Intern, Ceeras Pvt. Ltd. (Feb–May 2025): security assessments and automated testing workflows.

## Supporting links

- Research branch: https://github.com/Prakash-codeMaker/BolKeResolve/tree/sovereign-multilingual-student-20270101
- Compute request draft: https://github.com/Prakash-codeMaker/BolKeResolve/blob/sovereign-multilingual-student-20270101/research/sovereign-multilingual/INDIAAI_COMPUTE_REQUEST_DRAFT.md
- Latest completed CI run: https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/53132559851

## Verification checklist before portal entry

- [ ] Replace academic subject placeholders from the latest official transcript.
- [ ] Add APAAR ID directly in the official portal only.
- [ ] Confirm the latest cumulative CGPA and semester coverage from the latest official grade card.
- [ ] Add publication entries only if formally published or accepted.
- [ ] Confirm the college-appointed faculty verifier and the institute's authorization process.
- [ ] Use the provider service codes and rates currently displayed in the portal for the BOM.
