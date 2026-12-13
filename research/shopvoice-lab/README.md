# ShopVoice Lab — Hindi ASR research track

This directory is an isolated research track for evaluating robust Hindi speech recognition. It is separate from the BolKeResolve application-level voice integrations.

## What this run does

- Loads a small, streaming subset of the public `google/fleurs` Hindi (`hi_in`) dataset.
- Evaluates the pretrained `openai/whisper-tiny` checkpoint on a held-out test subset.
- Fine-tunes Whisper-tiny using LoRA adapters on the training split.
- Evaluates the adapted checkpoint on the same validation and test examples.
- Exports adapter weights, prediction samples, WER/CER metrics, package versions and training logs.

Model card: https://huggingface.co/openai/whisper-tiny  
Dataset card: https://huggingface.co/datasets/google/fleurs

## Why GitHub Actions?

The repository is public. The workflow uses a standard GitHub-hosted Ubuntu runner (CPU only) and creates a downloadable artifact. Standard hosted runners are free for public repositories; this is not a GPU run. It does not use paid cloud compute, a Hugging Face token, or any private dataset.

## Run

The workflow `.github/workflows/shopvoice-lab-whisper-smoke.yml` triggers when this branch receives its first workflow commit. Its bounded smoke run uses a small train/validation/test sample and 20 optimizer steps. The workflow can also be dispatched manually once this workflow has been merged to the default branch.

The same script can be run locally:

```bash
python -m pip install -r research/shopvoice-lab/requirements.txt
python research/shopvoice-lab/train_whisper_fleurs.py \
  --train-limit 48 --validation-limit 12 --test-limit 12 \
  --max-steps 20 --output-dir outputs/shopvoice-whisper-smoke
```

The CPU run is a pipeline smoke test, not a production fine-tune. A short run may not improve WER/CER. The report always preserves the measured baseline and adapted results; a negative result is still a valid experiment.

## What this does not claim

- It does not claim Zave-specific or shopping-domain performance.
- It does not use private consumer recordings.
- It does not claim improvement unless held-out metrics show one.
- It is not a replacement for a larger, speaker-diverse Hindi/Hinglish commerce benchmark.
- It does not train a speech foundation model from scratch.

## Next experiment

After the pipeline is verified, expand the training set and collect consented, speaker-diverse commerce utterances covering product names, brands, quantities, sizes, prices and code-switching. Report entity error rate alongside WER/CER and test noise conditions separately.
