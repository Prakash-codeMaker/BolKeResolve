#!/usr/bin/env python3
"""Bounded Hindi Whisper LoRA adaptation with normalized and repetition-aware evaluation.

This script deliberately reports small-subset metrics as a smoke experiment.
It never presents synthetic speech or a small benchmark as production ASR.
"""
from __future__ import annotations

import argparse
import csv
import json
import io
import math
import os
import platform
import random
import re
import time
import unicodedata
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, resample_poly, sosfilt
import torch
from datasets import Audio, Dataset, load_dataset
from jiwer import cer, wer
from peft import LoraConfig, get_peft_model
from transformers import (
    Seq2SeqTrainer,
    Seq2SeqTrainingArguments,
    WhisperForConditionalGeneration,
    WhisperProcessor,
)

MODEL_ID = "zindagi-technologies/whisper-small-hindi"
DATASET_ID = "google/fleurs"
DATASET_CONFIG = "hi_in"
LANGUAGE = "hindi"
SAMPLE_RATE = 16_000
SEED = 42


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--train-limit", type=int, default=48)
    p.add_argument("--validation-limit", type=int, default=12)
    p.add_argument("--test-limit", type=int, default=12)
    p.add_argument("--coshe-limit", type=int, default=48)
    p.add_argument("--max-steps", type=int, default=600)
    p.add_argument("--max-new-tokens", type=int, default=128)
    p.add_argument("--no-repeat-ngram-size", type=int, default=3)
    p.add_argument("--repetition-penalty", type=float, default=1.08)
    p.add_argument("--learning-rate", type=float, default=5e-6)
    p.add_argument("--output-dir", default="outputs/shopvoice-whisper-hindi-v2")
    p.add_argument("--model", default=MODEL_ID)
    return p.parse_args()


def load_examples(split: str, limit: int):
    """Stream FLEURS and decode audio bytes without the optional librosa decoder."""
    stream = load_dataset(DATASET_ID, DATASET_CONFIG, split=split, streaming=True)
    # Shuffle a bounded streaming buffer so the small experiment is not just
    # the first contiguous shard of FLEURS. Official splits remain disjoint.
    split_offset = {"train": 0, "validation": 1, "test": 2}.get(split, 3)
    stream = stream.shuffle(seed=SEED + split_offset, buffer_size=2048)
    stream = stream.cast_column("audio", Audio(decode=False))
    rows = []
    for item in stream:
        audio = item["audio"]
        text = (item.get("transcription") or "").strip()
        if not text or audio is None:
            continue
        payload = audio.get("bytes")
        source_path = audio.get("path")
        if payload is not None:
            arr, source_rate = sf.read(io.BytesIO(payload), dtype="float32")
        elif source_path:
            arr, source_rate = sf.read(source_path, dtype="float32")
        else:
            continue
        if arr.ndim == 2:
            arr = arr.mean(axis=1)
        if source_rate != SAMPLE_RATE:
            factor = math.gcd(int(source_rate), SAMPLE_RATE)
            arr = resample_poly(
                arr, SAMPLE_RATE // factor, int(source_rate) // factor
            ).astype(np.float32)
        if arr.ndim != 1 or len(arr) < SAMPLE_RATE // 2:
            continue
        rows.append({"audio": np.asarray(arr, dtype=np.float32), "text": text, "sampling_rate": SAMPLE_RATE})
        if len(rows) % 8 == 0:
            print(f"Loaded {len(rows)}/{limit} clips from {split}", flush=True)
        if len(rows) >= limit:
            break
    if len(rows) < limit:
        print(f"WARNING: split={split} yielded {len(rows)} of {limit} requested examples", flush=True)
    if not rows:
        raise RuntimeError(f"No usable examples were loaded from FLEURS split {split}")
    return rows


