"""Windows' built-in speech (System.Speech), driven through PowerShell. No downloads, no keys.

``WindowsSapiTTS`` speaks with the installed SAPI voices (for example Microsoft David or Zira).
``WindowsSpeechSTT`` transcribes with the installed desktop recognizer (en-US ships with
Windows) using the dictation grammar. Recognition accuracy is lower than Whisper's; speak
clearly, with the microphone close. Both need Windows and ``powershell.exe``.

The script is passed with ``-EncodedCommand`` and the data through environment variables and
temp files, so no candidate text is ever interpolated into a command line.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import tempfile
import wave
from collections.abc import AsyncIterator
from pathlib import Path

import numpy as np

from interview_agent.providers.base import STTEvent, STTProvider, STTWord, TTSProvider

SPEECH_ASSEMBLY = "$ProgressPreference = 'SilentlyContinue'; Add-Type -AssemblyName System.Speech"
TTS_SAMPLE_RATE = 24_000
STT_SAMPLE_RATE = 16_000
CHUNK_FRAMES = 4_800  # 200 ms at 24 kHz

TTS_SCRIPT = f"""
$ErrorActionPreference = 'Stop'
{SPEECH_ASSEMBLY}
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
if ($env:SAPI_VOICE) {{ $s.SelectVoice($env:SAPI_VOICE) }}
if ($env:SAPI_RATE) {{ $s.Rate = [int]$env:SAPI_RATE }}
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(
  {TTS_SAMPLE_RATE},
  [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
  [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($env:SAPI_OUT, $fmt)
$s.Speak([System.IO.File]::ReadAllText($env:SAPI_IN, [System.Text.Encoding]::UTF8))
$s.Dispose()
"""

STT_SCRIPT = f"""
$ErrorActionPreference = 'Stop'
{SPEECH_ASSEMBLY}
$culture = New-Object System.Globalization.CultureInfo($env:SAPI_CULTURE)
$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine($culture)
$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$r.SetInputToWaveFile($env:SAPI_WAV)
$texts = @(); $conf = @()
for ($i = 0; $i -lt 60; $i++) {{
  # past the end of the wave file Recognize() returns null or throws "no audio input"
  try {{ $res = $r.Recognize() }} catch {{ break }}
  if ($null -eq $res) {{ break }}
  $texts += $res.Text; $conf += $res.Confidence
}}
$r.Dispose()
$avg = $null
if ($conf.Count -gt 0) {{ $avg = ($conf | Measure-Object -Average).Average }}
@{{ text = ($texts -join ' '); confidence = $avg }} | ConvertTo-Json -Compress
"""


def _encoded(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


async def _powershell(script: str, env: dict[str, str]) -> str:
    if sys.platform != "win32":
        raise RuntimeError("Windows speech providers only run on Windows")
    proc = await asyncio.create_subprocess_exec(
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-EncodedCommand",
        _encoded(script),
        env={**os.environ, **env},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    if proc.returncode != 0:
        detail = err.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(f"powershell speech failed: {detail[0] if detail else proc.returncode}")
    return out.decode("utf-8", "replace")


class WindowsSapiTTS(TTSProvider):
    name = "windows_sapi"
    sample_rate = TTS_SAMPLE_RATE

    def __init__(self, *, voice: str | None = None, rate: int | None = None) -> None:
        self._voice = voice or os.environ.get("SAPI_VOICE", "")
        self._rate = str(rate) if rate is not None else os.environ.get("SAPI_RATE", "")

    async def synthesize(
        self, text: str, *, voice: str | None = None, language: str = "en"
    ) -> AsyncIterator[bytes]:
        if not text.strip():
            return
        with tempfile.TemporaryDirectory(prefix="sapi-") as tmp:
            src, out = Path(tmp) / "in.txt", Path(tmp) / "out.wav"
            src.write_text(text, encoding="utf-8")
            await _powershell(
                TTS_SCRIPT,
                {
                    "SAPI_IN": str(src),
                    "SAPI_OUT": str(out),
                    "SAPI_VOICE": voice or self._voice,
                    "SAPI_RATE": self._rate,
                },
            )
            with wave.open(str(out), "rb") as wav:
                frames = wav.readframes(wav.getnframes())
            step = CHUNK_FRAMES * 2
            for i in range(0, len(frames), step):
                yield frames[i : i + step]


def _resample(pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    if src_rate == dst_rate or len(pcm) < 2:
        return pcm
    samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float64)
    duration = samples.size / src_rate
    n_out = max(1, round(duration * dst_rate))
    src_t = np.linspace(0.0, duration, samples.size, endpoint=False)
    dst_t = np.linspace(0.0, duration, n_out, endpoint=False)
    out = np.interp(dst_t, src_t, samples)
    return np.clip(np.round(out), -32768, 32767).astype("<i2").tobytes()


class WindowsSpeechSTT(STTProvider):
    name = "windows_speech"
    utterance_mode = True  # one VAD-cut utterance per call, see WhisperLocalSTT

    def __init__(self, *, culture: str | None = None) -> None:
        self._culture = culture or os.environ.get("SAPI_CULTURE", "en-US")

    async def stream(
        self, audio: AsyncIterator[bytes], *, sample_rate: int, language: str
    ) -> AsyncIterator[STTEvent]:
        buffer = bytearray()
        async for chunk in audio:
            buffer.extend(chunk)
        if len(buffer) < 2:
            return
        pcm = _resample(bytes(buffer), sample_rate, STT_SAMPLE_RATE)
        duration_ms = int(len(pcm) / 2 / STT_SAMPLE_RATE * 1000)
        with tempfile.TemporaryDirectory(prefix="sapi-") as tmp:
            wav_path = Path(tmp) / "in.wav"
            with wave.open(str(wav_path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(STT_SAMPLE_RATE)
                wav.writeframes(pcm)
            raw = await _powershell(
                STT_SCRIPT, {"SAPI_WAV": str(wav_path), "SAPI_CULTURE": self._culture}
            )
        try:
            data = json.loads(raw.strip() or "{}")
        except json.JSONDecodeError:
            return
        text = str(data.get("text") or "").strip()
        if not text:
            return
        confidence = data.get("confidence")
        words = [
            STTWord(word=w, start_ms=0, end_ms=duration_ms, confidence=confidence)
            for w in text.split()
        ]
        yield STTEvent(
            text=text,
            is_final=True,
            start_ms=0,
            end_ms=duration_ms,
            confidence=float(confidence) if confidence is not None else None,
            words=words,
            language=language,
        )
