"""Unit tests for pure-Python audio encoding, chapter stitching, and all-night looping."""

from __future__ import annotations

import io
import wave

import pytest

from sleep_helper.audio_utils import (
    build_all_night_loop_player_html,
    ensure_playable_audio,
    pcm16_to_wav,
    slugify_filename,
    stitch_wav_chapters,
    synthesize_ambient_soundscape_wav,
    synthesize_breathing_cue_wav,
)


def _read_wav_info(wav_bytes: bytes) -> tuple[int, int, int, int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        return wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()


def test_slugify_filename():
    assert slugify_filename("3am Calm Story!") == "3am_calm_story"
    assert slugify_filename("   ", fallback="default_clip") == "default_clip"


def test_ensure_playable_audio_wraps_raw_pcm():
    raw_pcm = b"\x00\x01" * 2400
    wav_bytes, mime_type, ext = ensure_playable_audio(
        raw_pcm, mime_type="audio/L16;codec=pcm;rate=24000"
    )
    assert mime_type == "audio/wav"
    assert ext == ".wav"
    assert wav_bytes[:4] == b"RIFF"
    assert _read_wav_info(wav_bytes) == (1, 2, 24000, 2400)


def test_ensure_playable_audio_preserves_existing_wav_and_mp3():
    existing_wav = pcm16_to_wav(b"\x00\x00" * 100, sample_rate=16000)
    out_bytes, mime_type, ext = ensure_playable_audio(existing_wav, mime_type="audio/wav")
    assert out_bytes == existing_wav
    assert (mime_type, ext) == ("audio/wav", ".wav")

    fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 32
    mp3_bytes, mp3_mime, mp3_ext = ensure_playable_audio(fake_mp3, mime_type="audio/mpeg")
    assert mp3_bytes == fake_mp3
    assert (mp3_mime, mp3_ext) == ("audio/mpeg", ".mp3")


def test_stitch_wav_chapters_with_seamless_loop_and_repeats():
    ch1 = pcm16_to_wav(b"\x20\x00" * 8000, sample_rate=8000)  # 1.0s
    ch2 = pcm16_to_wav(b"\x10\x00" * 8000, sample_rate=8000)  # 1.0s
    stitched, duration = stitch_wav_chapters(
        [ch1, ch2], pause_seconds=0.5, seamless_loop=True, loop_repeats=2
    )
    assert stitched[:4] == b"RIFF"
    channels, sampwidth, rate, frames = _read_wav_info(stitched)
    assert (channels, sampwidth, rate) == (1, 2, 8000)
    assert frames > 24000
    assert duration > 3.0


def test_build_all_night_loop_player_html_embeds_audio_and_loop_controls():
    wav_bytes = pcm16_to_wav(b"\x00\x01" * 800, sample_rate=8000)
    html_bytes = build_all_night_loop_player_html(
        title="Mandarin Chinese Bedtime Class",
        track_label="1-Hour Custom Vocal Sleep Class",
        audio_bytes=wav_bytes,
        mime_type="audio/wav",
        target_duration_minutes=60,
        loop_all_night=True,
        chapter_titles=["Greetings (Ni Hao)", "Numbers 1 to 5"],
    )
    html_text = html_bytes.decode("utf-8")
    assert "<audio id=\"sleep-audio\" controls loop" in html_text
    assert "data:audio/wav;base64," in html_text
    assert "Mandarin Chinese Bedtime Class" in html_text
    assert "Greetings (Ni Hao)" in html_text
    assert "Loop all night" in html_text


@pytest.mark.parametrize(
    ("pattern", "expected_cycle_sec"),
    [("4-7-8", 19.0), ("box", 16.0), ("4-6", 10.0)],
)
def test_synthesize_breathing_cue_wav(pattern: str, expected_cycle_sec: float):
    wav_bytes, duration = synthesize_breathing_cue_wav(
        pattern=pattern, cycles=1, sample_rate=8000
    )
    assert pytest.approx(duration, abs=0.05) == expected_cycle_sec
    channels, sampwidth, rate, frames = _read_wav_info(wav_bytes)
    assert (channels, sampwidth, rate) == (1, 2, 8000)
    assert frames == int(expected_cycle_sec * 8000)


@pytest.mark.parametrize("preset", ["brown_noise", "ocean_waves", "warm_hum"])
def test_synthesize_ambient_soundscape_wav(preset: str):
    wav_bytes, duration = synthesize_ambient_soundscape_wav(
        preset=preset, duration_seconds=5, sample_rate=8000
    )
    assert pytest.approx(duration, abs=0.05) == 5.0
    channels, sampwidth, rate, frames = _read_wav_info(wav_bytes)
    assert (channels, sampwidth, rate, frames) == (1, 2, 8000, 40000)