def load_coshe_examples(limit: int):
    """Load held-out conversational Hinglish clips (evaluation-only dataset)."""
    stream = load_dataset("Trelis/CoSHE-500", split="eval", streaming=True)
    stream = stream.shuffle(seed=SEED + 25, buffer_size=500)
    stream = stream.cast_column("audio", Audio(decode=False))
    rows = []
    for item in stream:
        audio = item.get("audio")
        text = (item.get("transcription") or item.get("text") or "").strip()
        if not text or not audio:
            continue
        payload = audio.get("bytes")
        source_path = audio.get("path")
        if payload is not None:
            arr, source_rate = sf.read(io.BytesIO(payload), dtype="float32")
        elif source_path:
            arr, source_rate = sf.read(source_path, dtype="float32")
        else:
            continue
        if arr.ndim == 2:
            arr = arr.mean(axis=1)
        if source_rate != SAMPLE_RATE:
            factor = math.gcd(int(source_rate), SAMPLE_RATE)
            arr = resample_poly(
                arr, SAMPLE_RATE // factor, int(source_rate) // factor
            ).astype(np.float32)
        if arr.ndim != 1 or len(arr) < SAMPLE_RATE // 2:
            continue
        rows.append({
            "audio": np.asarray(arr, dtype=np.float32),
            "text": text,
            "sampling_rate": SAMPLE_RATE,
        })
        if len(rows) >= limit:
            break
    if not rows:
        raise RuntimeError("No usable clips loaded from Trelis/CoSHE-500 eval split")
    print(f"Loaded {len(rows)}/{limit} CoSHE conversational clips", flush=True)
    return rows


