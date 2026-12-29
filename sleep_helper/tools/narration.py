"""ADK tool for expressive Gemini TTS voice narration saved as playable audio artifacts."""

from __future__ import annotations

import os

from google import genai
from google.adk.tools import ToolContext
from google.genai import types
from pydantic import ValidationError

from ..audio_utils import ensure_playable_audio, slugify_filename
from ..config import DEFAULT_VOICE, SOOTHING_VOICES, get_model_routing
from ..schemas import AudioArtifactResult, NarrationInput, ToolErrorResponse
from ..security.secrets import get_secret


def _create_genai_client() -> genai.Client:
    """Initialize a Google GenAI client using ADC (Enterprise/Vertex) or Secret Manager key."""
    use_enterprise = os.getenv("GOOGLE_GENAI_USE_ENTERPRISE", "").strip().lower() in {
        "1",
        "true",
    }
    if use_enterprise:
        return genai.Client()

    api_key = get_secret("gemini-api-key", env_var="GEMINI_API_KEY") or get_secret(
        "google-api-key", env_var="GOOGLE_API_KEY"
    )
    if api_key:
        return genai.Client(api_key=api_key)
    return genai.Client()


def _extract_audio_part(response: types.GenerateContentResponse) -> tuple[bytes, str | None]:
    """Extract the first inline audio blob from a GenerateContentResponse."""
    for candidate in response.candidates or []:
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or []:
            inline_data = getattr(part, "inline_data", None)
            if inline_data and inline_data.data:
                return inline_data.data, inline_data.mime_type
    raise ValueError("TTS model response did not contain any inline audio bytes.")


async def synthesize_sleep_narration_audio(
    script: str,
    tool_context: ToolContext,
    title: str = "sleep_narration",
    voice_name: str = DEFAULT_VOICE,
    style: str = "soft, slow, warm, reassuring bedtime narration with unhurried pacing",
) -> dict:
    """Synthesize a calming voice narration with Gemini TTS and store it as a playable ADK artifact.

    Call this tool when the user wants spoken guided relaxation, a body scan,
    cognitive shuffle, or a cozy bedtime story they can listen to with eyes closed.
    Expressive cues such as ``<short pause>`` and ``<sigh>`` are supported in ``script``.

    Args:
        script: The calming spoken text to narrate (10 to 3,500 characters).
        tool_context: ADK runtime tool context injected automatically.
        title: Short calm label used to build the saved WAV artifact filename (1 to 64 chars).
        voice_name: Prebuilt soothing Gemini TTS voice. Allowed values:
            ``"Aoede"`` (warm/melodic), ``"Kore"`` (calm/grounded),
            ``"Leda"`` (soft/gentle), ``"Zephyr"`` (light/airy),
            ``"Enceladus"`` (deep/mellow).
        style: Expressive delivery instructions passed via ``types.SpeechMetadata``.

    Returns:
        Strict JSON dict matching ``AudioArtifactResult`` on success (containing
        ``filename``, ``version``, ``mime_type``, ``bytes_size``, and ``voice_name``),
        or ``ToolErrorResponse`` with actionable ``recovery_steps`` on failure.
    """
    selected_voice = (
        voice_name
        or str(tool_context.state.get("preferred_voice", "")).strip()
        or DEFAULT_VOICE
    )
    try:
        validated = NarrationInput(
            script=script.strip(),
            title=title.strip() or "sleep_narration",
            voice_name=selected_voice,  # type: ignore[arg-type]
            style=style.strip() or "soft, slow, warm bedtime narration",
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_NARRATION_INPUT",
            message=f"Narration parameters failed schema validation: {exc.errors()[0]['msg']}",
            recovery_steps=[
                f"Ensure script is 10-3500 chars and voice_name is one of: {', '.join(SOOTHING_VOICES)}.",
                "Retry synthesize_sleep_narration_audio with valid arguments.",
            ],
            fallback_tool="create_guided_breathing_audio_cues",
        ).model_dump()

    tts_model = get_model_routing().tts
    try:
        client = _create_genai_client()
        response = client.models.generate_content(
            model=tts_model,
            contents=[
                types.Content(
                    role="user",
                    parts=[
                        types.Part(
                            text=validated.script,
                            speech_metadata=types.SpeechMetadata(style=validated.style),
                        )
                    ],
                )
            ],
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(
                            voice_name=validated.voice_name
                        )
                    )
                ),
            ),
        )
        raw_audio, raw_mime = _extract_audio_part(response)
        audio_bytes, mime_type, ext = ensure_playable_audio(raw_audio, raw_mime)
    except Exception as exc:  # noqa: BLE001
        return ToolErrorResponse(
            error_code="TTS_SYNTHESIS_FAILED",
            message=f"Gemini TTS synthesis via '{tts_model}' failed: {exc}",
            recovery_steps=[
                "Calmly provide the soothing written script directly so the user is still helped.",
                "Offer to run create_guided_breathing_audio_cues as an instant local audio cue alternative.",
                "Remind the developer to verify ADC/GOOGLE_CLOUD_PROJECT or Secret Manager GEMINI_API_KEY.",
            ],
            fallback_tool="create_guided_breathing_audio_cues",
        ).model_dump()

    filename = f"{slugify_filename(validated.title, fallback='sleep_narration')}{ext}"
    artifact = types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)
    version = await tool_context.save_artifact(filename=filename, artifact=artifact)

    history = list(tool_context.state.get("generated_audio", []))
    history.append(
        {
            "filename": filename,
            "version": version,
            "kind": "tts_narration",
            "voice_name": validated.voice_name,
            "mime_type": mime_type,
            "bytes_size": len(audio_bytes),
        }
    )
    tool_context.state["generated_audio"] = history

    return AudioArtifactResult(
        status="success",
        filename=filename,
        version=version,
        mime_type=mime_type,
        bytes_size=len(audio_bytes),
        voice_name=validated.voice_name,
        model_used=tts_model,
        message=(
            f"Saved narrated audio as artifact '{filename}' (v{version}) using voice "
            f"'{validated.voice_name}'. Open the Artifacts tab in ADK Web UI to play it."
        ),
    ).model_dump()
