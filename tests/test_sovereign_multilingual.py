import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "research" / "sovereign-multilingual" / "core.py"
SPEC = importlib.util.spec_from_file_location("sovereign_core", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def test_language_mapping_covers_initial_indic_cohort():
    assert MODULE.LANGUAGE_NAMES == {
        "as_in": "assamese",
        "bn_in": "bengali",
        "gu_in": "gujarati",
        "hi_in": "hindi",
    }


def test_normalization_preserves_indic_marks_and_digits():
    text = "ମୋର UPI-ରେ ₹୮୫୦ ଗଲା!"
    normalized = MODULE.normalize_text(text)
    assert "୮୫୦" in normalized
    assert "ମୋର" in normalized
    assert "upi" in normalized
    assert "!" not in normalized


def test_metrics_are_bounded_and_report_clip_count():
    result = MODULE.calculate_metrics(["नमस्ते दुनिया", "বাংলা কথা"], ["नमस्ते दुनिया", "বাংলা কথা"])
    assert result["clips"] == 2
    assert result["wer"] == 0.0
    assert result["cer"] == 0.0


def test_distillation_loss_masks_padding_tokens():
    import torch
    logits = torch.zeros((1, 3, 5), requires_grad=True)
    teacher = torch.zeros((1, 3, 5))
    labels = torch.tensor([[1, 2, -100]])
    loss = MODULE.distillation_loss(logits, teacher, labels, temperature=2.0)
    assert torch.isfinite(loss)
    loss.backward()
    assert logits.grad is not None


def test_distillation_rejects_mismatched_vocab_shapes():
    import torch
    student = torch.zeros((1, 2, 5))
    teacher = torch.zeros((1, 2, 6))
    labels = torch.tensor([[1, 2]])
    try:
        MODULE.distillation_loss(student, teacher, labels, temperature=2.0)
    except ValueError as error:
        assert "identical shapes" in str(error)
    else:
        raise AssertionError("mismatched teacher/student vocabularies must fail")
