#!/usr/bin/env python3
"""Paired Whisper Small/Base evaluation on the exact IndicConformer FLEURS clips."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import sys
import time
import unicodedata
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from datasets import Audio, load_dataset
from scipy.signal import resample_poly
from transformers import WhisperForConditionalGeneration, WhisperProcessor

from core import LANGUAGE_NAMES
from evaluation_metrics import score_predictions, paired_bootstrap_delta

SAMPLE_RATE = 16_000
MAX_NEW_TOKENS = 384
FLEURS_REVISION = "70bb2e84b976b7e960aa89f1c648e09c59f894dd"
LANGUAGES = [
    ("as_in", "as", "BENGALI"),
    ("bn_in", "bn", "BENGALI"),
    ("gu_in", "gu", "GUJARATI"),
    ("hi_in", "hi", "DEVANAGARI"),
]
MANIFEST_PATH = Path("research/sovereign-multilingual/fleurs_benchmark_manifest_50.json")


def stable_sample_id(row: dict) -> str:
    audio = row.get("audio") or {}
    payload = audio.get("bytes")
    if payload is not None:
        digest = hashlib.sha256(payload).hexdigest()[:20]
    else:
        source_path = audio.get("path")
        if not source_path:
            raise RuntimeError("FLEURS row has neither audio bytes nor a source path")
        path = Path(str(source_path))
        if path.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()[:20]
        else:
            digest = hashlib.sha256(path.name.encode("utf-8")).hexdigest()[:20]
    return f"{row.get('id', '')}:{digest}"


def decode_audio(row: dict) -> np.ndarray:
    audio = row.get("audio") or {}
    payload, source_path = audio.get("bytes"), audio.get("path")
    if payload is not None:
        waveform, sample_rate = sf.read(io.BytesIO(payload), dtype="float32")
    elif source_path:
        waveform, sample_rate = sf.read(source_path, dtype="float32")
    else:
        raise RuntimeError(f"FLEURS sample {row.get('id')} has no audio payload/path")

    if waveform.ndim == 2:
        waveform = waveform.mean(axis=1)
    if int(sample_rate) != SAMPLE_RATE:
        divisor = int(np.gcd(int(sample_rate), SAMPLE_RATE))
        waveform = resample_poly(
            waveform,
            SAMPLE_RATE // divisor,
            int(sample_rate) // divisor,
        ).astype(np.float32)
    if waveform.ndim != 1 or waveform.size < SAMPLE_RATE // 2:
        raise RuntimeError(f"FLEURS sample {row.get('id')} has invalid audio")
    return np.clip(waveform, -1.0, 1.0).astype(np.float32)


def load_exact_validation_samples(processor: WhisperProcessor) -> tuple[list[dict], dict]:
    if not MANIFEST_PATH.is_file():
        raise FileNotFoundError(f"Expected fixed benchmark manifest at {MANIFEST_PATH}")
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if manifest.get("dataset_revision") != FLEURS_REVISION:
        raise ValueError(
            "Frozen manifest must pin google/fleurs revision "
            f"{FLEURS_REVISION}; found {manifest.get('dataset_revision')!r}"
        )
    rows: list[dict] = []
    for config, lang_code, expected_script in LANGUAGES:
        ids = [str(value) for value in manifest["sample_ids"].get(config, [])]
        if len(ids) != 50 or len(set(ids)) != 50:
            raise ValueError(f"{config}: expected exactly 50 unique IDs in the frozen manifest")
        wanted = set(ids)
        wanted_raw_ids = {sample_id.split(":", 1)[0] for sample_id in wanted}
        found: dict[str, dict] = {}
        stream = load_dataset(
            "google/fleurs",
            config,
            split="validation",
            streaming=True,
            revision=FLEURS_REVISION,
        )
        stream = stream.cast_column("audio", Audio(decode=False))
        for item in stream:
            if str(item.get("id", "")) not in wanted_raw_ids:
                continue
            sample_id = stable_sample_id(item)
            if sample_id not in wanted:
                continue
            reference = (item.get("transcription") or "").strip()
            waveform = decode_audio(item)
            if not reference:
                raise RuntimeError(f"FLEURS sample {config}/{sample_id} has an empty transcript")
            features = processor.feature_extractor(
                waveform,
                sampling_rate=SAMPLE_RATE,
                padding="max_length",
                truncation=True,
                max_length=SAMPLE_RATE * 30,
                return_tensors="np",
            ).input_features[0]
            found[sample_id] = {
                "config": config,
                "language": lang_code,
                "sample_id": sample_id,
                "reference": reference,
                "features": np.asarray(features, dtype=np.float16),
                "expected_script": expected_script,
            }
            if len(found) == len(wanted):
                break
        missing = sorted(wanted - set(found))
        if missing:
            raise RuntimeError(f"FLEURS validation samples missing for {config}: {missing[:10]}")
        rows.extend(found[sample_id] for sample_id in ids)
        print("PAIRED_SAMPLES " + json.dumps({"config": config, "count": len(ids)}), flush=True)
    return rows, manifest

def expected_script_fraction(text: str, expected_script: str) -> tuple[str, float]:
    letters = [
        char for char in text
        if unicodedata.category(char).startswith("L")
    ]
    if not letters:
        return "NONE", 0.0
    counts: dict[str, int] = {}
    for char in letters:
        script = unicodedata.name(char, "UNKNOWN").split(" ", 1)[0]
        counts[script] = counts.get(script, 0) + 1
    dominant = max(counts, key=counts.get)
    expected = sum(
        unicodedata.name(char, "UNKNOWN").startswith(expected_script)
        for char in letters
    ) / len(letters)
    return dominant, float(expected)


def evaluate_model(model_name: str, processor: WhisperProcessor, rows: list[dict], out_dir: Path):
    started = time.monotonic()
    model = WhisperForConditionalGeneration.from_pretrained(
        model_name,
        torch_dtype=torch.float32,
        low_cpu_mem_usage=True,
    ).to("cpu").eval()
    load_seconds = time.monotonic() - started
    if getattr(model, "generation_config", None) is not None:
        model.generation_config.forced_decoder_ids = None

    predictions: list[dict] = []
    decode_started = time.monotonic()
    for row in rows:
        language_name = LANGUAGE_NAMES[row["config"]]
        processor.tokenizer.set_prefix_tokens(
            language=language_name, task="transcribe"
        )
        features = torch.tensor(
            row["features"], dtype=torch.float32
        ).unsqueeze(0)
        with torch.inference_mode():
            generated = model.generate(
                input_features=features,
                language=language_name,
                task="transcribe",
                num_beams=1,
                max_new_tokens=MAX_NEW_TOKENS,
                no_repeat_ngram_size=3,
            )
        hypothesis = processor.tokenizer.batch_decode(
            generated, skip_special_tokens=True
        )[0].strip()
        dominant, fraction = expected_script_fraction(
            hypothesis, row["expected_script"]
        )
        predictions.append({
            "model": model_name,
            "language": row["language"],
            "config": row["config"],
            "sample_id": row["sample_id"],
            "reference": row["reference"],
            "hypothesis": hypothesis,
            "dominant_script": dominant,
            "expected_script_fraction": fraction,
            "decoder_sequence_tokens": int(generated.shape[-1]),
            "near_token_cap": bool(generated.shape[-1] >= MAX_NEW_TOKENS + 1),
        })
    decode_seconds = time.monotonic() - decode_started
    del model
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    summary_scores = score_predictions(
        predictions,
        ["as", "bn", "gu", "hi"],
        bootstrap_replicates=2000,
        bootstrap_seed=20270101,
    )
    summary = {
        "model": model_name,
        "dataset": "google/fleurs",
        "split": "validation",
        "clips_per_language": 50,
        "max_new_tokens": MAX_NEW_TOKENS,
        "model_load_seconds": round(load_seconds, 2),
        "decode_seconds": round(decode_seconds, 2),
        **summary_scores,
        "sample_manifest": MANIFEST_PATH.as_posix(),
        "note": (
            "Paired comparison uses the frozen 200-utterance FLEURS validation manifest "
            "used by IndicConformer. Bootstrap intervals resample utterances within "
            "language; this is not a held-out test benchmark."
        ),
    }
    (out_dir / f"{model_name.rsplit('/', 1)[-1]}_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (out_dir / f"{model_name.rsplit('/', 1)[-1]}_predictions.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "model", "language", "config", "sample_id", "reference",
                "hypothesis", "dominant_script", "expected_script_fraction",
                "letter_count", "script_pass", "empty_prediction", "word_edits",
                "reference_words", "char_edits", "reference_chars",
                "utterance_wer", "utterance_cer", "decoder_sequence_tokens",
                "near_token_cap",
            ],
        )
        writer.writeheader()
        writer.writerows(predictions)
    print("PAIRED_WHISPER_METRICS " + json.dumps(summary, ensure_ascii=False), flush=True)
    return summary


def main():
    torch.set_num_threads(min(2, os.cpu_count() or 2))
    out_dir = Path("outputs/sovereign-paired-whisper-50")
    out_dir.mkdir(parents=True, exist_ok=True)
    processor = WhisperProcessor.from_pretrained("openai/whisper-base")
    rows, manifest = load_exact_validation_samples(processor)
    summaries = []
    for model_name in ["openai/whisper-small", "openai/whisper-base"]:
        summaries.append(evaluate_model(model_name, processor, rows, out_dir))
    small_rows = list(csv.DictReader((out_dir / "whisper-small_predictions.csv").open(encoding="utf-8")))
    base_rows = list(csv.DictReader((out_dir / "whisper-base_predictions.csv").open(encoding="utf-8")))
    whisper_pair_delta = paired_bootstrap_delta(small_rows, base_rows, ["as", "bn", "gu", "hi"], bootstrap_replicates=2000)
    combined = {
        "status": "completed",
        "dataset": "google/fleurs",
        "split": "validation",
        "total_clips": len(rows),
        "clips_per_language": 50,
        "sample_manifest": manifest,
        "results": summaries,
        "paired_whisper_small_minus_base_macro_wer": whisper_pair_delta,
        "note": "Exact same frozen 200-clip manifest as the IndicConformer 50-per-language run.",
    }
    (out_dir / "paired_summary.json").write_text(
        json.dumps(combined, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("FINAL_PAIRED_WHISPER " + json.dumps(combined, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
