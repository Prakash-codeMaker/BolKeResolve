"""Compatibility import for the original ShopVoice research tests.

The maintained policy implementation now lives in backend.transactional_confirmation.
"""
from backend.transactional_confirmation import (  # noqa: F401
    ConfirmationReceipt,
    ConfirmationSession,
    GateResult,
    GateStatus,
    SlotType,
    TransactionalConfirmationGate,
)
