#!/usr/bin/env python3
"""FLEURS multilingual ASR teacher/student distillation pilot."""
from __future__ import annotations
import argparse, csv, io, json, math, os, random, time
from pathlib import Path
import numpy as np
import soundfile as sf
import torch
from datasets import Audio, load_dataset
from peft import LoraConfig, get_peft_model
from scipy.signal import resample_poly
from transformers import WhisperForConditionalGeneration, WhisperProcessor
from core import LANGUAGE_NAMES, calculate_metrics, distillation_loss

SR = 16000
DATASET = "google/fleurs"

def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--languages", default="hi_in,bn_in,as_in,gu_in")
    p.add_argument("--teacher-model", default="openai/whisper-large-v3-turbo")
    p.add_argument("--student-model", default="openai/whisper-base")
    p.add_argument("--train-per-language", type=int, default=1500)
    p.add_argument("--validation-per-language", type=int, default=128)
    p.add_argument("--test-per-language", type=int, default=128)
    p.add_argument("--max-steps", type=int, default=1500)
    p.add_argument("--batch-size", type=int, default=2)
    p.add_argument("--gradient-accumulation", type=int, default=4)
    p.add_argument("--learning-rate", type=float, default=1e-4)
    p.add_argument("--temperature", type=float, default=2.0)
    p.add_argument("--ce-weight", type=float, default=0.5)
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--max-new-tokens", type=int, default=128)
    p.add_argument("--seed", type=int, default=20270101)
    p.add_argument("--output-dir", default="outputs/sovereign-multilingual-pilot")
    p.add_argument("--smoke", action="store_true")
    a = p.parse_args()
    if a.smoke:
        a.languages = "hi_in,bn_in"
        a.teacher_model = a.student_model = "openai/whisper-tiny"
        a.train_per_language, a.validation_per_language, a.test_per_language = 4, 2, 2
        a.max_steps = a.batch_size = a.gradient_accumulation = 1
        a.output_dir = "outputs/sovereign-multilingual-smoke"
        a.max_new_tokens = 48
    a.languages = [x.strip() for x in a.languages.split(",") if x.strip()]
    if len(a.languages) < 2 or set(a.languages) - set(LANGUAGE_NAMES):
        p.error(f"languages must be selected from: {', '.join(sorted(LANGUAGE_NAMES))}")
    for k in ("train_per_language", "validation_per_language", "test_per_language",
              "max_steps", "batch_size", "gradient_accumulation", "lora_r"):
        if getattr(a, k) < 1:
            p.error(f"--{k.replace('_','-')} must be positive")
    if a.learning_rate <= 0 or a.temperature <= 0 or not 0 < a.ce_weight <= 1:
        p.error("learning rate and temperature must be positive; CE weight must be in (0,1]")
    return a

