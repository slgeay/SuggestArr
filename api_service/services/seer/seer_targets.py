"""Lightweight Seer target identifiers (no heavy service imports).

A *target* names which Seer instance a manual request is delivered to:
``primary`` (the historical ``SEER_API_URL`` instance) or ``secondary`` (the
optional ``SECONDARY_SEER_*`` instance).  Targets are carried in queued
payloads under ``_seer_target``; rows without the key are primary's, so
payloads written before this feature existed keep their meaning.
"""

from typing import Any

VALID_TARGETS = frozenset({"primary", "secondary"})

# Payload key recording the target a queued row is delivered to.
SEER_TARGET_PAYLOAD_KEY = "_seer_target"


def normalize_seer_target(value: Any) -> str:
    """
    Normalize a user-supplied Seer target identifier.

    Args:
        value: Raw target value from config or API input.

    Returns:
        ``primary`` or ``secondary``; anything unrecognized (including
        ``None``) normalizes to ``primary``.
    """
    target = str(value or "primary").strip().lower()
    return target if target in VALID_TARGETS else "primary"


def payload_seer_target(payload: Any) -> str:
    """
    Read the Seer target of a queued payload.

    Args:
        payload: Decoded payload dict of a pending_requests row (or anything
            else, which normalizes to ``primary``).

    Returns:
        ``primary`` or ``secondary``.
    """
    if not isinstance(payload, dict):
        return "primary"
    return normalize_seer_target(payload.get(SEER_TARGET_PAYLOAD_KEY))
