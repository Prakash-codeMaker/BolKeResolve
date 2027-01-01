#!/usr/bin/env python3
"""Run a small, validation-only IndicConformer CTC baseline.

Downloads the public AI4Bharat 600M .nemo checkpoint, loads it through NVIDIA
NeMo Curator's compatibility adapter, and evaluates 3 FLEURS validation clips
per target language. No training, raw-audio artifact upload, or test split use.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import sys
import time
import unicodedata
import urllib.request
from pathlib import Path

curator_source = os.environ.get("CURATOR_SOURCE")
if not curator_source:
    raise RuntimeError("CURATOR_SOURCE must point to the pinned NeMo Curator checkout")
sys.path.insert(0, curator_source)

import numpy as np
import soundfile as sf
from datasets import Audio, load_dataset
from scipy.signal import resample_poly

from core import calculate_metrics
from nemo_curator.models.audio.indic_conformer_hybrid import IndicConformerHybridASR

DATASET = "google/fleurs"
MODEL_URL = (
    "https://objectstore.e2enetworks.net/indicconformer/models/"
    "indicconformer_stt_multi_hybrid_rnnt_600m.nemo"
)
MODEL_BYTES_EXPECTED = 2_519_951_360
SAMPLE_RATE = 16_000
SEED = 20_270_101
SAMPLES_PER_LANGUAGE = 3
LANGUAGES = [
    ("assamese", "as", "BENGALI"),
    ("bengali", "bn", "BENGALI"),
    ("gujarati", "gu", "GUJARATI"),
    ("hindi", "hi", "DEVANAGARI"),
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_checkpoint(path: Path) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.stat().st_size == MODEL_BYTES_EXPECTED:
        return {
            "downloaded": False,
            "reused_existing": True,
            "size_bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        }
    if path.exists():
        path.unlink()

    request = urllib.request.Request(
        MODEL_URL,
        headers={"User-Agent": "SOVEREIGN-research-baseline/1.0"},
    )
    tmp_path = path.with_suffix(path.suffix + ".part")
    downloaded = 0
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=90) as response, tmp_path.open("wb") as out:
        if response.status != 200:
            raise RuntimeError(f"Checkpoint download returned HTTP {response.status}")
        content_length = response.headers.get("Content-Length")
        if content_length and int(content_length) != MODEL_BYTES_EXPECTED:
            raise RuntimeError(
                f"Checkpoint size changed: HTTP Content-Length={content_length}, "
                f"expected={MODEL_BYTES_EXPECTED}"
            )
        while True:
            block = response.read(8 * 1024 * 1024)
            if not block:
                break
            out.write(block)
            downloaded += len(block)
            if downloaded % (256 * 1024 * 1024) < len(block):
                print(
                    "CHECKPOINT_DOWNLOAD "
                    + json.dumps(
                        {
                            "downloaded_mb": round(downloaded / 1024 / 1024, 1),
                            "expected_mb": round(MODEL_BYTES_EXPECTED / 1024 / 1024, 1),
                        }
                    ),
                    flush=True,
                )
    actual = tmp_path.stat().st_size
    if actual != MODEL_BYTES_EXPECTED:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"Checkpoint download was incomplete: {actual} bytes, "
            f"expected {MODEL_BYTES_EXPECTED}"
        )
    tmp_path.replace(path)
    return {
        "downloaded": True,
        "reused_existing": False,
        "size_bytes": actual,
        "download_seconds": round(time.monotonic() - started, 2),
        "sha256": sha256_file(path),
    }


def decode_audio(row: dict) -> np.ndarray | None:
    audio = row.get("audio") or {}
    payload = audio.get("bytes")
    source_path = audio.get("path")
    if payload is not None:
        waveform, sample_rate = sf.read(io.BytesIO(payload), dtype="float32")
    elif source_path:
        waveform, sample_rate = sf.read(source_path, dtype="float32")
    else:
        return None

    if waveform.ndim == 2:
        waveform = waveform.mean(axis=1)
    if int(sample_rate) != SAMPLE_RATE:
        divisor = np.gcd(int(sample_rate), SAMPLE_RATE)
        waveform = resample_poly(
            waveform,
            SAMPLE_RATE // int(divisor),
            int(sample_rate) // int(divisor),
        ).astype(np.float32)
    if waveform.ndim != 1 or waveform.size < SAMPLE_RATE // 2:
        return None
    return np.clip(waveform, -1.0, 1.0).astype(np.float32)


def load_validation_samples():
    rows = []
    for index, (config, lang_code, expected_script) in enumerate(LANGUAGES):
        dataset = load_dataset(DATASET, config, split="validation", streaming=True)
        dataset = dataset.shuffle(
            seed=SEED + 100 + index,
            buffer_size=max(128, min(1024, SAMPLES_PER_LANGUAGE)),
        )
        dataset = dataset.cast_column("audio", Audio(decode=False))
        language_rows = []
        for item in dataset:
            reference = (item.get("transcription") or "").strip()
            waveform = decode_audio(item)
            if not reference or waveform is None:
                continue
            language_rows.append(
                {
                    "language": lang_code,
                    "config": config,
                    "reference": reference,
                    "waveform": waveform,
                    "sample_rate": SAMPLE_RATE,
                    "sample_id": str(item.get("id", "")),
                    "expected_script": expected_script,
                }
            )
            if len(language_rows) >= SAMPLES_PER_LANGUAGE:
                break
        if len(language_rows) != SAMPLES_PER_LANGUAGE:
            raise RuntimeError(
                f"{config}/validation: wanted {SAMPLES_PER_LANGUAGE} usable samples, "
                f"received {len(language_rows)}"
            )
        rows.extend(language_rows)
        print(
            "FLEURS_SAMPLES "
            + json.dumps(
                {"config": config, "language_code": lang_code, "count": len(language_rows)}
            ),
            flush=True,
        )
    return rows


def script_profile(text: str, expected_script: str) -> tuple[str, float]:
    counts: dict[str, int] = {}
    letters = []
    for char in text:
        if not unicodedata.category(char).startswith("L"):
            continue
        letters.append(char)
        script = unicodedata.name(char, "UNKNOWN").split(" ", 1)[0]
        counts[script] = counts.get(script, 0) + 1
    dominant = max(counts, key=counts.get) if counts else "NONE"
    expected = (
        sum(
            unicodedata.name(char, "UNKNOWN").startswith(expected_script)
            for char in letters
        )
        / len(letters)
        if letters
        else 0.0
    )
    return dominant, float(expected)


def main() -> None:
    import torch

    torch.set_num_threads(min(4, os.cpu_count() or 2))
    out_dir = Path("outputs/sovereign-indicconformer-fleurs")
    out_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = Path(os.environ.get("INDICCONFORMER_CHECKPOINT", "/tmp/indicconformer_600m.nemo"))

    download_info = download_checkpoint(checkpoint)
    print("INDICCONFORMER_CHECKPOINT " + json.dumps(download_info), flush=True)

    samples = load_validation_samples()
    waveforms = [item["waveform"] for item in samples]
    rates = [item["sample_rate"] for item in samples]
    lang_codes = [item["language"] for item in samples]

    adapter = IndicConformerHybridASR(
        model_id=str(checkpoint),
        decode_mode="ctc",
        empty_audio_marks_skip=False,
    )
    started = time.monotonic()
    try:
        adapter.load_model(num_gpus=0)
        model_load_seconds = round(time.monotonic() - started, 2)
        decode_started = time.monotonic()
        hypotheses, returned_languages = adapter.generate(
            waveforms,
            rates,
            lang_codes,
            decode_mode="ctc",
        )
        decode_seconds = round(time.monotonic() - decode_started, 2)
    finally:
        adapter.unload_model()

    if len(hypotheses) != len(samples):
        raise RuntimeError(
            f"Model produced {len(hypotheses)} results for {len(samples)} samples"
        )

    predictions = []
    by_language = {}
    for item, hypothesis, returned_language in zip(
        samples, hypotheses, returned_languages, strict=True
    ):
        dominant, expected_fraction = script_profile(
            hypothesis, item["expected_script"]
        )
        predictions.append(
            {
                "language": item["language"],
                "config": item["config"],
                "sample_id": item["sample_id"],
                "reference": item["reference"],
                "hypothesis": hypothesis,
                "dominant_script": dominant,
                "expected_script_fraction": expected_fraction,
                "returned_language": returned_language,
            }
        )

    for lang_code in sorted({item["language"] for item in predictions}):
        subset = [item for item in predictions if item["language"] == lang_code]
        metrics = calculate_metrics(
            [item["reference"] for item in subset],
            [item["hypothesis"] for item in subset],
        )
        by_language[lang_code] = {
            **metrics,
            "expected_script_fraction": float(
                np.mean([item["expected_script_fraction"] for item in subset])
            ),
            "dominant_scripts": [item["dominant_script"] for item in subset],
            "clips": len(subset),
        }

    summary = {
        "status": "completed",
        "model": "AI4Bharat IndicConformer 600M multilingual hybrid",
        "checkpoint_url": MODEL_URL,
        "checkpoint_sha256": download_info["sha256"],
        "dataset": DATASET,
        "split": "validation",
        "clips_per_language": SAMPLES_PER_LANGUAGE,
        "total_clips": len(samples),
        "decode_mode": "CTC greedy",
        "model_load_seconds": model_load_seconds,
        "decode_seconds": decode_seconds,
        "macro_wer": float(np.mean([metrics["wer"] for metrics in by_language.values()])),
        "macro_cer": float(np.mean([metrics["cer"] for metrics in by_language.values()])),
        "macro_expected_script_fraction": float(
            np.mean([metrics["expected_script_fraction"] for metrics in by_language.values()])
        ),
        "per_language": by_language,
        "note": (
            "Tiny FLEURS validation baseline only; not a statistically powered benchmark. "
            "No training or held-out test split use. Raw audio and model weights are not exported."
        ),
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (out_dir / "predictions.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "language", "config", "sample_id", "reference", "hypothesis",
                "dominant_script", "expected_script_fraction", "returned_language",
            ],
        )
        writer.writeheader()
        writer.writerows(predictions)

    print("INDICCONFORMER_METRICS " + json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