def decode_audio(row):
    audio = row.get("audio") or {}
    payload, path = audio.get("bytes"), audio.get("path")
    if payload is not None:
        wav, rate = sf.read(io.BytesIO(payload), dtype="float32")
    elif path:
        wav, rate = sf.read(path, dtype="float32")
    else:
        return None
    if wav.ndim == 2:
        wav = wav.mean(axis=1)
    if int(rate) != SR:
        g = math.gcd(int(rate), SR)
        wav = resample_poly(wav, SR // g, int(rate) // g).astype(np.float32)
    if wav.ndim != 1 or wav.size < SR // 2:
        return None
    return np.clip(wav[:SR * 30], -1.0, 1.0).astype(np.float32)

def load_split(config, split, limit, seed, processor):
    ds = load_dataset(DATASET, config, split=split, streaming=True)
    ds = ds.shuffle(seed=seed, buffer_size=max(128, min(1024, limit)))
    ds = ds.cast_column("audio", Audio(decode=False))
    rows, tok = [], processor.tokenizer
    tok.set_prefix_tokens(language=LANGUAGE_NAMES[config], task="transcribe")
    for item in ds:
        text = (item.get("transcription") or "").strip()
        wav = decode_audio(item)
        if not text or wav is None:
            continue
        feat = processor.feature_extractor(
            wav, sampling_rate=SR, padding="max_length", truncation=True,
            max_length=SR * 30, return_tensors="np"
        ).input_features[0]
        labels = tok(text).input_ids
        if labels and labels[0] == tok.bos_token_id:
            labels = labels[1:]
        if labels:
            rows.append({"language": config, "reference": text,
                         "features": np.asarray(feat, dtype=np.float16), "labels": labels})
        if len(rows) >= limit:
            break
    if len(rows) != limit:
        raise RuntimeError(f"{config}/{split}: wanted {limit} valid clips, got {len(rows)}")
    return rows

def collate(rows, device):
    feats = torch.tensor(np.stack([r["features"] for r in rows]), dtype=torch.float32, device=device)
    width = max(len(r["labels"]) for r in rows)
    labels = torch.full((len(rows), width), -100, dtype=torch.long, device=device)
    for i, row in enumerate(rows):
        labels[i, :len(row["labels"])] = torch.tensor(row["labels"], device=device)
    return feats, labels

def autocast(device, dtype):
    return torch.autocast(device_type="cuda", dtype=dtype) if device.type == "cuda" else torch.autocast(device_type="cpu", enabled=False)

def evaluate(model, rows, processor, device, dtype, label, out, max_tokens):
    model.eval()
    refs, hyps, predictions = [], [], []
    for i, row in enumerate(rows):
        processor.tokenizer.set_prefix_tokens(language=LANGUAGE_NAMES[row["language"]], task="transcribe")
        feat = torch.tensor(row["features"], dtype=torch.float32, device=device).unsqueeze(0)
        with torch.inference_mode(), autocast(device, dtype):
            ids = model.generate(input_features=feat, language=LANGUAGE_NAMES[row["language"]],
                                 task="transcribe", num_beams=1, max_new_tokens=max_tokens,
                                 no_repeat_ngram_size=3)
        hyp = processor.tokenizer.batch_decode(ids, skip_special_tokens=True)[0].strip()
        refs.append(row["reference"]); hyps.append(hyp)
        predictions.append({"language": row["language"], "reference": row["reference"], "hypothesis": hyp})
    by_lang = {}
    for lang in sorted({r["language"] for r in rows}):
        indices = [i for i, r in enumerate(rows) if r["language"] == lang]
        by_lang[lang] = calculate_metrics([refs[i] for i in indices], [hyps[i] for i in indices])
    metrics = {"label": label, "macro_wer": float(np.mean([m["wer"] for m in by_lang.values()])),
               "macro_cer": float(np.mean([m["cer"] for m in by_lang.values()])),
               "pooled": calculate_metrics(refs, hyps), "per_language": by_lang}
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{label}_metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / f"{label}_predictions.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["language", "reference", "hypothesis"]); w.writeheader(); w.writerows(predictions)
    print("METRICS " + json.dumps(metrics, ensure_ascii=False), flush=True)
    return metrics

def train(teacher, student, train_rows, processor, args, device, dtype):
    teacher.eval()
    student.train()
    params = [p for p in student.parameters() if p.requires_grad]
    if not params:
        raise RuntimeError("No trainable LoRA parameters found")
    opt = torch.optim.AdamW(params, lr=args.learning_rate, weight_decay=0.01)
    scaler = torch.cuda.amp.GradScaler(enabled=(device.type == "cuda" and dtype == torch.float16))
    rng = random.Random(args.seed)
    history = []
    opt.zero_grad(set_to_none=True)
    for step in range(1, args.max_steps + 1):
        batch = [train_rows[rng.randrange(len(train_rows))] for _ in range(args.batch_size)]
        feat, labels = collate(batch, device)
        for row in batch:
            processor.tokenizer.set_prefix_tokens(language=LANGUAGE_NAMES[row["language"]], task="transcribe")
        with torch.no_grad(), autocast(device, dtype):
            t_logits = teacher(input_features=feat, labels=labels).logits
        with autocast(device, dtype):
            s_out = student(input_features=feat, labels=labels)
            kl = distillation_loss(s_out.logits, t_logits, labels, args.temperature)
            loss = args.ce_weight * s_out.loss + (1.0 - args.ce_weight) * kl
            scaled = loss / args.gradient_accumulation
        if scaler.is_enabled():
            scaler.scale(scaled).backward()
        else:
            scaled.backward()
        if step % args.gradient_accumulation == 0 or step == args.max_steps:
            if scaler.is_enabled():
                scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            if scaler.is_enabled():
                scaler.step(opt); scaler.update()
            else:
                opt.step()
            opt.zero_grad(set_to_none=True)
        item = {"step": step, "loss": float(loss.detach().cpu()),
                "ce": float(s_out.loss.detach().cpu()), "kl": float(kl.detach().cpu())}
        history.append(item)
        if step == 1 or step % 25 == 0 or step == args.max_steps:
            print("TRAIN " + json.dumps(item), flush=True)
    return history

def main():
    a = parse_args()
    random.seed(a.seed); np.random.seed(a.seed); torch.manual_seed(a.seed)
    out = Path(a.output_dir); out.mkdir(parents=True, exist_ok=True)
    if torch.cuda.is_available():
        device = torch.device("cuda")
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    else:
        device, dtype = torch.device("cpu"), torch.float32
    if device.type != "cuda" and not a.smoke:
        raise RuntimeError("Full training requires CUDA; --smoke is the only supported CPU mode.")
    print("ENV " + json.dumps({"device": str(device), "dtype": str(dtype), "languages": a.languages}), flush=True)
    processor = WhisperProcessor.from_pretrained(a.student_model)
    data = {"train": [], "validation": [], "test": []}
    for i, lang in enumerate(a.languages):
        data["train"] += load_split(lang, "train", a.train_per_language, a.seed + i, processor)
        data["validation"] += load_split(lang, "validation", a.validation_per_language, a.seed + 100 + i, processor)
        data["test"] += load_split(lang, "test", a.test_per_language, a.seed + 200 + i, processor)
        print(f"DATA {lang}: train={a.train_per_language} validation={a.validation_per_language} test={a.test_per_language}", flush=True)
    teacher = WhisperForConditionalGeneration.from_pretrained(a.teacher_model, torch_dtype=dtype, low_cpu_mem_usage=True).to(device).eval()
    for p in teacher.parameters(): p.requires_grad_(False)
    base = WhisperForConditionalGeneration.from_pretrained(a.student_model, torch_dtype=dtype, low_cpu_mem_usage=True).to(device)
    base.config.use_cache = False
    student = get_peft_model(base, LoraConfig(r=a.lora_r, lora_alpha=2*a.lora_r, lora_dropout=0.05,
                                              target_modules=["q_proj", "v_proj"], bias="none")).to(device)
    student.print_trainable_parameters()
    teacher_val = evaluate(teacher, data["validation"], processor, device, dtype, "teacher_validation", out, a.max_new_tokens)
    student_before = evaluate(student, data["validation"], processor, device, dtype, "student_before_validation", out, a.max_new_tokens)
    started = time.time()
    history = train(teacher, student, data["train"], processor, a, device, dtype)
    student.eval()
    student_val = evaluate(student, data["validation"], processor, device, dtype, "student_after_validation", out, a.max_new_tokens)
    student_test = evaluate(student, data["test"], processor, device, dtype, "student_after_test", out, a.max_new_tokens)
    student.save_pretrained(out / "adapter", safe_serialization=True)
    processor.save_pretrained(out / "adapter")
    merged = student.merge_and_unload()
    merged.save_pretrained(out / "merged_model", safe_serialization=True)
    processor.save_pretrained(out / "merged_model")
    (out / "training_history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")
    summary = {
        "status": "completed", "languages": a.languages, "dataset": DATASET, "dataset_license": "CC-BY-4.0",
        "teacher": a.teacher_model, "student_base": a.student_model, "training_steps": a.max_steps,
        "device": str(device), "training_seconds": round(time.time() - started, 2),
        "teacher_validation": teacher_val, "student_before_validation": student_before,
        "student_after_validation": student_val, "student_after_test": student_test,
        "note": "Pilot only; FLEURS is read speech, not conversational robustness or all-22-language readiness."
    }
    (out / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("FINAL_SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)

if __name__ == "__main__":
    main()
