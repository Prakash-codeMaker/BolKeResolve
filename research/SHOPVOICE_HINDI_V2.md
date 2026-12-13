# ShopVoice Lab — Hindi ASR v2

## Goal
Improve Hindi speech recognition without treating a small experiment as production evidence.

## Starting checkpoint
- `zindagi-technologies/whisper-small-hindi` (Whisper-small, Hindi-specialized).
- Model card: https://huggingface.co/zindagi-technologies/whisper-small-hindi
- The publisher reports 19.54% WER / 7.74% CER on the full FLEURS `hi_in` test set (418 clips). These are the publisher's numbers, not ShopVoice Lab results.

## v2 experiment
- Dataset: Google FLEURS `hi_in`; 768 shuffled training examples, 64 validation examples, 64 held-out test examples.
- Fine-tuning: LoRA, 100 steps, learning rate 5e-6.
- Training-only augmentation: randomized gain, additive noise at 14–32 dB SNR, and mild band-pass/channel simulation.
- Decoding: 128-token ceiling, 3-gram repetition blocking, repetition penalty 1.08.
- Evaluation: raw and normalized WER/CER, Devanagari character ratio, repeated-trigram fraction, and output/reference length ratio.
- Validation/test audio is not augmented.
- Compute: GitHub-hosted CPU runner; no GPU.

## Important limits
FLEURS is read Hindi speech. This experiment does not establish Hinglish/code-switching performance, commerce vocabulary accuracy, speaker diarization, call-centre noise robustness, or production latency. Synthetic noise augmentation is not a substitute for real customer recordings. Do not claim v2 improved until its held-out test metrics are available and compared to its own unadapted checkpoint baseline.

## Run
https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/49115331305

## Source
https://github.com/Prakash-codeMaker/BolKeResolve/tree/shopvoice-lab-hindi-v2-20261213


## Conversational Hinglish evaluation
The v2 run also evaluates a 48-clip shuffled subset from `Trelis/CoSHE-500`'s `eval` split. It scores:
- Baseline checkpoint on clean conversational Hinglish audio
- Baseline checkpoint on a deterministic noise/channel-augmented copy
- Adapted checkpoint on clean conversational Hinglish audio
- Adapted checkpoint on the same augmented copy

CoSHE-500 is redistributed under CC-BY-NC-4.0 and is used here only as a non-commercial evaluation benchmark. It is never included in the training set. The full benchmark has 500 clips; this CPU run evaluates 48, so results are a smoke-test sample rather than a full benchmark score.

Dataset: https://huggingface.co/datasets/Trelis/CoSHE-500
Original dataset: https://huggingface.co/datasets/soketlabs/CoSHE-Eval
License and attribution must be respected; do not use these evaluation results or the dataset to imply commercial-use rights.
