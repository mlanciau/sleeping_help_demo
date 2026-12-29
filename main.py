"""FastAPI entrypoint for running Sleep Helper locally or on Google Cloud Run."""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from google.adk.cli.fast_api import get_fast_api_app

from sleep_helper.observability import configure_structured_logging, configure_tracing

load_dotenv()

AGENTS_DIR = str(Path(__file__).resolve().parent)


def _is_truthy(val: str) -> bool:
    return val.strip().lower() in {"1", "true", "yes", "on"}


def create_app():
    """Build the FastAPI application serving the Sleep Helper ADK App and Web UI."""
    configure_structured_logging()
    configure_tracing()

    allowed_origins_env = os.getenv("ALLOWED_ORIGINS", "*")
    allow_origins = [o.strip() for o in allowed_origins_env.split(",") if o.strip()]
    serve_web = _is_truthy(os.getenv("SERVE_WEB_INTERFACE", "true"))
    export_otel = _is_truthy(os.getenv("OTEL_EXPORT_TO_CLOUD", "false"))

    session_service_uri = os.getenv("SESSION_SERVICE_URI") or None
    artifact_service_uri = os.getenv("ARTIFACT_SERVICE_URI") or None

    running_on_cloud_run = bool(os.getenv("K_SERVICE"))
    # Default to persistent local SQLite storage in dev unless explicit managed URIs
    # (e.g., Agent Engine sessions / Cloud SQL / GCS artifacts) are configured.
    use_local_storage = (
        not running_on_cloud_run
        and session_service_uri is None
        and artifact_service_uri is None
    )

    kwargs = {
        "agents_dir": AGENTS_DIR,
        "allow_origins": allow_origins,
        "web": serve_web,
        "use_local_storage": use_local_storage,
        "otel_to_cloud": export_otel,
        "trace_to_cloud": export_otel,
    }
    if session_service_uri:
        kwargs["session_service_uri"] = session_service_uri
    if artifact_service_uri:
        kwargs["artifact_service_uri"] = artifact_service_uri

    logo_text = os.getenv("LOGO_TEXT") or None
    logo_image_url = os.getenv("LOGO_IMAGE_URL") or None
    if logo_text and logo_image_url:
        kwargs["logo_text"] = logo_text
        kwargs["logo_image_url"] = logo_image_url

    fastapi_app = get_fast_api_app(**kwargs)

    @fastapi_app.get("/healthz", tags=["health"])
    def healthz() -> dict[str, str]:
        return {"status": "ok", "agent": "sleep_helper"}

    return fastapi_app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)
