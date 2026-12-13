#!/usr/bin/env python3
"""Local chunked Hinglish ASR inference using the selected ShopVoice prototype.

Usage:
  python research/shopvoice-lab/inference_hinglish.py recording.wav
  python research/shopvoice-lab/inference_hinglish.py recording.wav --output result.json --device cpu

The default checkpoint is a research prototype. Verify model and training-data
rights before any commercial use. This script processes audio locally and does
not upload recordings to a service.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from scipy.signal import resample_poly
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

DEFAULT_MODEL = "abhishekgautamm/whisper-base-hinglish"
SAMPLE_RATE = 16_000


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path, help="Input WAV/FLAC/OGG supported by SoundFile")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON output path")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--chunk-seconds", type=float, default=25.0)
    parser.add_argument("--overlap-seconds", type=float, default=1.0)
    parser.add_argument("--max-new-tokens", type=int, default=224)
    parser.add_argument("--no-repeat-ngram-size", type=int, default=3)
    parser.add_argument("--repetition-penalty", type=float, default=1.1)
    return parser.parse_args()


def load_audio(path: Path) -> np.ndarray:
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Audio file does not exist: {path}")
    audio, sr = sf.read(path, dtype="float32", always_2d=False)
    if audio.ndim == 2:
        audio = audio.mean(axis=1)
    if audio.ndim != 1 or audio.size == 0:
        raise ValueError("Expected a non-empty mono or stereo audio file")
    if sr != SAMPLE_RATE:
        factor = math.gcd(int(sr), SAMPLE_RATE)
        audio = resample_poly(
            audio, SAMPLE_RATE // factor, int(sr) // factor
        ).astype(np.float32)
    audio = np.nan_to_num(audio, copy=False)
    peak = float(np.max(np.abs(audio)))
    if peak > 1.0:
        audio = audio / peak
    return np.clip(audio, -1.0, 1.0).astype(np.float32)


def merge_text(previous: str, current: str, max_overlap_words: int = 20) -> str:
    """Remove duplicated words at overlapping chunk boundaries."""
    a = previous.split()
    b = current.split()
    max_k = min(max_overlap_words, len(a), len(b))
    best = 0
    for k in range(1, max_k + 1):
        left = [x.strip(".,!?;:").lower() for x in a[-k:]]
        right = [x.strip(".,!?;:").lower() for x in b[:k]]
        if left == right:
            best = k
    return " ".join(a + b[best:])


def transcribe(args):
    if args.threads < 1 or args.chunk_seconds <= 0 or args.overlap_seconds < 0:
        raise ValueError("Threads/chunk-seconds must be positive; overlap cannot be negative")
    if args.overlap_seconds >= args.chunk_seconds:
        raise ValueError("Overlap must be smaller than chunk length")
    if args.max_new_tokens < 1 or args.no_repeat_ngram_size < 0 or args.repetition_penalty < 1.0:
        raise ValueError("Invalid decoding parameters")

    torch.set_num_threads(min(args.threads, os.cpu_count() or 1))
    if args.device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is not available")
    device = "cuda" if args.device == "cuda" or (
        args.device == "auto" and torch.cuda.is_available()
    ) else "cpu"

    print(f"Loading {args.model} on {device}...", flush=True)
    processor = AutoProcessor.from_pretrained(args.model)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(args.model).to(device).eval()
    if hasattr(model, "generation_config"):
        model.generation_config.task = "transcribe"
        model.generation_config.language = "en"
        model.generation_config.forced_decoder_ids = None

    audio = load_audio(args.audio)
    duration = len(audio) / SAMPLE_RATE
    chunk_size = int(args.chunk_seconds * SAMPLE_RATE)
    stride = int((args.chunk_seconds - args.overlap_seconds) * SAMPLE_RATE)
    starts = list(range(0, len(audio), stride))
    segments = []
    transcript = ""
    started = time.perf_counter()

    for idx, start in enumerate(starts):
        end = min(start + chunk_size, len(audio))
        chunk = audio[start:end]
        if len(chunk) < int(0.25 * SAMPLE_RATE):
            break

        inputs = processor(
            chunk,
            sampling_rate=SAMPLE_RATE,
            return_tensors="pt",
        )
        inputs = {k: v.to(device) for k, v in inputs.items()}

        with torch.inference_mode():
            generated = model.generate(
                **inputs,
                max_new_tokens=args.max_new_tokens,
                num_beams=1,
                language="en",
                task="transcribe",
                no_repeat_ngram_size=args.no_repeat_ngram_size,
                repetition_penalty=args.repetition_penalty,
            )

        text = processor.batch_decode(generated, skip_special_tokens=True)[0].strip()
        segments.append({
            "start_seconds": round(start / SAMPLE_RATE, 3),
            "end_seconds": round(end / SAMPLE_RATE, 3),
            "text": text,
        })
        transcript = merge_text(transcript, text) if transcript else text
        print(f"Transcribed chunk {idx + 1}/{len(starts)}", flush=True)
        if end == len(audio):
            break

    elapsed = time.perf_counter() - started
    result = {
        "model": args.model,
        "device": device,
        "input_file": str(args.audio),
        "sample_rate": SAMPLE_RATE,
        "duration_seconds": round(duration, 3),
        "inference_seconds": round(elapsed, 3),
        "real_time_factor": round(elapsed / max(duration, 1e-9), 3),
        "transcript": transcript,
        "segments": segments,
        "note": "Research prototype; local inference only. Validate on licensed real customer audio before production use.",
    }
    return result


def main():
    args = parse_args()
    result = transcribe(args)
    output = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
