"""Pure-Python audio helpers for WAV encoding, chapter stitching, and all-night looping."""

from __future__ import annotations

import base64
import html
import io
import math
import random
import re
import struct
import wave

from .config import DEFAULT_SAMPLE_RATE

BREATHING_PATTERNS: dict[str, list[tuple[str, float]]] = {
    "4-7-8": [("inhale", 4.0), ("hold", 7.0), ("exhale", 8.0)],
    "box": [("inhale", 4.0), ("hold", 4.0), ("exhale", 4.0), ("rest", 4.0)],
    "4-6": [("inhale", 4.0), ("exhale", 6.0)],
}


def slugify_filename(name: str, fallback: str = "sleep_audio") -> str:
    """Sanitize a user/agent-supplied label into a safe lowercase filename stem."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip().lower()).strip("_")
    return (cleaned or fallback)[:48]


def _parse_pcm_rate(mime_type: str | None, default_rate: int = DEFAULT_SAMPLE_RATE) -> int:
    """Extract sample rate from MIME strings like 'audio/L16;codec=pcm;rate=24000'."""
    if not mime_type:
        return default_rate
    match = re.search(r"rate=(\d+)", mime_type)
    if match:
        rate = int(match.group(1))
        if 8000 <= rate <= 96000:
            return rate
    return default_rate


def pcm16_to_wav(
    pcm_bytes: bytes,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    channels: int = 1,
) -> bytes:
    """Wrap raw signed 16-bit little-endian PCM bytes in a standard RIFF WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)  # 16-bit PCM
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def ensure_playable_audio(
    audio_bytes: bytes,
    mime_type: str | None = None,
    default_sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> tuple[bytes, str, str]:
    """Normalize model audio bytes into a browser-playable container.

    Returns:
        Tuple of ``(normalized_bytes, mime_type, file_extension)``.
    """
    if not audio_bytes:
        raise ValueError("Received empty audio bytes.")

    if len(audio_bytes) >= 12 and audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE":
        return audio_bytes, "audio/wav", ".wav"

    if (
        (mime_type and ("mpeg" in mime_type.lower() or "mp3" in mime_type.lower()))
        or audio_bytes[:3] == b"ID3"
        or (len(audio_bytes) >= 2 and audio_bytes[0] == 0xFF and (audio_bytes[1] & 0xE0) == 0xE0)
    ):
        return audio_bytes, "audio/mpeg", ".mp3"

    if audio_bytes[:4] == b"OggS":
        return audio_bytes, "audio/ogg", ".ogg"

    sample_rate = _parse_pcm_rate(mime_type, default_rate=default_sample_rate)
    if len(audio_bytes) % 2 == 1:
        audio_bytes = audio_bytes[:-1]
    wav_bytes = pcm16_to_wav(audio_bytes, sample_rate=sample_rate, channels=1)
    return wav_bytes, "audio/wav", ".wav"


def _decode_wav_mono_samples(wav_bytes: bytes) -> tuple[list[int], int]:
    """Decode a 16-bit WAV payload into mono signed 16-bit integer samples + sample rate."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        raw_frames = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit WAV audio, got {sampwidth * 8}-bit.")
    total_samples = len(raw_frames) // 2
    samples = list(struct.unpack(f"<{total_samples}h", raw_frames))
    if channels == 2:
        samples = [(samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples) - 1, 2)]
    elif channels > 2:
        samples = samples[::channels]
    return samples, sample_rate


def _resample_linear(samples: list[int], src_rate: int, dst_rate: int) -> list[int]:
    """Lightweight pure-Python linear resampler for mismatched chapter sample rates."""
    if src_rate == dst_rate or not samples:
        return samples
    out_len = max(1, int(round(len(samples) * dst_rate / src_rate)))
    ratio = (len(samples) - 1) / max(1, out_len - 1)
    result: list[int] = []
    for i in range(out_len):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        s0 = samples[idx]
        s1 = samples[min(idx + 1, len(samples) - 1)]
        result.append(int(s0 + (s1 - s0) * frac))
    return result


def stitch_wav_chapters(
    wav_segments: list[bytes],
    *,
    pause_seconds: float = 1.8,
    seamless_loop: bool = True,
    loop_repeats: int = 1,
) -> tuple[bytes, float]:
    """Stitch multiple chapter WAV blobs into one continuous sleep broadcast WAV.

    Inserts calm silence pauses between chapters and optionally applies a smooth
    head-to-tail cosine crossfade so continuous all-night looping produces zero clicks.

    Returns:
        Tuple of ``(stitched_wav_bytes, total_duration_seconds)``.
    """
    if not wav_segments:
        raise ValueError("wav_segments must contain at least one WAV byte payload.")
    repeats = max(1, min(int(loop_repeats), 6))

    decoded_first, target_rate = _decode_wav_mono_samples(wav_segments[0])
    combined: list[int] = list(decoded_first)
    pause_frames = [0] * max(0, int(pause_seconds * target_rate))

    for seg in wav_segments[1:]:
        seg_samples, seg_rate = _decode_wav_mono_samples(seg)
        if seg_rate != target_rate:
            seg_samples = _resample_linear(seg_samples, seg_rate, target_rate)
        combined.extend(pause_frames)
        combined.extend(seg_samples)

    if seamless_loop and len(combined) > 64:
        # Add a gentle breath pause at loop boundary and crossfade tail into head.
        tail_pause = [0] * min(int(1.2 * target_rate), len(combined) // 4)
        combined.extend(tail_pause)
        xfade = min(int(0.4 * target_rate), len(combined) // 6)
        if xfade >= 8:
            head = combined[:xfade]
            tail = combined[-xfade:]
            blended = []
            for i in range(xfade):
                w = 0.5 - 0.5 * math.cos(math.pi * i / max(1, xfade - 1))
                val = int(tail[i] * (1.0 - w) + head[i] * w)
                blended.append(max(-32767, min(32767, val)))
            combined = blended + combined[xfade:-xfade]

    if repeats > 1:
        combined = combined * repeats

    pcm_bytes = struct.pack(f"<{len(combined)}h", *combined)
    wav_bytes = pcm16_to_wav(pcm_bytes, sample_rate=target_rate, channels=1)
    return wav_bytes, len(combined) / target_rate


def build_all_night_loop_player_html(
    *,
    title: str,
    track_label: str,
    audio_bytes: bytes,
    mime_type: str = "audio/wav",
    target_duration_minutes: int = 60,
    loop_all_night: bool = True,
    chapter_titles: list[str] | None = None,
) -> bytes:
    """Build a self-contained dim night-mode HTML5 player that loops audio all night.

    Includes native HTML5 ``<audio controls loop>``, a live loop counter, and an
    optional gentle 30-second fade-out sleep timer so users can play it overnight
    without bright screen glare or external network dependencies.
    """
    b64_audio = base64.b64encode(audio_bytes).decode("ascii")
    safe_title = html.escape(title)
    safe_track = html.escape(track_label)
    loop_attr = "loop" if loop_all_night else ""
    checked_attr = "checked" if loop_all_night else ""

    chapter_items = ""
    if chapter_titles:
        li_tags = "".join(
            f"<li><span>{idx:02d}</span> {html.escape(ch)}</li>"
            for idx, ch in enumerate(chapter_titles, start=1)
        )
        chapter_items = f"""
        <section class="chapters">
          <h2>Broadcast Chapters (~{int(target_duration_minutes)} min program)</h2>
          <ol>{li_tags}</ol>
        </section>
        """

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_title} — Night Loop Player</title>
  <style>
    :root {{
      color-scheme: dark;
      --bg: #070a12;
      --card: #0e1422;
      --border: #1c263b;
      --text: #b7c5dc;
      --muted: #6e7f9c;
      --accent: #7aa2f7;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      padding: 24px;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    main {{
      width: 100%;
      max-width: 560px;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 18px;
      padding: 28px;
    }}
    .badge {{
      display: inline-block;
      font-size: 12px;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      color: var(--accent);
      margin-bottom: 8px;
    }}
    h1 {{ font-size: 22px; font-weight: 500; margin: 0 0 8px; color: #d5e0f2; }}
    p.sub {{ margin: 0 0 20px; font-size: 14px; color: var(--muted); line-height: 1.5; }}
    audio {{ width: 100%; margin: 12px 0 20px; filter: brightness(0.85); }}
    .controls {{
      display: flex;
      flex-wrap: wrap;
      gap: 14px;
      align-items: center;
      justify-content: space-between;
      padding: 14px 16px;
      border-radius: 12px;
      background: #090d17;
      border: 1px solid var(--border);
      font-size: 14px;
    }}
    label {{ display: flex; align-items: center; gap: 8px; cursor: pointer; }}
    select {{
      background: #111829;
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 6px 10px;
    }}
    .status {{ margin-top: 14px; font-size: 13px; color: var(--muted); }}
    .chapters {{ margin-top: 22px; border-top: 1px solid var(--border); padding-top: 16px; }}
    .chapters h2 {{ font-size: 13px; text-transform: uppercase; color: var(--muted); margin: 0 0 10px; }}
    .chapters ol {{ list-style: none; padding: 0; margin: 0; display: grid; gap: 6px; font-size: 13px; }}
    .chapters li span {{ color: var(--accent); margin-right: 8px; font-variant-numeric: tabular-nums; }}
  </style>
</head>
<body>
  <main>
    <div class="badge">{safe_track}</div>
    <h1>{safe_title}</h1>
    <p class="sub">Dim your screen, press play, and let this gentle audio loop continuously through the night.</p>

    <audio id="sleep-audio" controls {loop_attr} preload="auto">
      <source src="data:{mime_type};base64,{b64_audio}" type="{mime_type}" />
    </audio>

    <div class="controls">
      <label>
        <input id="loop-toggle" type="checkbox" {checked_attr} />
        Loop all night
      </label>
      <label>
        Sleep timer:
        <select id="sleep-timer">
          <option value="0" selected>All night (&infin;)</option>
          <option value="60">60 minutes</option>
          <option value="90">90 minutes</option>
          <option value="120">2 hours</option>
          <option value="480">8 hours</option>
        </select>
      </label>
    </div>

    <div class="status" id="status-line">All-night continuous loop ready · Cycle 1</div>
    {chapter_items}
  </main>

  <script>
    const audio = document.getElementById("sleep-audio");
    const loopToggle = document.getElementById("loop-toggle");
    const timerSelect = document.getElementById("sleep-timer");
    const statusLine = document.getElementById("status-line");

    let loopCount = 1;
    let lastTime = 0;
    let stopHandle = null;

    function updateStatus(extra = "") {{
      const mode = audio.loop ? "All-night loop ON" : "Single pass";
      statusLine.textContent = `${{mode}} · Cycle ${{loopCount}}${{extra ? " · " + extra : ""}}`;
    }}

    loopToggle.addEventListener("change", () => {{
      audio.loop = loopToggle.checked;
      updateStatus();
    }});

    audio.addEventListener("timeupdate", () => {{
      if (audio.loop && lastTime > 2 && audio.currentTime < 0.5) {{
        loopCount += 1;
        updateStatus();
      }}
      lastTime = audio.currentTime;
    }});

    timerSelect.addEventListener("change", () => {{
      if (stopHandle) clearTimeout(stopHandle);
      const mins = Number(timerSelect.value);
      if (!mins) {{
        audio.volume = 1.0;
        updateStatus("Running all night");
        return;
      }}
      updateStatus(`Timer set for ${{mins}}m`);
      stopHandle = setTimeout(() => {{
        const fadeStep = setInterval(() => {{
          if (audio.volume > 0.05) {{
            audio.volume = Math.max(0, audio.volume - 0.05);
          }} else {{
            clearInterval(fadeStep);
            audio.pause();
            audio.volume = 1.0;
            updateStatus("Faded out gently — good night");
          }}
        }}, 1500);
      }}, mins * 60 * 1000);
    }});

    updateStatus();
  </script>
</body>
</html>
"""
    return doc.encode("utf-8")


def _float_samples_to_wav(samples: list[float], sample_rate: int) -> bytes:
    """Convert normalized [-1.0, 1.0] mono float samples into a 16-bit WAV payload."""
    clamped = [max(-0.95, min(0.95, s)) for s in samples]
    int_samples = [int(s * 32767) for s in clamped]
    pcm_bytes = struct.pack(f"<{len(int_samples)}h", *int_samples)
    return pcm16_to_wav(pcm_bytes, sample_rate=sample_rate, channels=1)


def synthesize_breathing_cue_wav(
    pattern: str = "4-7-8",
    cycles: int = 3,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> tuple[bytes, float]:
    """Generate a warm, soft breathing-pacer audio cue track as WAV bytes."""
    if pattern not in BREATHING_PATTERNS:
        supported = ", ".join(sorted(BREATHING_PATTERNS))
        raise ValueError(f"Unsupported pattern '{pattern}'. Supported patterns: {supported}")
    if cycles < 1:
        raise ValueError("cycles must be at least 1")

    phases = BREATHING_PATTERNS[pattern]
    samples: list[float] = []
    phase_acc = 0.0
    harmonic_acc = 0.0
    two_pi = 2.0 * math.pi

    for _ in range(cycles):
        for phase_name, duration_sec in phases:
            num_frames = int(duration_sec * sample_rate)
            for i in range(num_frames):
                progress = i / max(1, num_frames - 1)
                edge_env = math.sin(math.pi * progress) ** 0.65

                if phase_name == "inhale":
                    freq = 174.0 + (220.0 - 174.0) * (0.5 - 0.5 * math.cos(math.pi * progress))
                    amp = 0.22 * (0.35 + 0.65 * edge_env)
                elif phase_name == "hold":
                    freq = 220.0
                    amp = 0.14 * (0.55 + 0.45 * edge_env)
                elif phase_name == "exhale":
                    freq = 220.0 - (220.0 - 146.83) * (0.5 - 0.5 * math.cos(math.pi * progress))
                    amp = 0.20 * (0.25 + 0.75 * edge_env)
                else:
                    freq = 146.83
                    amp = 0.08 * (0.4 + 0.6 * edge_env)

                phase_acc += two_pi * freq / sample_rate
                harmonic_acc += two_pi * (freq * 1.5) / sample_rate
                sample = amp * (0.82 * math.sin(phase_acc) + 0.18 * math.sin(harmonic_acc))
                samples.append(sample)

    fade_in = min(int(1.2 * sample_rate), len(samples) // 4)
    for i in range(fade_in):
        samples[i] *= i / max(1, fade_in)
    fade_out = min(int(1.8 * sample_rate), len(samples) // 4)
    for i in range(fade_out):
        samples[-1 - i] *= i / max(1, fade_out)

    total_duration = len(samples) / sample_rate
    return _float_samples_to_wav(samples, sample_rate=sample_rate), total_duration


def synthesize_ambient_soundscape_wav(
    preset: str = "brown_noise",
    duration_seconds: int = 20,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    seed: int = 42,
) -> tuple[bytes, float]:
    """Synthesize a calm local ambient sleep soundscape as WAV bytes."""
    valid_presets = {"brown_noise", "ocean_waves", "warm_hum"}
    if preset not in valid_presets:
        raise ValueError(f"Unsupported preset '{preset}'. Supported: {', '.join(sorted(valid_presets))}")
    if duration_seconds < 3:
        raise ValueError("duration_seconds must be at least 3")

    rng = random.Random(seed)
    num_frames = int(duration_seconds * sample_rate)
    samples: list[float] = [0.0] * num_frames
    two_pi = 2.0 * math.pi

    if preset in {"brown_noise", "ocean_waves"}:
        last = 0.0
        max_abs = 1e-6
        for i in range(num_frames):
            white = rng.uniform(-1.0, 1.0)
            last = (last + 0.025 * white) / 1.025
            val = last
            if preset == "ocean_waves":
                t = i / sample_rate
                swell = 0.45 + 0.55 * (0.5 - 0.5 * math.cos(two_pi * t / 9.0))
                val *= swell
            samples[i] = val
            if abs(val) > max_abs:
                max_abs = abs(val)
        scale = 0.35 / max_abs
        for i in range(num_frames):
            samples[i] *= scale
    else:
        for i in range(num_frames):
            t = i / sample_rate
            slow_lfo = 0.78 + 0.22 * math.sin(two_pi * t / 11.0)
            val = (
                0.55 * math.sin(two_pi * 110.0 * t)
                + 0.28 * math.sin(two_pi * 164.81 * t)
                + 0.17 * math.sin(two_pi * 220.0 * t)
            )
            samples[i] = 0.22 * slow_lfo * val

    fade = min(int(2.0 * sample_rate), num_frames // 3)
    for i in range(fade):
        factor = 0.5 - 0.5 * math.cos(math.pi * i / max(1, fade))
        samples[i] *= factor
        samples[-1 - i] *= factor

    return _float_samples_to_wav(samples, sample_rate=sample_rate), num_frames / sample_rate