def augment_training_audio(audio: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Apply deterministic-per-run gain, noise and mild band-limit augmentation."""
    x = np.asarray(audio, dtype=np.float32).copy()
    if rng.random() < 0.75:
        x *= float(rng.uniform(0.75, 1.20))
    if rng.random() < 0.80:
        signal_rms = float(np.sqrt(np.mean(x * x) + 1e-9))
        snr_db = float(rng.uniform(14.0, 32.0))
        noise_rms = signal_rms / (10.0 ** (snr_db / 20.0))
        x += rng.normal(0.0, noise_rms, size=x.shape).astype(np.float32)
    if rng.random() < 0.25:
        low = float(rng.uniform(80.0, 220.0))
        high = float(rng.uniform(3200.0, 7000.0))
        sos = butter(2, [low, high], btype="bandpass", fs=SAMPLE_RATE, output="sos")
        x = sosfilt(sos, x).astype(np.float32)
    return np.clip(x, -1.0, 1.0).astype(np.float32)


def featurize(rows, processor, augment=False):
    prepared = []
    rng = np.random.default_rng(SEED)
    for i, row in enumerate(rows):
        waveform = augment_training_audio(row["audio"], rng) if augment else row["audio"]
        features = processor.feature_extractor(
            waveform, sampling_rate=row["sampling_rate"]
        ).input_features[0]
        labels = processor.tokenizer(row["text"]).input_ids
        prepared.append({
            "input_features": np.asarray(features, dtype=np.float32),
            "labels": labels,
            "reference_text": row["text"],
        })
        if (i + 1) % 16 == 0:
            print(f"Prepared {i + 1}/{len(rows)} clips", flush=True)
    return Dataset.from_list(prepared)


class SpeechCollator:
    def __init__(self, processor):
        self.processor = processor

    def __call__(self, features):
        x = self.processor.feature_extractor.pad(
            [{"input_features": f["input_features"]} for f in features],
            return_tensors="pt",
        )
        y = self.processor.tokenizer.pad(
            [{"input_ids": f["labels"]} for f in features],
            return_tensors="pt",
        )
        labels = y["input_ids"].masked_fill(y["attention_mask"].ne(1), -100)
        if (labels[:, 0] == self.processor.tokenizer.bos_token_id).all():
            labels = labels[:, 1:]
        x["labels"] = labels
        return x


MAX_NEW_TOKENS = 128
NO_REPEAT_NGRAM_SIZE = 3
REPETITION_PENALTY = 1.08


def normalize_for_scoring(text: str) -> str:
    """Normalize punctuation/spacing while preserving Indic combining marks."""
    text = unicodedata.normalize("NFKC", text).lower()
    kept = []
    for ch in text:
        category = unicodedata.category(ch)
        if ch.isspace() or category[0] in {"L", "M", "N"}:
            kept.append(ch)
        else:
            kept.append(" ")
    return " ".join("".join(kept).split())


def repeated_ngram_fraction(text: str, n: int = 3) -> float:
    tokens = normalize_for_scoring(text).split()
    grams = [tuple(tokens[i:i + n]) for i in range(max(0, len(tokens) - n + 1))]
    if not grams:
        return 0.0
    return (len(grams) - len(set(grams))) / len(grams)


def devanagari_ratio(text: str) -> float:
    """Share of alphabetic output characters written in Devanagari."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return 0.0
    devanagari = [ch for ch in letters if "\u0900" <= ch <= "\u097F"]
    return len(devanagari) / len(letters)


def score_model(model, dataset, processor, split_name, output_dir):
    model.eval()
    refs, hyps, script_ratios, repetition_rates, length_ratios = [], [], [], [], []
    for i, sample in enumerate(dataset):
        input_features = torch.tensor(
            sample["input_features"], dtype=torch.float32
        ).unsqueeze(0)
        with torch.inference_mode():
            pred_ids = model.generate(
                input_features,
                max_new_tokens=MAX_NEW_TOKENS,
                num_beams=1,
                language=LANGUAGE,
                task="transcribe",
                no_repeat_ngram_size=NO_REPEAT_NGRAM_SIZE,
                repetition_penalty=REPETITION_PENALTY,
            )
        hyp = processor.tokenizer.batch_decode(pred_ids, skip_special_tokens=True)[0]
        refs.append(sample["reference_text"])
        hyps.append(hyp)
        script_ratios.append(devanagari_ratio(hyp))
        repetition_rates.append(repeated_ngram_fraction(hyp, n=3))
        ref_words = normalize_for_scoring(sample["reference_text"]).split()
        hyp_words = normalize_for_scoring(hyp).split()
        length_ratios.append(len(hyp_words) / max(1, len(ref_words)))
        print(f"{split_name}: decoded {i + 1}/{len(dataset)}", flush=True)

    norm_refs = [normalize_for_scoring(x) for x in refs]
    norm_hyps = [normalize_for_scoring(x) for x in hyps]
    metrics = {
        "split": split_name,
        "n": len(refs),
        "raw_wer": float(wer(refs, hyps)),
        "raw_cer": float(cer(refs, hyps)),
        "normalized_wer": float(wer(norm_refs, norm_hyps)),
        "normalized_cer": float(cer(norm_refs, norm_hyps)),
        "devanagari_character_ratio": float(np.mean(script_ratios)),
        "mean_repeated_trigram_fraction": float(np.mean(repetition_rates)),
        "mean_output_reference_word_ratio": float(np.mean(length_ratios)),
        "repetition_suppression": {
            "no_repeat_ngram_size": NO_REPEAT_NGRAM_SIZE,
            "repetition_penalty": REPETITION_PENALTY,
        },
    }
    out = Path(output_dir)
    (out / f"{split_name}_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (out / f"{split_name}_predictions.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["reference", "prediction", "normalized_reference", "normalized_prediction", "devanagari_character_ratio", "repeated_trigram_fraction"])
        writer.writeheader()
        writer.writerows(
            {"reference": r, "prediction": h,
             "normalized_reference": nr, "normalized_prediction": nh,
             "devanagari_character_ratio": ratio, "repeated_trigram_fraction": rep}
            for r, h, nr, nh, ratio, rep in zip(refs, hyps, norm_refs, norm_hyps, script_ratios, repetition_rates)
        )
    print("METRICS", json.dumps(metrics, ensure_ascii=False), flush=True)
    return metrics


def main():
    args = parse_args()
    global MAX_NEW_TOKENS, NO_REPEAT_NGRAM_SIZE, REPETITION_PENALTY
    if args.max_steps < 1 or min(args.train_limit, args.validation_limit, args.test_limit, args.coshe_limit, args.max_new_tokens) < 1:
        raise SystemExit("All sample limits, max-steps and max-new-tokens must be positive.")
    if args.no_repeat_ngram_size < 0 or args.repetition_penalty < 1.0 or args.learning_rate <= 0:
        raise SystemExit("Invalid decoding or learning-rate setting.")
    MAX_NEW_TOKENS = args.max_new_tokens
    NO_REPEAT_NGRAM_SIZE = args.no_repeat_ngram_size
    REPETITION_PENALTY = args.repetition_penalty
    random.seed(SEED)
    np.random.seed(SEED)
    torch.manual_seed(SEED)
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    device = torch.device("cpu")
    print(
        "ENVIRONMENT",
        json.dumps({
            "python": platform.python_version(),
            "torch": torch.__version__,
            "cpu_count": os.cpu_count(),
            "device": str(device),
            "cuda_available": torch.cuda.is_available(),
        }),
        flush=True,
    )

    t0 = time.time()
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    print("LOADING_FLEURS", flush=True)
    train_rows = load_examples("train", args.train_limit)
    valid_rows = load_examples("validation", args.validation_limit)
    test_rows = load_examples("test", args.test_limit)

    print("LOADING_PROCESSOR_AND_MODEL", args.model, flush=True)
    # The Hindi checkpoint provides model weights but omits processor files.
    # Its base architecture is Whisper-small; load the matching upstream processor.
    processor = WhisperProcessor.from_pretrained(
        "openai/whisper-small", language=LANGUAGE, task="transcribe"
    )
    model = WhisperForConditionalGeneration.from_pretrained(args.model)
    model.generation_config.language = LANGUAGE
    model.generation_config.task = "transcribe"
    # Current Transformers Whisper generation uses language/task directly;
    # forced_decoder_ids is the deprecated legacy mechanism.
    model.generation_config.forced_decoder_ids = None
    model.config.use_cache = True

    print("FEATURE_EXTRACTION", flush=True)
    train_ds = featurize(train_rows, processor, augment=True)
    valid_ds = featurize(valid_rows, processor)
    test_ds = featurize(test_rows, processor)
    coshe_rows = load_coshe_examples(args.coshe_limit)
    coshe_clean_ds = featurize(coshe_rows, processor, augment=False)
    coshe_noisy_ds = featurize(coshe_rows, processor, augment=True)

    # Baselines are collected before any gradient updates.
    baseline_valid = score_model(model, valid_ds, processor, "baseline_validation", out)
    baseline_test = score_model(model, test_ds, processor, "baseline_test", out)
    baseline_coshe_clean = score_model(model, coshe_clean_ds, processor, "baseline_coshe_clean", out)
    baseline_coshe_noisy = score_model(model, coshe_noisy_ds, processor, "baseline_coshe_noisy", out)

    model.config.use_cache = False
    lora = LoraConfig(
        r=8,
        lora_alpha=16,
        lora_dropout=0.05,
        target_modules=["q_proj", "v_proj"],
        bias="none",
    )
    model = get_peft_model(model, lora)
    model.print_trainable_parameters()

    training_args = Seq2SeqTrainingArguments(
        output_dir=str(out / "trainer"),
        per_device_train_batch_size=1,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=2,
        learning_rate=args.learning_rate,
        warmup_steps=max(5, min(20, args.max_steps // 10)),
        max_steps=args.max_steps,
        logging_steps=1,
        save_strategy="no",
        eval_strategy="no",
        fp16=False,
        bf16=False,
        gradient_checkpointing=False,
        report_to="none",
        remove_unused_columns=False,
        dataloader_num_workers=0,
        optim="adamw_torch",
        seed=SEED,
        data_seed=SEED,
    )
    trainer = Seq2SeqTrainer(
        model=model,
        args=training_args,
        train_dataset=train_ds,
        data_collator=SpeechCollator(processor),
    )
    print("TRAIN_START", json.dumps({"max_steps": args.max_steps}), flush=True)
    train_result = trainer.train()
    train_seconds = time.time() - t0
    print("TRAIN_DONE", json.dumps(train_result.metrics), flush=True)

    trainer.model.config.use_cache = True
    trainer.save_model(str(out / "adapter"))
    processor.save_pretrained(str(out / "processor"))
    (out / "training_log_history.json").write_text(
        json.dumps(trainer.state.log_history, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    adapted_valid = score_model(
        trainer.model, valid_ds, processor, "adapted_validation", out
    )
    adapted_test = score_model(
        trainer.model, test_ds, processor, "adapted_test", out
    )
    adapted_coshe_clean = score_model(trainer.model, coshe_clean_ds, processor, "adapted_coshe_clean", out)
    adapted_coshe_noisy = score_model(trainer.model, coshe_noisy_ds, processor, "adapted_coshe_noisy", out)

    summary = {
        "experiment": "whisper-small-hindi-lora-recheck-fleurs-cpu",
        "base_model": args.model,
        "dataset": f"{DATASET_ID}:{DATASET_CONFIG}",
        "train_examples": len(train_ds),
        "validation_examples": len(valid_ds),
        "test_examples": len(test_ds),
        "coshe_evaluation_examples": len(coshe_clean_ds),
        "coshe_dataset": "Trelis/CoSHE-500 (CC-BY-NC-4.0; evaluation-only; non-commercial benchmark)",
        "training_steps": int(trainer.state.global_step),
        "training_seconds": round(train_seconds, 2),
        "compute": "GitHub-hosted CPU runner; no GPU",
        "decoding": {"max_new_tokens": MAX_NEW_TOKENS, "no_repeat_ngram_size": NO_REPEAT_NGRAM_SIZE, "repetition_penalty": REPETITION_PENALTY},
        "learning_rate": args.learning_rate,
        "training_augmentation": {"gain_probability": 0.75, "noise_probability": 0.80, "noise_snr_db": [14.0, 32.0], "bandpass_probability": 0.25},
        "baseline_validation": baseline_valid,
        "adapted_validation": adapted_valid,
        "baseline_test": baseline_test,
        "adapted_test": adapted_test,
        "baseline_coshe_clean": baseline_coshe_clean,
        "adapted_coshe_clean": adapted_coshe_clean,
        "baseline_coshe_noisy": baseline_coshe_noisy,
        "adapted_coshe_noisy": adapted_coshe_noisy,
        "test_devanagari_ratio_delta_adapted_minus_baseline": round(
            adapted_test["devanagari_character_ratio"] - baseline_test["devanagari_character_ratio"], 6
        ),
        "test_normalized_wer_delta_adapted_minus_baseline": round(
            adapted_test["normalized_wer"] - baseline_test["normalized_wer"], 6
        ),
        "test_normalized_cer_delta_adapted_minus_baseline": round(
            adapted_test["normalized_cer"] - baseline_test["normalized_cer"], 6
        ),
        "test_repeated_trigram_delta_adapted_minus_baseline": round(
            adapted_test["mean_repeated_trigram_fraction"] - baseline_test["mean_repeated_trigram_fraction"], 6
        ),
        "limitations": [
            "FLEURS Hindi read-speech is not a commerce-domain benchmark.",
            "CPU-only experiment; no GPU was used.",
            "No real-world Hinglish, product-entity or noisy-field performance is claimed.",
            "A positive error delta means fine-tuning worsened the metric.",
            "The benchmark contains read Hindi speech only; code-switching and commerce terminology are not measured.",
            "Normalized WER/CER remove punctuation and normalize whitespace/case while retaining Indic combining marks.",
            "CoSHE-500 is CC-BY-NC-4.0 and is used only for non-commercial evaluation, never training or commercial distribution.",
            "Only a shuffled subset of CoSHE-500 eval is scored in this CPU smoke test.",
        ],
        "seed": SEED,
        "python": platform.python_version(),
        "torch": torch.__version__,
        "transformers": __import__("transformers").__version__,
        "datasets": __import__("datasets").__version__,
        "peft": __import__("peft").__version__,
    }
    (out / "comparison_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("FINAL_SUMMARY", json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
