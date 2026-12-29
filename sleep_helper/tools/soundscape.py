"""ADK tool for calming ambient sleep soundscapes (local synth or Lyria AI music)."""

from __future__ import annotations

import base64

from google import genai
from google.adk.tools import ToolContext
from google.genai import types
from pydantic import ValidationError

from ..audio_utils import (
    build_all_night_loop_player_html,
    ensure_playable_audio,
    slugify_filename,
    stitch_wav_chapters,
    synthesize_ambient_soundscape_wav,
)
from ..config import get_model_routing
from ..schemas import AudioArtifactResult, SoundscapeInput, ToolErrorResponse


def _generate_lyria_clip(prompt: str, model: str) -> tuple[bytes, str, str]:
    """Generate a calming 30-second ambient track via Lyria on Gemini platform."""
    client = genai.Client()
    interaction = client.interactions.create(model=model, input=prompt)
    for step in getattr(interaction, "steps", []) or []:
        if getattr(step, "type", None) == "model_output":
            for item in getattr(step, "content", []) or []:
                if getattr(item, "type", None) == "audio" and getattr(item, "data", None):
                    raw_bytes = (
                        base64.b64decode(item.data)
                        if isinstance(item.data, str)
                        else bytes(item.data)
                    )
                    return ensure_playable_audio(raw_bytes, mime_type="audio/mpeg")
    raise ValueError("Lyria interaction response did not contain any audio output.")


