from __future__ import annotations

import logging
import os

logger = logging.getLogger("qa_toolkit.keystore")

SERVICE = "RWS Protect QA Toolkit"
ACCOUNT = "gemini_api_key"


def get_api_key() -> str:
    """
    Return the active Gemini API key.
    Checks QA_AI_API_KEY env var first (developer machines with .env), then
    falls back to Windows Credential Manager via keyring.
    """
    env_key = os.getenv("QA_AI_API_KEY", "").strip()
    if env_key:
        return env_key
    try:
        import keyring

        return (keyring.get_password(SERVICE, ACCOUNT) or "").strip()
    except Exception as exc:
        logger.warning("Could not read API key from Credential Manager: %s", exc)
        return ""


def get_api_key_source() -> str:
    """Return where the active key comes from ('env', 'keyring', or 'none') without exposing the key."""
    if os.getenv("QA_AI_API_KEY", "").strip():
        return "env"
    try:
        import keyring

        if (keyring.get_password(SERVICE, ACCOUNT) or "").strip():
            return "keyring"
    except Exception as exc:
        logger.warning("Could not check Credential Manager status: %s", exc)
    return "none"


def set_api_key(key: str) -> None:
    """Save the pilot Gemini API key to Windows Credential Manager."""
    import keyring

    cleaned = key.strip()
    if not cleaned:
        raise ValueError("API key cannot be empty.")
    keyring.set_password(SERVICE, ACCOUNT, cleaned)


def clear_api_key() -> None:
    """Remove the saved pilot Gemini API key from Windows Credential Manager."""
    import keyring
    from keyring.errors import PasswordDeleteError

    try:
        keyring.delete_password(SERVICE, ACCOUNT)
    except PasswordDeleteError:
        pass
