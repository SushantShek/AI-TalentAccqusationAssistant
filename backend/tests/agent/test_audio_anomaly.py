from __future__ import annotations

import random
from uuid import uuid4

import numpy as np

from interview_agent.core.models import IntegrityFlagKind
from interview_agent.integrity.audio_anomaly import (
    AudioAnomalyMonitor,
    ReadingCadenceDetector,
    estimate_pitch_hz,
    lip_sync_mismatch,
)

SR = 16_000


def sine(freq: float, seconds: float, *, amp: float = 0.3, phase: float = 0.0) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    return amp * np.sin(2 * np.pi * freq * t + phase)


def pcm16(x: np.ndarray) -> bytes:
    return np.clip(x * 32767, -32768, 32767).astype("<i2").tobytes()


def feed(monitor: AudioAnomalyMonitor, signal: np.ndarray, frame_ms: int = 20):
    flags = []
    step = SR * frame_ms // 1000
    for i in range(0, len(signal) - step + 1, step):
        at_ms = i * 1000 // SR
        flags.extend(monitor.feed(pcm16(signal[i : i + step]), at_ms))
    return flags


def test_pitch_estimate_and_silence():
    est = estimate_pitch_hz(sine(180, 0.04), SR)
    assert est is not None and abs(est - 180) < 6
    assert estimate_pitch_hz(np.zeros(640), SR) is None
    # white noise is unvoiced
    rng = np.random.default_rng(1)
    assert estimate_pitch_hz(rng.normal(0, 0.1, 640), SR) is None


def test_two_alternating_pitches_raise_second_voice():
    blocks = []
    for i in range(20):  # 4 s of alternating 200 ms blocks
        blocks.append(sine(120 if i % 2 == 0 else 230, 0.2))
    signal = np.concatenate(blocks)
    monitor = AudioAnomalyMonitor(interview_id=uuid4(), sample_rate=SR)
    flags = feed(monitor, signal)
    kinds = [f.kind for f in flags]
    assert IntegrityFlagKind.SECOND_VOICE in kinds
    flag = next(f for f in flags if f.kind is IntegrityFlagKind.SECOND_VOICE)
    assert flag.confidence <= 0.7
    assert flag.details["review_only"] is True
    assert flag.details["pitch_low_hz"] < 160 < flag.details["pitch_high_hz"]


def test_single_voice_with_intonation_does_not_flag():
    t = np.arange(int(SR * 5.0)) / SR
    freq = 150 + 25 * np.sin(2 * np.pi * 0.5 * t)  # glides 125..175 Hz
    phase = 2 * np.pi * np.cumsum(freq) / SR
    signal = 0.3 * np.sin(phase)
    monitor = AudioAnomalyMonitor(interview_id=uuid4(), sample_rate=SR)
    flags = feed(monitor, signal)
    assert all(f.kind is not IntegrityFlagKind.SECOND_VOICE for f in flags)


def _energies_regular(seconds: float):
    """2.0 s of 4 Hz-modulated speech, 0.5 s pause, repeated."""
    out = []
    t_ms = 0
    while t_ms < seconds * 1000:
        for k in range(100):  # 2.0 s speech in 20 ms frames
            out.append((0.1 + 0.05 * np.sin(2 * np.pi * 4 * k * 0.02), t_ms))
            t_ms += 20
        for _ in range(25):  # 0.5 s pause
            out.append((0.0, t_ms))
            t_ms += 20
    return out


def _energies_irregular(seconds: float, seed: int = 3):
    rng = random.Random(seed)
    out = []
    t_ms = 0
    while t_ms < seconds * 1000:
        speech_frames = int(rng.uniform(0.6, 3.5) * 50)
        rate = rng.uniform(2.0, 7.0)
        for k in range(speech_frames):
            out.append((0.1 + 0.05 * np.sin(2 * np.pi * rate * k * 0.02), t_ms))
            t_ms += 20
        pause_frames = int(rng.uniform(0.2, 1.6) * 50)
        for _ in range(pause_frames):
            out.append((0.0, t_ms))
            t_ms += 20
    return out


def test_regular_cadence_flags_and_irregular_does_not():
    regular = ReadingCadenceDetector(interview_id=uuid4())
    flags = [f for e, t in _energies_regular(45) if (f := regular.feed_energy(e, t))]
    assert [f.kind for f in flags] == [IntegrityFlagKind.READING_CADENCE]
    assert flags[0].confidence <= 0.7 and flags[0].end_ms >= 30_000
    assert flags[0].details["review_only"] is True

    irregular = ReadingCadenceDetector(interview_id=uuid4())
    flags = [f for e, t in _energies_irregular(60) if (f := irregular.feed_energy(e, t))]
    assert flags == []


def test_reading_cadence_from_pcm_path():
    """The facade's energy path (half-window RMS) feeds the cadence detector."""
    blocks = []
    for _ in range(18):  # 45 s
        blocks.append(
            sine(140, 2.0) * (0.75 + 0.25 * np.sin(2 * np.pi * 4 * np.arange(int(SR * 2.0)) / SR))
        )
        blocks.append(np.zeros(int(SR * 0.5)))
    monitor = AudioAnomalyMonitor(interview_id=uuid4(), sample_rate=SR)
    flags = feed(monitor, np.concatenate(blocks))
    assert IntegrityFlagKind.READING_CADENCE in [f.kind for f in flags]


def test_lip_sync_is_a_stub_without_mouth_series():
    energy = [(t, 0.5 + 0.5 * np.sin(t / 300)) for t in range(0, 20_000, 100)]
    assert lip_sync_mismatch(interview_id=uuid4(), speech_energy=energy) == []
    mouth = [(t, 0.5 - 0.5 * np.sin(t / 300)) for t in range(0, 20_000, 100)]  # anti-correlated
    flags = lip_sync_mismatch(interview_id=uuid4(), speech_energy=energy, mouth_openness=mouth)
    assert [f.kind for f in flags] == [IntegrityFlagKind.LIP_SYNC_MISMATCH]
    assert flags[0].confidence <= 0.5
