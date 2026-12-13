#!/usr/bin/env python3
"""Fast, held-out Hindi/Hinglish ASR model comparison on CoSHE-500.

This is evaluation-only. CoSHE-500 is CC-BY-NC-4.0 and must never be used
for model training or commercial distribution. Scores are a small smoke-test
sample and use ITRANS transliteration, not the model publisher's LIPI recipe.
"""
from __future__ import annotations

import argparse
import csv
import gc
import io
import json
import math
import random
import re
import unicodedata
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from datasets import Audio, load_dataset
from indic_transliteration import sanscript
from indic_transliteration.sanscript import transliterate
from jiwer import cer, wer
from scipy.signal import butter, sosfilt
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor, WhisperProcessor

SAMPLE_RATE = 16_000
SEED = 42

MODELS = [
    {
        "name": "whisper-base-hinglish",
        "model_id": "abhishekgautamm/whisper-base-hinglish",
        "processor_id": "abhishekgautamm/whisper-base-hinglish",
        "language": "en",
        "license": "MIT (model card; training data terms remain separately applicable)",
    },
    {
        "name": "whisper-small-hindi",
        "model_id": "zindagi-technologies/whisper-small-hindi",
        "processor_id": "openai/whisper-small",
        "language": "hindi",
        "license": "Apache-2.0 weights; base Whisper-small",
    },
    {
        "name": "whisper-base-general",
        "model_id": "openai/whisper-base",
        "processor_id": "openai/whisper-base",
        "language": "en",
        "license": "Apache-2.0",
    },
]


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=24)
    p.add_argument("--max-new-tokens", type=int, default=256)
    p.add_argument("--output-dir", default="outputs/shopvoice-hinglish-model-compare")
    p.add_argument("--snr-db", type=float, default=20.0)
    return p.parse_args()


def load_coshe(limit: int):
    ds = load_dataset("Trelis/CoSHE-500", split="eval", streaming=True)
    ds = ds.shuffle(seed=SEED, buffer_size=500)
    ds = ds.cast_column("audio", Audio(decode=False))
    rows = []
    for row in ds:
        audio = row.get("audio")
        text = (row.get("transcription") or "").strip()
        if not audio or not text:
            continue
        payload = audio.get("bytes")
        path = audio.get("path")
        if payload is not None:
            x, rate = sf.read(io.BytesIO(payload), dtype="float32")
        elif path:
            x, rate = sf.read(path, dtype="float32")
        else:
            continue
        if x.ndim == 2:
            x = x.mean(axis=1)
        if rate != SAMPLE_RATE:
            raise ValueError(f"Unexpected CoSHE sample rate {rate}; expected 16 kHz")
        if len(x) < SAMPLE_RATE // 2:
            continue
        rows.append({"audio": np.asarray(x, dtype=np.float32), "text": text})
        if len(rows) >= limit:
            break
    if len(rows) < limit:
        raise RuntimeError(f"Only loaded {len(rows)} of {limit} requested CoSHE clips")
    return rows


