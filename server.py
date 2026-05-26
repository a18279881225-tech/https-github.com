from __future__ import annotations

import base64
import json
import math
import os
import statistics
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import parselmouth
import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel


LONG_PAUSE_THRESHOLD_SECONDS = 0.8


class MediaPayload(BaseModel):
    url: str
    fileName: str = "student-audio.m4a"
    fileType: str | None = None


class AnalyzePayload(BaseModel):
    media: MediaPayload
    transcript: str = ""
    assignment: dict[str, Any] | None = None


app = FastAPI(title="Praat Speaking Homework API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["POST", "GET", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "praat-api"}


@app.post("/analyze")
def analyze(payload: AnalyzePayload) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        source_path = download_media(payload.media.url, payload.media.fileName, tmpdir)
        wav_path = tmpdir / "analysis.wav"
        convert_to_wav(source_path, wav_path)
        return analyze_wav(wav_path, payload.media.fileName, payload.transcript)


def download_media(url: str, file_name: str, tmpdir: Path) -> Path:
    suffix = Path(file_name or "student-audio.m4a").suffix or ".m4a"
    target = tmpdir / f"source{suffix}"

    if url.startswith("data:"):
        try:
            _, base64_payload = url.split(",", 1)
            target.write_bytes(base64.b64decode(base64_payload))
            return target
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid data URL: {exc}") from exc

    response = requests.get(url, timeout=60)
    if response.status_code >= 400:
        raise HTTPException(status_code=400, detail=f"Cannot fetch media: HTTP {response.status_code}")
    target.write_bytes(response.content)
    return target


def convert_to_wav(source: Path, target: Path) -> None:
    command = [
        "ffmpeg",
        "-y",
        "-i",
        str(source),
        "-ac",
        "1",
        "-ar",
        "16000",
        "-sample_fmt",
        "s16",
        str(target),
    ]
    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode != 0:
        raise HTTPException(
            status_code=400,
            detail=f"ffmpeg conversion failed: {completed.stderr[-800:] or completed.stdout[-800:]}",
        )


def analyze_wav(wav_path: Path, original_file_name: str, transcript: str) -> dict[str, Any]:
    sound = parselmouth.Sound(str(wav_path))
    duration = float(sound.get_total_duration())
    pitch = pitch_values(sound)
    pauses = detect_long_pauses(sound)
    pitch_mean = statistics.mean(pitch) if pitch else None
    pitch_min = min(pitch) if pitch else None
    pitch_max = max(pitch) if pitch else None
    char_count = chinese_char_count(transcript)
    speech_rate = char_count / duration * 60 if duration > 0 and char_count else None

    return {
        "fileName": original_file_name,
        "transcript": transcript,
        "durationSeconds": safe_float(duration),
        "chineseCharCount": char_count,
        "speechRateCharsPerMinute": safe_float(speech_rate),
        "pitchHz": {
            "mean": safe_float(pitch_mean),
            "min": safe_float(pitch_min),
            "max": safe_float(pitch_max),
            "range": safe_float(pitch_max - pitch_min) if pitch_min and pitch_max else None,
        },
        "longPauses": pauses,
        "detectedIssueHints": build_issue_hints(transcript, duration, pitch_min, pitch_max, pauses),
        "analysisSource": "Praat/Parselmouth online acoustic analysis",
    }


def pitch_values(sound: Any) -> list[float]:
    pitch = sound.to_pitch(time_step=0.01, pitch_floor=75, pitch_ceiling=500)
    values: list[float] = []
    for frame_index in range(1, pitch.get_number_of_frames() + 1):
        value = pitch.get_value_in_frame(frame_index)
        if value and math.isfinite(value) and value > 0:
            values.append(float(value))
    return values


def detect_long_pauses(sound: Any) -> list[dict[str, float]]:
    intensity = sound.to_intensity(time_step=0.02)
    values: list[tuple[float, float]] = []
    for frame_index in range(1, intensity.get_number_of_frames() + 1):
        time = intensity.get_time_from_frame_number(frame_index)
        value = intensity.get_value(frame_index)
        if value and math.isfinite(value):
            values.append((float(time), float(value)))

    if not values:
        return []

    threshold = statistics.median(value for _, value in values) - 18
    pauses: list[dict[str, float]] = []
    pause_start: float | None = None

    for time, value in values:
        is_silent = value < threshold
        if is_silent and pause_start is None:
            pause_start = time
        if not is_silent and pause_start is not None:
            duration = time - pause_start
            if duration >= LONG_PAUSE_THRESHOLD_SECONDS:
                pauses.append({"start": round(pause_start, 2), "end": round(time, 2), "duration": round(duration, 2)})
            pause_start = None

    return pauses


def chinese_char_count(text: str) -> int:
    return sum(1 for char in text if "\u4e00" <= char <= "\u9fff")


def safe_float(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), 2)


def build_issue_hints(
    transcript: str,
    duration: float,
    pitch_min: float | None,
    pitch_max: float | None,
    pauses: list[dict[str, float]],
) -> list[dict[str, str]]:
    hints: list[dict[str, str]] = []
    char_count = chinese_char_count(transcript)
    chars_per_minute = char_count / duration * 60 if duration > 0 and char_count else None
    pitch_range = pitch_max - pitch_min if pitch_min and pitch_max else None

    if chars_per_minute and chars_per_minute > 210:
        hints.append({
            "type": "speed",
            "label": "语速问题 Speed",
            "target": "整体语速",
            "issue": "语速偏快，初级学习者容易因此声调不够清楚。",
            "suggestion": "每句话之间稍微停一下，重点词可以慢半拍。",
        })
    elif chars_per_minute and chars_per_minute < 70:
        hints.append({
            "type": "speed",
            "label": "语速问题 Speed",
            "target": "整体语速",
            "issue": "语速偏慢，句子连接不够自然。",
            "suggestion": "先分句练习，再把短句连起来说。",
        })

    if pitch_range and pitch_range < 45:
        hints.append({
            "type": "tone",
            "label": "声调问题 Tones",
            "target": "整体声调起伏",
            "issue": "音高变化比较小，二声、三声、四声可能不够明显。",
            "suggestion": "练习时把二声往上扬、四声往下降，说得夸张一点。",
        })

    if pauses:
        hints.append({
            "type": "pauses",
            "label": "停顿问题 Pauses",
            "target": "长停顿",
            "issue": f"检测到 {len(pauses)} 处较长停顿，可能影响流利度。",
            "suggestion": "先把句子分成短语块练习，再连续说一遍。",
        })

    return hints[:3]
