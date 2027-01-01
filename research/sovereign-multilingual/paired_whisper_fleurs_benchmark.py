#!/usr/bin/env python3
"""Paired Whisper Small/Base evaluation on the exact IndicConformer FLEURS clips."""
from __future__ import annotations

import csv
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

from core import LANGUAGE_NAMES, calculate_metrics

SAMPLE_RATE = 16_000
MAX_NEW_TOKENS = 384
LANGUAGES = [
    ("as_in", "as", "BENGALI", ["1599", "1551", "1617"]),
    ("bn_in", "bn", "BENGALI", ["1597", "1592", "1534"]),
    ("gu_in", "gu", "GUJARATI", ["1562", "1559", "1516"]),
    ("hi_in", "hi", "DEVANAGARI", ["1607", "1593", "1524"]),
]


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
    rows: list[dict] = []
    for config, lang_code, expected_script in LANGUAGES:
        ids = [str(value) for value in manifest["sample_ids"].get(config, [])]
        if len(ids) != 50 or len(set(ids)) != 50:
            raise ValueError(f"{config}: expected exactly 50 unique IDs in the frozen manifest")
        wanted = set(ids)
        found: dict[str, dict] = {}
        stream = load_dataset("google/fleurs", config, split="validation", streaming=True)
        stream = stream.cast_column("audio", Audio(decode=False))
        for item in stream:
            sample_id = str(item.get("id", ""))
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

    per_language = {}
    for _, lang_code, _, _ in LANGUAGES:
        subset = [row for row in predictions if row["language"] == lang_code]
        metrics = calculate_metrics(
            [row["reference"] for row in subset],
            [row["hypothesis"] for row in subset],
        )
        per_language[lang_code] = {
            **metrics,
            "expected_script_fraction": float(np.mean(
                [row["expected_script_fraction"] for row in subset]
            )),
            "dominant_scripts": [row["dominant_script"] for row in subset],
            "near_token_cap_fraction": float(np.mean(
                [row["near_token_cap"] for row in subset]
            )),
        }

    summary = {
        "model": model_name,
        "dataset": "google/fleurs",
        "split": "validation",
        "total_clips": len(predictions),
        "clips_per_language": 3,
        "max_new_tokens": MAX_NEW_TOKENS,
        "model_load_seconds": round(load_seconds, 2),
        "decode_seconds": round(decode_seconds, 2),
        "macro_wer": float(np.mean([x["wer"] for x in per_language.values()])),
        "macro_cer": float(np.mean([x["cer"] for x in per_language.values()])),
        "macro_expected_script_fraction": float(np.mean([
            x["expected_script_fraction"] for x in per_language.values()
        ])),
        "macro_near_token_cap_fraction": float(np.mean([
            x["near_token_cap_fraction"] for x in per_language.values()
        ])),
        "per_language": per_language,
        "sample_ids": {
            config: ids for config, _, _, ids in LANGUAGES
        },
        "note": (
            "Paired comparison: these exact sample IDs were transcribed by the "
            "IndicConformer run. FLEURS validation only; not a final benchmark."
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
                "decoder_sequence_tokens", "near_token_cap",
            ],
        )
        writer.writeheader()
        writer.writerows(predictions)
    print("PAIRED_WHISPER_METRICS " + json.dumps(summary, ensure_ascii=False), flush=True)
    return summary


def main():
    torch.set_num_threads(min(2, os.cpu_count() or 2))
    out_dir = Path("outputs/sovereign-paired-whisper")
    out_dir.mkdir(parents=True, exist_ok=True)
    processor = WhisperProcessor.from_pretrained("openai/whisper-base")
    rows = load_exact_validation_samples(processor)
    summaries = []
    for model_name in ["openai/whisper-small", "openai/whisper-base"]:
        summaries.append(evaluate_model(model_name, processor, rows, out_dir))
    combined = {
        "status": "completed",
        "dataset": "google/fleurs",
        "split": "validation",
        "total_clips": len(rows),
        "sample_ids": {config: ids for config, _, _, ids in LANGUAGES},
        "results": summaries,
        "note": "Exact same 12 clips as IndicConformer run #53161431148.",
    }
    (out_dir / "paired_summary.json").write_text(
        json.dumps(combined, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("FINAL_PAIRED_WHISPER " + json.dumps(combined, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