def noisy_copy(audio: np.ndarray, snr_db: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    x = np.asarray(audio, dtype=np.float32).copy()
    rms = float(np.sqrt(np.mean(x * x) + 1e-9))
    noise_rms = rms / (10.0 ** (snr_db / 20.0))
    x += rng.normal(0.0, noise_rms, size=x.shape).astype(np.float32)
    # A mild telephone-band channel simulation, applied equally to all models.
    sos = butter(2, [120.0, 6500.0], btype="bandpass", fs=SAMPLE_RATE, output="sos")
    x = sosfilt(sos, x).astype(np.float32)
    return np.clip(x, -1.0, 1.0)


def romanize_devanagari(text: str) -> str:
    """Transliterate Devanagari while preserving any Latin-script English."""
    return transliterate(text, sanscript.DEVANAGARI, sanscript.ITRANS)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", romanize_devanagari(text)).lower()
    # Keep letters, marks, and digits; remove punctuation but preserve spaces.
    kept = []
    for ch in text:
        category = unicodedata.category(ch)
        if ch.isspace() or category[0] in {"L", "M", "N"}:
            kept.append(ch)
        else:
            kept.append(" ")
    return " ".join("".join(kept).split())


def repeated_trigram_fraction(text: str) -> float:
    tokens = normalize(text).split()
    ngrams = [tuple(tokens[i:i + 3]) for i in range(max(0, len(tokens) - 2))]
    if not ngrams:
        return 0.0
    return (len(ngrams) - len(set(ngrams))) / len(ngrams)


def evaluate_model(config, rows, args, out):
    model_id = config["model_id"]
    print(f"LOADING_MODEL {config['name']} ({model_id})", flush=True)
    if config["processor_id"] == model_id and config["name"] != "whisper-small-hindi":
        processor = AutoProcessor.from_pretrained(config["processor_id"])
    else:
        processor = WhisperProcessor.from_pretrained(
            config["processor_id"],
            language=config["language"],
            task="transcribe",
        )
    model = AutoModelForSpeechSeq2Seq.from_pretrained(model_id).eval()
    model.to("cpu")
    model.generation_config.language = config["language"]
    model.generation_config.task = "transcribe"
    model.generation_config.forced_decoder_ids = None

    all_rows = []
    for condition in ("clean", "noisy"):
        refs, hyps, repetitions = [], [], []
        for index, row in enumerate(rows):
            audio = row["audio"] if condition == "clean" else noisy_copy(
                row["audio"], args.snr_db, SEED + index
            )
            inputs = processor.feature_extractor(
                audio, sampling_rate=SAMPLE_RATE, return_tensors="pt"
            )
            with torch.inference_mode():
                ids = model.generate(
                    input_features=inputs.input_features,
                    max_new_tokens=args.max_new_tokens,
                    num_beams=1,
                    language=config["language"],
                    task="transcribe",
                    no_repeat_ngram_size=3,
                    repetition_penalty=1.1,
                )
            pred = processor.tokenizer.batch_decode(ids, skip_special_tokens=True)[0].strip()
            ref_norm = normalize(row["text"])
            pred_norm = normalize(pred)
            refs.append(ref_norm)
            hyps.append(pred_norm)
            repetitions.append(repeated_trigram_fraction(pred))
            all_rows.append({
                "model": config["name"],
                "condition": condition,
                "reference": row["text"],
                "prediction": pred,
                "reference_romanized_itrans": ref_norm,
                "prediction_romanized_itrans": pred_norm,
                "repeated_trigram_fraction": repetitions[-1],
            })
            print(
                f"{config['name']} {condition}: {index + 1}/{len(rows)}",
                flush=True,
            )

        metrics = {
            "model": config["name"],
            "model_id": model_id,
            "model_license_note": config["license"],
            "condition": condition,
            "n": len(refs),
            "wer_romanized_itrans": float(wer(refs, hyps)),
            "cer_romanized_itrans": float(cer(refs, hyps)),
            "mean_repeated_trigram_fraction": float(np.mean(repetitions)),
            "normalizer": "NFC + Devanagari-to-ITRANS; lower-case; strip punctuation; preserve letters/marks/digits",
            "note": "Small shuffled CoSHE-500 eval subset; not comparable to full-set LIPI-normalized publisher scores.",
        }
        target = out / f"{config['name']}_{condition}_metrics.json"
        target.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
        print("METRICS " + json.dumps(metrics, ensure_ascii=False), flush=True)

    del model, processor
    gc.collect()
    return all_rows


def main():
    args = parse_args()
    if args.limit < 1 or args.max_new_tokens < 1 or args.snr_db <= 0:
        raise SystemExit("limit/max-new-tokens/SNR must be positive")
    random.seed(SEED)
    np.random.seed(SEED)
    torch.manual_seed(SEED)
    torch.set_num_threads(min(4, __import__("os").cpu_count() or 1))
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    print("LOADING_COSHE_500_EVAL_ONLY", flush=True)
    rows = load_coshe(args.limit)
    print(f"DATA_READY n={len(rows)} rate={SAMPLE_RATE}", flush=True)

    combined = []
    for config in MODELS:
        combined.extend(evaluate_model(config, rows, args, out))

    with (out / "all_predictions.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(combined[0].keys()))
        writer.writeheader()
        writer.writerows(combined)

    summary = {
        "experiment": "shopvoice-hinglish-model-comparison",
        "dataset": "Trelis/CoSHE-500 eval",
        "license": "CC-BY-NC-4.0; evaluation-only; non-commercial",
        "clips": len(rows),
        "models": [m["name"] for m in MODELS],
        "conditions": ["clean", "noisy"],
        "noise_snr_db": args.snr_db,
        "training": "none; no CoSHE audio used for training",
        "normalizer": "ITRANS transliteration, not LIPI; do not compare directly with publisher headline WER",
    }
    (out / "comparison_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("FINAL_SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
