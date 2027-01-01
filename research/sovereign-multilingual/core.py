"""Metrics and a masked token-logit distillation loss for shared-tokenizer ASR models."""
from __future__ import annotations
import unicodedata
import torch
import torch.nn.functional as F

LANGUAGE_NAMES = {"as_in": "assamese", "bn_in": "bengali", "gu_in": "gujarati", "hi_in": "hindi"}

def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", str(text)).lower()
    kept = []
    for ch in text:
        category = unicodedata.category(ch)
        kept.append(ch if ch.isspace() or category[0] in {"L", "M", "N"} else " ")
    return " ".join("".join(kept).split())

def edit_distance(ref: list[str], hyp: list[str]) -> int:
    if len(ref) < len(hyp):
        ref, hyp = hyp, ref
    prev = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        cur = [i]
        for j, b in enumerate(hyp, 1):
            cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j-1] + (a != b)))
        prev = cur
    return prev[-1]

def calculate_metrics(references: list[str], hypotheses: list[str]) -> dict:
    if not references or len(references) != len(hypotheses):
        raise ValueError("references and hypotheses must be non-empty and equally sized")
    refs = [normalize_text(x) for x in references]
    hyps = [normalize_text(x) for x in hypotheses]
    we = sum(edit_distance(a.split(), b.split()) for a, b in zip(refs, hyps))
    ce = sum(edit_distance(list(a.replace(" ", "")), list(b.replace(" ", ""))) for a, b in zip(refs, hyps))
    nw = sum(len(x.split()) for x in refs)
    nc = sum(len(x.replace(" ", "")) for x in refs)
    return {"clips": len(refs), "wer": we / max(1, nw), "cer": ce / max(1, nc)}

def distillation_loss(student_logits: torch.Tensor, teacher_logits: torch.Tensor,
                      labels: torch.Tensor, temperature: float) -> torch.Tensor:
    if student_logits.shape != teacher_logits.shape:
        raise ValueError("teacher/student logits must have identical shapes and vocabulary")
    if temperature <= 0:
        raise ValueError("temperature must be positive")
    mask = labels.ne(-100)
    if not bool(mask.any()):
        raise ValueError("batch contains no valid target tokens")
    student_log = F.log_softmax(student_logits.float() / temperature, dim=-1)
    teacher_prob = F.softmax(teacher_logits.float() / temperature, dim=-1)
    per_token = F.kl_div(student_log, teacher_prob, reduction="none").sum(-1)
    return (per_token * mask).sum() / mask.sum() * (temperature ** 2)
