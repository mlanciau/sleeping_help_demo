"""ADK tool for deterministic soothing breathing-pacer audio cues."""

from __future__ import annotations

from google.adk.tools import ToolContext
from google.genai import types
from pydantic import ValidationError

from ..audio_utils import (
    BREATHING_PATTERNS,
    build_all_night_loop_player_html,
    stitch_wav_chapters,
    synthesize_breathing_cue_wav,
)
from ..schemas import AudioArtifactResult, BreathingCueInput, ToolErrorResponse


async def create_guided_breathing_audio_cues(
    tool_context: ToolContext,
    pattern: str = "4-7-8",
    cycles: int = 3,
    loop_all_night: bool = True,
) -> dict:
    """Synthesize a gentle harmonic breathing-pacer audio track and save it as an ADK WAV artifact.

    Generates smooth rising warm tones for inhale, a steady soft pad for hold, and
    a descending release tone for exhale so the user can dim the screen, close their
    eyes, and follow the rhythm by ear. Works deterministically with no external APIs.

    Args:
        tool_context: ADK runtime tool context injected automatically.
        pattern: Breathing rhythm preset. Allowed values:
            ``"4-7-8"`` (4s inhale, 7s hold, 8s exhale — deep wind-down),
            ``"box"`` (4-4-4-4 — steadying racing thoughts),
            ``"4-6"`` (4s inhale, 6s exhale — gentle beginner pace).
        cycles: Number of full breath cycles to synthesize (integer from 1 to 8).
        loop_all_night: If True, crossfades smoothly and saves a dark-mode looping HTML player artifact.

    Returns:
        Strict JSON dict matching ``AudioArtifactResult`` on success, or
        ``ToolErrorResponse`` with ``recovery_steps`` if validation fails.
    """
    try:
        validated = BreathingCueInput(
            pattern=pattern.strip().lower(),  # type: ignore[arg-type]
            cycles=cycles,
            loop_all_night=loop_all_night,
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_BREATHING_PARAMETERS",
            message=f"Invalid breathing parameters: {exc.errors()[0]['msg']}",
            recovery_steps=[
                f"Pick pattern from: {', '.join(sorted(BREATHING_PATTERNS))}.",
                "Pick cycles between 1 and 8, then retry create_guided_breathing_audio_cues.",
            ],
        ).model_dump()

    wav_bytes, duration_seconds = synthesize_breathing_cue_wav(
        pattern=validated.pattern,
        cycles=validated.cycles,
    )
    if validated.loop_all_night:
        wav_bytes, duration_seconds = stitch_wav_chapters(
            [wav_bytes], pause_seconds=0.0, seamless_loop=True, loop_repeats=1
        )
    filename = f"breathing_{validated.pattern.replace('-', '_')}_{validated.cycles}x.wav"
    artifact = types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav")
    version = await tool_context.save_artifact(filename=filename, artifact=artifact)

    loop_player_filename: str | None = None
    if validated.loop_all_night:
        player_html = build_all_night_loop_player_html(
            title=f"{validated.pattern} Guided Breathing Cues",
            track_label="Guided Breathing Audio",
            audio_bytes=wav_bytes,
            mime_type="audio/wav",
            target_duration_minutes=60,
            loop_all_night=True,
        )
        loop_player_filename = (
            f"breathing_{validated.pattern.replace('-', '_')}_{validated.cycles}x_night_loop_player.html"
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
            "kind": "breathing_cue",
            "pattern": validated.pattern,
            "cycles": validated.cycles,
            "loop_all_night": validated.loop_all_night,
            "duration_seconds": round(duration_seconds, 1),
        }
    )
    tool_context.state["generated_audio"] = history

    phases_desc = " -> ".join(
        f"{name} {int(sec)}s" for name, sec in BREATHING_PATTERNS[validated.pattern]
    )
    return AudioArtifactResult(
        status="success",
        filename=filename,
        version=version,
        loop_player_filename=loop_player_filename,
        mime_type="audio/wav",
        bytes_size=len(wav_bytes),
        duration_seconds=round(duration_seconds, 1),
        loop_all_night=validated.loop_all_night,
        model_used="local-harmonic-synth",
        pattern_or_preset=f"{validated.pattern} ({phases_desc})",
        message=(
            f"Saved {round(duration_seconds, 1)}s {validated.pattern} breathing cue track "
            f"as artifact '{filename}' (v{version})"
            + (
                f" with overnight loop player '{loop_player_filename}'."
                if loop_player_filename
                else "."
            )
        ),
    ).model_dump()
