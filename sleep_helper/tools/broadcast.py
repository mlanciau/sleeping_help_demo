"""ADK tool for producing multi-chapter ~1h sleep broadcasts with all-night looping."""

from __future__ import annotations

from google.adk.tools import ToolContext
from google.genai import types
from pydantic import ValidationError

from ..audio_utils import (
    build_all_night_loop_player_html,
    ensure_playable_audio,
    slugify_filename,
    stitch_wav_chapters,
)
from ..config import DEFAULT_VOICE, SOOTHING_VOICES, get_model_routing
from ..schemas import BroadcastAudioResult, LoopableBroadcastInput, ToolErrorResponse
from .narration import _create_genai_client, _extract_audio_part

_TRACK_LABELS = {
    "world_news_1h": "1-Hour Calm World News Summary",
    "ai_news_1h": "1-Hour Latest AI News Digest",
    "custom_topic_1h": "1-Hour Custom Vocal Sleep Class",
}


def _render_markdown_script(
    *,
    title: str,
    track: str,
    target_duration_minutes: int,
    loop_all_night: bool,
    chapter_titles: list[str],
    chapter_scripts: list[str],
) -> bytes:
    """Format the full multi-chapter vocal program as a clean Markdown transcript artifact."""
    lines = [
        f"# {title}",
        "",
        f"- **Track:** {_TRACK_LABELS.get(track, track)}",
        f"- **Target Program Length:** ~{target_duration_minutes} minutes",
        f"- **All-Night Loop Mode:** {'Enabled (seamless crossfade + HTML loop player)' if loop_all_night else 'Single pass'}",
        f"- **Chapters Planned:** {len(chapter_scripts)}",
        "",
    ]
    for idx, script in enumerate(chapter_scripts, start=1):
        ch_title = (
            chapter_titles[idx - 1]
            if idx - 1 < len(chapter_titles) and chapter_titles[idx - 1].strip()
            else f"Chapter {idx}"
        )
        lines.extend([f"## Chapter {idx}: {ch_title}", "", script.strip(), ""])
    return "\n".join(lines).encode("utf-8")