async def create_ambient_sleep_soundscape(
    tool_context: ToolContext,
    preset: str = "ocean_waves",
    duration_seconds: int = 25,
    mode: str = "synth",
    music_prompt: str = "",
    loop_all_night: bool = True,
) -> dict:
    """Create a soothing ambient sleep soundscape and save it as a playable ADK audio artifact.

    Supports both instant local synthesis (``mode="synth"``) and AI-composed ambient
    sleep music via Google's Lyria model (``mode="lyria"``), automatically falling back
    to local synthesis if Lyria is unavailable so the user always receives calming audio.

    Args:
        tool_context: ADK runtime tool context injected automatically.
        preset: Ambient sound preset for local synthesis (and Lyria fallback).
            Allowed values: ``"brown_noise"``, ``"ocean_waves"``, ``"warm_hum"``.
        duration_seconds: Clip duration in seconds for ``mode="synth"`` (integer 5 to 90).
        mode: Generation engine. ``"synth"`` (fast deterministic local WAV) or
            ``"lyria"`` (AI-composed 30-second ambient music track via ``lyria-3-clip-preview``).
        music_prompt: Optional descriptive music prompt when ``mode="lyria"`` (max 400 chars).
        loop_all_night: If True, crossfades seamlessly and saves an overnight looping HTML player artifact.

    Returns:
        Strict JSON dict matching ``AudioArtifactResult`` on success/fallback, or
        ``ToolErrorResponse`` with ``recovery_steps`` on invalid input.
    """
    try:
        validated = SoundscapeInput(
            preset=preset.strip().lower(),  # type: ignore[arg-type]
            duration_seconds=duration_seconds,
            mode=mode.strip().lower(),  # type: ignore[arg-type]
            music_prompt=music_prompt.strip(),
            loop_all_night=loop_all_night,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_SOUNDSCAPE_PARAMETERS",
            message=f"Soundscape parameters failed validation: {exc.errors()[0]['msg']}",
            recovery_steps=[
                "Use preset in {'brown_noise', 'ocean_waves', 'warm_hum'}, duration_seconds in 5..90, and mode in {'synth', 'lyria'}.",
                "Retry create_ambient_sleep_soundscape with valid values.",
            ],
        ).model_dump()

    if validated.mode == "lyria":
        lyria_model = get_model_routing().lyria
        prompt = validated.music_prompt or (
            "Ultra-calm slow ambient sleep soundscape with warm soft felt piano, "
            "gentle airy pad, slow tempo, no percussion, peaceful nighttime atmosphere."
        )
        try:
            audio_bytes, mime_type, ext = _generate_lyria_clip(prompt, model=lyria_model)
            filename = f"lyria_{slugify_filename(validated.preset)}{ext}"
            artifact = types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)
            version = await tool_context.save_artifact(filename=filename, artifact=artifact)
            history = list(tool_context.state.get("generated_audio", []))
            history.append(
                {
                    "filename": filename,
                    "version": version,
                    "kind": "lyria_soundscape",
                    "model": lyria_model,
                    "mime_type": mime_type,
                }
            )
            tool_context.state["generated_audio"] = history
            return AudioArtifactResult(
                status="success",
                filename=filename,
                version=version,
                mime_type=mime_type,
                bytes_size=len(audio_bytes),
                model_used=lyria_model,
                pattern_or_preset=validated.preset,
                message=f"Saved AI-composed sleep soundscape as '{filename}' (v{version}).",
            ).model_dump()
        except Exception as exc:  # noqa: BLE001
            wav_bytes, actual_sec = synthesize_ambient_soundscape_wav(
                preset=validated.preset,
                duration_seconds=validated.duration_seconds,
            )
            filename = f"soundscape_{validated.preset}_{validated.duration_seconds}s.wav"
            artifact = types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav")
            version = await tool_context.save_artifact(filename=filename, artifact=artifact)
            return AudioArtifactResult(
                status="fallback_success",
                filename=filename,
                version=version,
                mime_type="audio/wav",
                bytes_size=len(wav_bytes),
                duration_seconds=round(actual_sec, 1),
                model_used="local-ambient-synth-fallback",
                pattern_or_preset=validated.preset,
                message=(
                    f"Lyria was unavailable ({exc}), so I synthesized a {round(actual_sec, 1)}s "
                    f"{validated.preset} soundscape instead and saved it as '{filename}' (v{version})."
                ),
            ).model_dump()

    wav_bytes, actual_sec = synthesize_ambient_soundscape_wav(
        preset=validated.preset,
        duration_seconds=validated.duration_seconds,
    )
    if validated.loop_all_night:
        wav_bytes, actual_sec = stitch_wav_chapters(
            [wav_bytes], pause_seconds=0.0, seamless_loop=True, loop_repeats=1
        )
    filename = f"soundscape_{validated.preset}_{validated.duration_seconds}s.wav"
    artifact = types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav")
    version = await tool_context.save_artifact(filename=filename, artifact=artifact)

    loop_player_filename: str | None = None
    if validated.loop_all_night:
        player_html = build_all_night_loop_player_html(
            title=f"{validated.preset.replace('_', ' ').title()} Sleep Soundscape",
            track_label="Ambient Sleep Soundscape",
            audio_bytes=wav_bytes,
            mime_type="audio/wav",
            target_duration_minutes=60,
            loop_all_night=True,
        )
        loop_player_filename = (
            f"soundscape_{validated.preset}_{validated.duration_seconds}s_night_loop_player.html"
        )
        await tool_context.save_artifact(
            filename=loop_player_filename,
            artifact=types.Part.from_bytes(data=player_html, mime_type="text/html"),
        )

    history = list(tool_context.state.get("generated_audio", []))
    history.append(
        {
            "filename": filename,
            "version": version,
            "loop_player_filename": loop_player_filename,
            "kind": "synth_soundscape",
            "preset": validated.preset,
            "loop_all_night": validated.loop_all_night,
            "duration_seconds": round(actual_sec, 1),
        }
    )
    tool_context.state["generated_audio"] = history

    return AudioArtifactResult(
        status="success",
        filename=filename,
        version=version,
        loop_player_filename=loop_player_filename,
        mime_type="audio/wav",
        bytes_size=len(wav_bytes),
        duration_seconds=round(actual_sec, 1),
        loop_all_night=validated.loop_all_night,
        model_used="local-ambient-synth",
        pattern_or_preset=validated.preset,
        message=(
            f"Saved {round(actual_sec, 1)}s {validated.preset} soundscape "
            f"as artifact '{filename}' (v{version})"
            + (
                f" with overnight loop player '{loop_player_filename}'."
                if loop_player_filename
                else "."
            )
        ),
    ).model_dump()
