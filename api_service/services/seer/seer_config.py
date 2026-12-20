"""
Helpers for routing requests to the primary or optional secondary Seer instance.

The secondary instance is configured with the flat ``SECONDARY_SEER_*`` keys
(config.yaml, ``services`` section).  It is entirely optional: every helper
treats a missing or incomplete secondary configuration as "not configured"
rather than an error, so installations without it behave exactly as before.
"""
from typing import Any, Dict, List, Optional

from api_service.config.logger_manager import LoggerManager
from api_service.services.seer.seer_client import SeerClient
from api_service.services.seer.seer_targets import normalize_seer_target

logger = LoggerManager.get_logger("SeerConfig")

# Flat config keys per target; the primary keys are the historical ones.
_TARGET_KEYS = {
    "primary": {
        "api_url": "SEER_API_URL",
        "token": "SEER_TOKEN",
        "session_token": "SEER_SESSION_TOKEN",
        "user_name": "SEER_USER_NAME",
        "password": "SEER_USER_PSW",
        "label": "SEER_PRIMARY_LABEL",
        "external_url": "SEER_EXTERNAL_URL",
    },
    "secondary": {
        "api_url": "SECONDARY_SEER_API_URL",
        "token": "SECONDARY_SEER_TOKEN",
        "session_token": "SECONDARY_SEER_SESSION_TOKEN",
        "user_name": "SECONDARY_SEER_USER_NAME",
        "password": "SECONDARY_SEER_USER_PSW",
        "label": "SECONDARY_SEER_LABEL",
        "external_url": None,
    },
}

_DEFAULT_LABELS = {"primary": "Primary", "secondary": "Secondary"}


def get_seer_target_config(env_vars: Dict[str, Any], target: str = "primary") -> Optional[Dict[str, Any]]:
    """
    Extract connection settings for a Seer target.

    Args:
        env_vars: Flat runtime configuration dictionary.
        target: ``primary`` or ``secondary``.

    Returns:
        Dict with api_url, token, session_token, user_name, password keys, or
        None when the target is not fully configured (URL and token required).
    """
    keys = _TARGET_KEYS[normalize_seer_target(target)]
    api_url = str(env_vars.get(keys["api_url"]) or "").strip()
    token = str(env_vars.get(keys["token"]) or "").strip()
    if not api_url or not token:
        return None
    return {
        "api_url": api_url,
        "token": token,
        "session_token": env_vars.get(keys["session_token"]),
        "user_name": env_vars.get(keys["user_name"]),
        "password": env_vars.get(keys["password"]),
    }


def is_secondary_seer_configured(env_vars: Dict[str, Any]) -> bool:
    """
    Return True when the optional secondary Seer instance is configured.

    Args:
        env_vars: Flat runtime configuration dictionary.

    Returns:
        True when SECONDARY_SEER_API_URL and SECONDARY_SEER_TOKEN are both set.
    """
    return get_seer_target_config(env_vars, "secondary") is not None


def create_seer_client(env_vars: Dict[str, Any], target: str = "primary", **runtime_kwargs) -> Optional[SeerClient]:
    """
    Build a ``SeerClient`` for the requested target.

    The construction mirrors the queue worker's delivery client (same season
    and first-season-only settings); extra keyword arguments override it.

    Args:
        env_vars: Flat runtime configuration dictionary.
        target: ``primary`` or ``secondary``.
        **runtime_kwargs: Extra keyword arguments forwarded to ``SeerClient``.

    Returns:
        Configured client, or None when the target is not configured.
    """
    config = get_seer_target_config(env_vars, target)
    if not config:
        return None

    kwargs = {
        "number_of_seasons": env_vars.get("FILTER_NUM_SEASONS") or "all",
        "exclude_downloaded": False,
        "exclude_watched": False,  # pre-checks already done at enqueue time
        "request_first_season_only": env_vars.get("REQUEST_FIRST_SEASON_ONLY", False),
    }
    kwargs.update(runtime_kwargs)

    return SeerClient(
        config["api_url"],
        config["token"],
        seer_user_name=config.get("user_name"),
        seer_password=config.get("password"),
        session_token=config.get("session_token"),
        **kwargs,
    )


def list_seer_targets(env_vars: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    List the Seer targets for UI routing and deep links.

    Both targets are always returned, so a client can render the secondary
    choice as unavailable instead of hiding it.

    Args:
        env_vars: Flat runtime configuration dictionary.

    Returns:
        List of two dicts (primary, then secondary) with id, label,
        configured, and web_url keys; web_url is None when the target is not
        configured.  The primary web URL prefers SEER_EXTERNAL_URL (the
        browser-facing address) over the API URL.
    """
    targets: List[Dict[str, Any]] = []
    for target in ("primary", "secondary"):
        keys = _TARGET_KEYS[target]
        config = get_seer_target_config(env_vars, target)
        label = str(env_vars.get(keys["label"]) or "").strip() or _DEFAULT_LABELS[target]
        web_url = None
        if config:
            external_key = keys["external_url"]
            external = str(env_vars.get(external_key) or "").strip() if external_key else ""
            web_url = (external or config["api_url"]).rstrip("/")
        targets.append({
            "id": target,
            "label": label,
            "configured": config is not None,
            "web_url": web_url,
        })
    return targets
