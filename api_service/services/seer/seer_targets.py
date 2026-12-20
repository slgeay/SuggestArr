"""Lightweight Seer target identifiers (no heavy service imports).

A *target* names which Seer instance a manual request is delivered to:
``primary`` (the historical ``SEER_API_URL`` instance) or ``secondary`` (the
optional ``SECONDARY_SEER_*`` instance).  Targets are carried in queued
payloads under ``_seer_target``; rows without the key are primary's, so
payloads written before this feature existed keep their meaning.
"""

from typing import Any, Optional, Tuple

VALID_TARGETS = frozenset({"primary", "secondary"})

# Payload key recording the target a queued row is delivered to.
SEER_TARGET_PAYLOAD_KEY = "_seer_target"

# Validation message shared by every decide endpoint, so the blueprints cannot drift.
SECONDARY_NOT_CONFIGURED_MESSAGE = "Secondary Seer is not configured."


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


def parse_seer_target(data: Any, secondary_configured: bool) -> Tuple[Optional[str], Optional[str]]:
    """
    Validate the optional ``seer_target`` field of a suggestion-decision body.

    Shared by every blueprint that decides suggestions (automation workflow,
    legacy job routes, public API v1) so the validation cannot drift between
    them.  Each blueprint builds its own error response from the returned
    message, because their error shapes differ.

    Args:
        data: The decoded JSON body.  Anything that is not a dict, or a body
            without the field (or with it null), means no target was sent.
        secondary_configured: Whether the secondary Seer is configured, i.e.
            ``is_secondary_seer_configured(load_env_vars())`` at the call site.

    Returns:
        ``(target, error_message)``: ``target`` is the normalized
        ``primary``/``secondary`` when the field was sent, ``None`` when it was
        absent (stored payloads keep their recorded target, and rows without
        one are primary's).  ``error_message`` is
        ``SECONDARY_NOT_CONFIGURED_MESSAGE`` when the secondary was requested
        but is not configured, otherwise ``None``.
    """
    if not isinstance(data, dict) or data.get("seer_target") is None:
        return None, None
    target = normalize_seer_target(data.get("seer_target"))
    if target == "secondary" and not secondary_configured:
        return None, SECONDARY_NOT_CONFIGURED_MESSAGE
    return target, None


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
