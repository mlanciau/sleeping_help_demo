"""Secure runtime secret resolution backed by Google Cloud Secret Manager."""

from __future__ import annotations

import logging
import os
from functools import lru_cache

logger = logging.getLogger(__name__)


def _is_production_runtime() -> bool:
    """Detect Cloud Run / production container runtimes."""
    return bool(os.getenv("K_SERVICE") or os.getenv("ENVIRONMENT", "").lower() == "production")


@lru_cache(maxsize=32)
def get_secret(
    secret_name: str,
    *,
    env_var: str | None = None,
    project_id: str | None = None,
    version: str = "latest",
) -> str | None:
    """Retrieve a secret securely without ever hardcoding credentials in source code.

    Resolution order:
    1. Environment variable injected securely by Cloud Run Secret Manager
       (`--set-secrets` / Terraform `secret_key_ref`) or local `.env` during dev.
    2. Direct fetch from Google Cloud Secret Manager API when
       ``ENABLE_SECRET_MANAGER=true`` and a GCP project ID is configured.

    Args:
        secret_name: Secret ID in Google Cloud Secret Manager (e.g., ``gemini-api-key``).
        env_var: Optional environment variable name where Cloud Run mounts the secret.
        project_id: Optional GCP project ID override (defaults to ``GOOGLE_CLOUD_PROJECT``).
        version: Secret Manager version alias or number (defaults to ``"latest"``).

    Returns:
        Secret value string if configured, or ``None`` if unavailable.
    """
    target_env = env_var or secret_name.upper().replace("-", "_")
    env_val = os.getenv(target_env)
    if env_val and env_val.strip():
        return env_val.strip()

    use_gsm = os.getenv("ENABLE_SECRET_MANAGER", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    if not use_gsm:
        return None

    resolved_project = project_id or os.getenv("GOOGLE_CLOUD_PROJECT")
    if not resolved_project:
        logger.warning(
            "Secret Manager enabled, but GOOGLE_CLOUD_PROJECT is unset; cannot fetch secret '%s'.",
            secret_name,
        )
        return None

    try:
        from google.cloud import secretmanager  # type: ignore[import-untyped]

        client = secretmanager.SecretManagerServiceClient()
        resource_name = (
            f"projects/{resolved_project}/secrets/{secret_name}/versions/{version}"
        )
        response = client.access_secret_version(request={"name": resource_name})
        return response.payload.data.decode("utf-8").strip()
    except ImportError:
        logger.warning(
            "google-cloud-secret-manager is not installed; rely on Cloud Run --set-secrets "
            "or install optional 'gcp' dependencies."
        )
        return None
    except Exception as exc:  # noqa: BLE001
        if _is_production_runtime():
            logger.error("Failed to retrieve secret '%s' from Secret Manager: %s", secret_name, exc)
        else:
            logger.warning("Secret Manager lookup skipped for '%s': %s", secret_name, exc)
        return None


def clear_secret_cache() -> None:
    """Clear in-process cached secrets (useful for rotation and tests)."""
    get_secret.cache_clear()