async def produce_loopable_sleep_broadcast_audio(
    title: str,
    track: str,
    chapter_scripts: list[str],
    tool_context: ToolContext,
    chapter_titles: list[str] | None = None,
    target_duration_minutes: int = 60,
    chapters_to_synthesize: int = 2,
    loop_all_night: bool = True,
    loop_repeats_in_wav: int = 1,
    voice_name: str = DEFAULT_VOICE,
    style: str = "soft, slow, warm, unhurried late-night radio narration for sleep",
) -> dict:
    """Synthesize a multi-chapter ~1-hour vocal broadcast via Gemini TTS with all-night looping.

    Designed for the three core sleep audio tracks:
    - ``"world_news_1h"``: ~1-hour calm world news summary
    - ``"ai_news_1h"``: ~1-hour latest AI news digest
    - ``"custom_topic_1h"``: ~1-hour voice-only custom topic (e.g., Mandarin Chinese vocal class)

    Synthesizes the requested chapters using ``gemini-3.8-flash-tts`` (132 languages
    supported, including Mandarin Chinese), stitches them with calm inter-chapter pauses
    and a seamless head-to-tail crossfade for glitch-free overnight looping, and saves:
    1. A playable ``.wav`` audio artifact in ADK.
    2. A dark-mode ``_night_loop_player.html`` artifact with native ``<audio controls loop>``
       and sleep-timer fade-out when ``loop_all_night=True``.
    3. A complete ``_1h_script.md`` transcript artifact containing all planned chapters.

    Args:
        title: Calm broadcast title used to name the saved artifacts.
        track: Track identifier: ``"world_news_1h"``, ``"ai_news_1h"``, or ``"custom_topic_1h"``.
        chapter_scripts: Ordered list of spoken chapter scripts (1 to 12 chapters).
        tool_context: ADK runtime tool context injected automatically.
        chapter_titles: Optional matching list of chapter titles for the script & night player.
        target_duration_minutes: Target program duration in minutes (default 60 for ~1h).
        chapters_to_synthesize: Number of chapters to render to WAV immediately (1 to 12;
            defaults to 2 for responsive interactive demos, or set equal to ``len(chapter_scripts)``
            for full-hour audio rendering).
        loop_all_night: If True, crossfades tail into head and saves an overnight looping HTML player.
        loop_repeats_in_wav: Optional physical repeats baked directly into the WAV (1 to 4).
        voice_name: Prebuilt Gemini TTS voice (``"Aoede"``, ``"Kore"``, ``"Leda"``, ``"Zephyr"``, ``"Enceladus"``).
        style: Expressive delivery style passed to ``types.SpeechMetadata``.

    Returns:
        Strict JSON dict matching ``BroadcastAudioResult`` on success, or
        ``ToolErrorResponse`` with actionable ``recovery_steps`` on failure.
    """
    selected_voice = (
        voice_name
        or str(tool_context.state.get("preferred_voice", "")).strip()
        or DEFAULT_VOICE
    )
    cleaned_scripts = [s.strip() for s in (chapter_scripts or []) if s and s.strip()]
    titles_list = [t.strip() for t in (chapter_titles or [])]

    try:
        validated = LoopableBroadcastInput(
            title=title.strip() or "midnight_sleep_broadcast",
            track=track.strip().lower(),  # type: ignore[arg-type]
            chapter_scripts=cleaned_scripts,
            chapter_titles=titles_list,
            target_duration_minutes=target_duration_minutes,
            chapters_to_synthesize=chapters_to_synthesize,
            loop_all_night=loop_all_night,
            loop_repeats_in_wav=loop_repeats_in_wav,
            voice_name=selected_voice,  # type: ignore[arg-type]
            style=style.strip() or "soft, slow, warm late-night narration",
        )
    except ValidationError as exc:
        return ToolErrorResponse(
            error_code="INVALID_BROADCAST_INPUT",
            message=f"Broadcast audio parameters failed validation: {exc.errors()[0]['msg']}",
            recovery_steps=[
                "Provide track in {'world_news_1h', 'ai_news_1h', 'custom_topic_1h'} and 1-12 non-empty chapter_scripts.",
                f"Choose voice_name from: {', '.join(SOOTHING_VOICES)}.",
            ],
            fallback_tool="create_guided_breathing_audio_cues",
        ).model_dump()

    slug = slugify_filename(validated.title, fallback=validated.track)
    script_filename = f"{slug}_1h_script.md"
    script_bytes = _render_markdown_script(
        title=validated.title,
        track=validated.track,
        target_duration_minutes=validated.target_duration_minutes,
        loop_all_night=validated.loop_all_night,
        chapter_titles=validated.chapter_titles,
        chapter_scripts=validated.chapter_scripts,
    )
    script_version = await tool_context.save_artifact(
        filename=script_filename,
        artifact=types.Part.from_bytes(data=script_bytes, mime_type="text/markdown"),
    )

    tts_model = get_model_routing().tts
    synth_count = min(validated.chapters_to_synthesize, len(validated.chapter_scripts))
    chapter_wavs: list[bytes] = []

    try:
        client = _create_genai_client()
        for chapter_text in validated.chapter_scripts[:synth_count]:
            response = client.models.generate_content(
                model=tts_model,
                contents=[
                    types.Content(
                        role="user",
                        parts=[
                            types.Part(
                                text=chapter_text[:3500],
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
            normalized_bytes, norm_mime, _ = ensure_playable_audio(raw_audio, raw_mime)
            if norm_mime != "audio/wav":
                raise ValueError(
                    f"Expected WAV/PCM audio from TTS for chapter stitching, got '{norm_mime}'."
                )
            chapter_wavs.append(normalized_bytes)

        stitched_wav, total_duration = stitch_wav_chapters(
            chapter_wavs,
            pause_seconds=1.8,
            seamless_loop=validated.loop_all_night,
            loop_repeats=validated.loop_repeats_in_wav,
        )
    except Exception as exc:  # noqa: BLE001
        return ToolErrorResponse(
            error_code="BROADCAST_TTS_SYNTHESIS_FAILED",
            message=(
                f"Gemini TTS synthesis via '{tts_model}' failed: {exc}. "
                f"The full multi-chapter script was still saved as '{script_filename}' (v{script_version})."
            ),
            recovery_steps=[
                f"Let the user know their full script was saved in '{script_filename}'.",
                "Offer create_ambient_sleep_soundscape or create_guided_breathing_audio_cues as immediate offline loopable audio.",
                "Verify GOOGLE_GENAI_USE_ENTERPRISE=true + ADC/GOOGLE_CLOUD_PROJECT or GEMINI_API_KEY.",
            ],
            fallback_tool="create_ambient_sleep_soundscape",
        ).model_dump()

    audio_filename = f"{slug}.wav"
    audio_version = await tool_context.save_artifact(
        filename=audio_filename,
        artifact=types.Part.from_bytes(data=stitched_wav, mime_type="audio/wav"),
    )

    loop_player_filename: str | None = None
    loop_player_version: int | None = None
    if validated.loop_all_night:
        player_html = build_all_night_loop_player_html(
            title=validated.title,
            track_label=_TRACK_LABELS.get(validated.track, validated.track),
            audio_bytes=stitched_wav,
            mime_type="audio/wav",
            target_duration_minutes=validated.target_duration_minutes,
            loop_all_night=True,
            chapter_titles=validated.chapter_titles
            or [f"Chapter {i}" for i in range(1, len(validated.chapter_scripts) + 1)],
        )
        loop_player_filename = f"{slug}_night_loop_player.html"
        loop_player_version = await tool_context.save_artifact(
            filename=loop_player_filename,
            artifact=types.Part.from_bytes(data=player_html, mime_type="text/html"),
        )

    history = list(tool_context.state.get("generated_audio", []))
    history.append(
        {
            "filename": audio_filename,
            "version": audio_version,
            "loop_player_filename": loop_player_filename,
            "script_filename": script_filename,
            "kind": validated.track,
            "voice_name": validated.voice_name,
            "loop_all_night": validated.loop_all_night,
            "chapters_synthesized": synth_count,
            "chapters_planned": len(validated.chapter_scripts),
            "duration_seconds": round(total_duration, 1),
        }
    )
    tool_context.state["generated_audio"] = history
    tool_context.state["preferred_track"] = validated.track
    tool_context.state["loop_all_night"] = validated.loop_all_night

    loop_note = (
        f" Open '{loop_player_filename}' for the dim all-night looping player, or play '{audio_filename}' directly in Artifacts."
        if loop_player_filename
        else f" Play '{audio_filename}' directly in the Artifacts tab."
    )
    return BroadcastAudioResult(
        status="success",
        track=validated.track,
        audio_filename=audio_filename,
        audio_version=audio_version,
        loop_player_filename=loop_player_filename,
        loop_player_version=loop_player_version,
        script_filename=script_filename,
        script_version=script_version,
        mime_type="audio/wav",
        bytes_size=len(stitched_wav),
        audio_duration_seconds=round(total_duration, 1),
        target_duration_minutes=validated.target_duration_minutes,
        chapters_planned=len(validated.chapter_scripts),
        chapters_synthesized=synth_count,
        loop_all_night=validated.loop_all_night,
        voice_name=validated.voice_name,
        model_used=tts_model,
        message=(
            f"Saved seamless-loop broadcast audio '{audio_filename}' (v{audio_version}, "
            f"{synth_count}/{len(validated.chapter_scripts)} chapters rendered, "
            f"~{validated.target_duration_minutes}m program) and full script '{script_filename}'."
            f"{loop_note}"
        ),
    ).model_dump()
