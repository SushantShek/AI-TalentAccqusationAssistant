"""Audio-anomaly heuristics on PCM16 frames (design doc section 11).

Everything here is pure numpy and runs off the conversational hot path. Three signals:

* ``second_voice``: an autocorrelation pitch estimate per 40 ms window; when the voiced
  pitches of the last ``sustain_ms`` (3 s) fall into two tight clusters whose centres are
  more than ``gap_hz`` (60 Hz) apart with an empty valley between them, a second speaker
  is likely. Natural intonation of one speaker produces a continuous distribution and
  does not trip the valley test. Octave errors of the pitch tracker can still produce
  false positives, which is why the confidence is capped at 0.7 and the flag is review-only.
* ``reading_cadence``: inter-pause intervals, pause lengths and a syllable-rate proxy
  (energy-envelope peaks) over at least ``min_span_ms`` (30 s); unusually low variance of
  all three is consistent with reading from a script.
* ``lip_sync_mismatch``: a documented stub. It returns no flags unless a mouth-openness
  series is supplied (the prototype does not extract one); when it is, a low correlation
  between mouth openness and speech energy over at least 10 s raises a low-confidence flag.

Every flag carries ``confidence <= 0.7`` and ``details.review_only = True``.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

import numpy as np

from interview_agent.core.models import IntegrityFlag, IntegrityFlagKind

MAX_CONFIDENCE = 0.7
PITCH_MIN_HZ = 70.0
PITCH_MAX_HZ = 400.0


def pcm16_to_float(pcm: bytes) -> np.ndarray:
    """Little-endian signed 16-bit mono PCM to float64 in [-1, 1]."""
    if len(pcm) % 2:
        pcm = pcm[:-1]
    return np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768.0


def rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples * samples)))


def estimate_pitch_hz(
    window: np.ndarray,
    sample_rate: int,
    *,
    fmin: float = PITCH_MIN_HZ,
    fmax: float = PITCH_MAX_HZ,
    energy_threshold: float = 0.01,
    voicing_threshold: float = 0.5,
) -> float | None:
    """Autocorrelation pitch of one window; None when silent or unvoiced.

    Among lags in the [fmax, fmin] range, the first local maximum within 90% of the
    strongest peak is taken, which suppresses sub-harmonic (octave-down) errors.
    """
    x = window.astype(np.float64)
    if x.size < 2:
        return None
    x = x - x.mean()
    if rms(x) < energy_threshold:
        return None
    n = x.size
    nfft = 1 << (2 * n - 1).bit_length()
    spectrum = np.fft.rfft(x, nfft)
    ac = np.fft.irfft(spectrum * np.conj(spectrum))[:n]
    if ac[0] <= 0:
        return None
    ac = ac / ac[0]
    lag_min = max(2, int(sample_rate / fmax))
    lag_max = min(int(sample_rate / fmin), n - 2)
    if lag_max <= lag_min:
        return None
    seg = ac[lag_min : lag_max + 1]
    best = float(seg.max())
    if best < voicing_threshold:
        return None
    # local maxima in the segment
    interior = seg[1:-1]
    is_peak = (interior >= seg[:-2]) & (interior >= seg[2:]) & (interior >= 0.9 * best)
    peaks = np.nonzero(is_peak)[0]
    idx = int(peaks[0]) + 1 if peaks.size else int(seg.argmax())
    lag = float(lag_min + idx)
    # parabolic interpolation for sub-sample precision
    if 0 < idx < seg.size - 1:
        a, b, c = seg[idx - 1], seg[idx], seg[idx + 1]
        denom = a - 2 * b + c
        if denom != 0:
            lag += float(0.5 * (a - c) / denom)
    return float(sample_rate / lag)


def _two_means(values: np.ndarray, iterations: int = 12) -> tuple[float, float, np.ndarray]:
    c1, c2 = float(values.min()), float(values.max())
    assign = values > (c1 + c2) / 2
    for _ in range(iterations):
        lo, hi = values[~assign], values[assign]
        if lo.size == 0 or hi.size == 0:
            break
        n1, n2 = float(lo.mean()), float(hi.mean())
        new_assign = values > (n1 + n2) / 2
        c1, c2 = n1, n2
        if np.array_equal(new_assign, assign):
            break
        assign = new_assign
    return c1, c2, assign


@dataclass
class SecondVoiceDetector:
    """Two separated pitch clusters sustained for ``sustain_ms`` -> ``second_voice``."""

    interview_id: UUID
    gap_hz: float = 60.0
    sustain_ms: int = 3_000
    min_voiced_share: float = 0.5
    min_cluster_share: float = 0.3
    cooldown_ms: int = 15_000
    _window: deque[tuple[int, float | None]] = field(default_factory=deque, init=False, repr=False)
    _condition_since_ms: int | None = field(default=None, init=False, repr=False)
    _cooldown_until_ms: int = field(default=-1, init=False, repr=False)

    def feed_pitch(self, pitch_hz: float | None, at_ms: int) -> IntegrityFlag | None:
        self._window.append((at_ms, pitch_hz))
        while self._window and at_ms - self._window[0][0] > self.sustain_ms:
            self._window.popleft()
        if at_ms < self._cooldown_until_ms:
            self._condition_since_ms = None
            return None
        verdict = self._bimodal()
        if verdict is None:
            self._condition_since_ms = None
            return None
        if self._condition_since_ms is None:
            self._condition_since_ms = at_ms
            return None
        if at_ms - self._condition_since_ms < self.sustain_ms:
            return None
        low, high, share = verdict
        self._condition_since_ms = None
        self._cooldown_until_ms = at_ms + self.cooldown_ms
        self._window.clear()
        gap = high - low
        confidence = min(
            MAX_CONFIDENCE, 0.35 + 0.2 * min(1.0, (gap - self.gap_hz) / 100) + share * 0.3
        )
        return IntegrityFlag(
            interview_id=self.interview_id,
            kind=IntegrityFlagKind.SECOND_VOICE,
            start_ms=max(0, at_ms - self.sustain_ms * 2),
            end_ms=at_ms,
            confidence=round(confidence, 3),
            details={
                "pitch_low_hz": round(low, 1),
                "pitch_high_hz": round(high, 1),
                "minor_cluster_share": round(share, 3),
                "review_only": True,
            },
        )

    def _bimodal(self) -> tuple[float, float, float] | None:
        if len(self._window) < 8:
            return None
        pitches = np.array([p for _, p in self._window if p is not None], dtype=np.float64)
        if pitches.size < max(8, int(len(self._window) * self.min_voiced_share)):
            return None
        c1, c2, assign = _two_means(pitches)
        if c2 - c1 < self.gap_hz:
            return None
        lo, hi = pitches[~assign], pitches[assign]
        share = min(lo.size, hi.size) / pitches.size
        if share < self.min_cluster_share:
            return None
        gap = c2 - c1
        # tight clusters relative to the gap ...
        if lo.std() > gap / 3 or hi.std() > gap / 3:
            return None
        # ... and an empty valley between them (one speaker glides through the middle)
        valley_lo, valley_hi = c1 + gap / 3, c2 - gap / 3
        in_valley = int(((pitches > valley_lo) & (pitches < valley_hi)).sum())
        if in_valley > 0.05 * pitches.size:
            return None
        return c1, c2, share


@dataclass
class ReadingCadenceDetector:
    """Low variance of inter-pause intervals, pauses and speaking rate -> ``reading_cadence``."""

    interview_id: UUID
    frame_ms: int = 20
    min_span_ms: int = 30_000
    min_pause_ms: int = 150
    speech_threshold: float = 0.02
    max_cv: float = 0.3
    max_rate_cv: float = 0.2
    min_runs: int = 6
    cooldown_ms: int = 60_000
    _events: deque[tuple[int, bool, bool]] = field(default_factory=deque, init=False, repr=False)
    _prev_energy: tuple[float, float] = field(default=(0.0, 0.0), init=False, repr=False)
    _cooldown_until_ms: int = field(default=-1, init=False, repr=False)

    def feed_energy(self, energy: float, at_ms: int) -> IntegrityFlag | None:
        """One energy sample per ``frame_ms``; ``energy`` is RMS in [0, 1]."""
        speaking = energy >= self.speech_threshold
        e2, e1 = self._prev_energy
        # the previous frame is a syllable nucleus if it is a local maximum above threshold
        peak = e1 >= self.speech_threshold and e1 > e2 and e1 >= energy
        self._prev_energy = (e1, energy)
        self._events.append((at_ms, speaking, peak))
        while self._events and at_ms - self._events[0][0] > self.min_span_ms * 2:
            self._events.popleft()
        if at_ms < self._cooldown_until_ms:
            return None
        if at_ms - self._events[0][0] < self.min_span_ms:
            return None
        stats = self._stats()
        if stats is None:
            return None
        run_cv, pause_cv, rate_cv = stats
        if run_cv > self.max_cv or pause_cv > self.max_cv or rate_cv > self.max_rate_cv:
            return None
        self._cooldown_until_ms = at_ms + self.cooldown_ms
        worst = max(run_cv / self.max_cv, pause_cv / self.max_cv, rate_cv / self.max_rate_cv)
        confidence = min(MAX_CONFIDENCE, 0.4 + 0.3 * (1 - worst))
        return IntegrityFlag(
            interview_id=self.interview_id,
            kind=IntegrityFlagKind.READING_CADENCE,
            start_ms=self._events[0][0],
            end_ms=at_ms,
            confidence=round(confidence, 3),
            details={
                "speech_run_cv": round(run_cv, 3),
                "pause_cv": round(pause_cv, 3),
                "rate_cv": round(rate_cv, 3),
                "review_only": True,
            },
        )

    def _stats(self) -> tuple[float, float, float] | None:
        runs: list[int] = []
        pauses: list[int] = []
        current_speaking = self._events[0][1]
        run_start = self._events[0][0]
        for at_ms, speaking, _ in self._events:
            if speaking == current_speaking:
                continue
            length = at_ms - run_start
            if current_speaking:
                runs.append(length)
            elif length >= self.min_pause_ms:
                pauses.append(length)
            else:
                # a micro-gap: merge into the surrounding speech by dropping it
                if runs:
                    runs[-1] += length
            current_speaking = speaking
            run_start = at_ms
        if len(runs) < self.min_runs or len(pauses) < self.min_runs - 1:
            return None
        # syllable rate per 5 s bucket of speech
        bucket_ms = 5_000
        first = self._events[0][0]
        buckets: dict[int, list[int]] = {}
        for at_ms, speaking, peak in self._events:
            b = (at_ms - first) // bucket_ms
            entry = buckets.setdefault(b, [0, 0])
            if speaking:
                entry[0] += 1
            if peak:
                entry[1] += 1
        rates = [
            peaks / (frames * self.frame_ms / 1000)
            for frames, peaks in buckets.values()
            if frames * self.frame_ms >= 2_000
        ]
        if len(rates) < 4:
            return None
        return _cv(runs), _cv(pauses), _cv(rates)


def _cv(values: Sequence[float]) -> float:
    arr = np.asarray(values, dtype=np.float64)
    mean = arr.mean()
    if mean <= 0:
        return float("inf")
    return float(arr.std() / mean)


def lip_sync_mismatch(
    *,
    interview_id: UUID,
    speech_energy: Sequence[tuple[int, float]],
    mouth_openness: Sequence[tuple[int, float]] | None = None,
    min_span_ms: int = 10_000,
    max_correlation: float = 0.1,
) -> list[IntegrityFlag]:
    """Stub for the lip-movement/speech correlation detector.

    The prototype does not extract a mouth-openness series from the video (that needs face
    landmarks on every sampled frame). Without one this returns no flags. When a series of
    ``(at_ms, openness)`` is supplied, both series are resampled on a 100 ms grid and a
    Pearson correlation below ``max_correlation`` over at least ``min_span_ms`` raises one
    low-confidence review flag.
    """
    if not mouth_openness or len(speech_energy) < 2 or len(mouth_openness) < 2:
        return []
    e = np.asarray(speech_energy, dtype=np.float64)
    m = np.asarray(mouth_openness, dtype=np.float64)
    start = max(e[0, 0], m[0, 0])
    end = min(e[-1, 0], m[-1, 0])
    if end - start < min_span_ms:
        return []
    grid = np.arange(start, end, 100.0)
    ei = np.interp(grid, e[:, 0], e[:, 1])
    mi = np.interp(grid, m[:, 0], m[:, 1])
    if ei.std() == 0 or mi.std() == 0:
        return []
    corr = float(np.corrcoef(ei, mi)[0, 1])
    if corr >= max_correlation:
        return []
    return [
        IntegrityFlag(
            interview_id=interview_id,
            kind=IntegrityFlagKind.LIP_SYNC_MISMATCH,
            start_ms=int(start),
            end_ms=int(end),
            confidence=min(0.5, 0.3 + max(0.0, -corr) * 0.2),
            details={"correlation": round(corr, 3), "review_only": True},
        )
    ]


class AudioAnomalyMonitor:
    """Facade that slices PCM16 into analysis windows and runs both detectors."""

    def __init__(
        self,
        *,
        interview_id: UUID,
        sample_rate: int,
        window_ms: int = 40,
        second_voice: SecondVoiceDetector | None = None,
        cadence: ReadingCadenceDetector | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.window_ms = window_ms
        self.second_voice = second_voice or SecondVoiceDetector(interview_id=interview_id)
        self.cadence = cadence or ReadingCadenceDetector(interview_id=interview_id)
        self._pending = np.zeros(0, dtype=np.float64)
        self._pending_start_ms: int | None = None

    def feed(
        self, pcm16: bytes, at_ms: int, *, candidate_speaking: bool = True
    ) -> list[IntegrityFlag]:
        """Feed a PCM16 frame that starts at ``at_ms``. Returns any flags raised."""
        samples = pcm16_to_float(pcm16)
        if self._pending.size == 0:
            self._pending_start_ms = at_ms
        self._pending = np.concatenate([self._pending, samples])
        win = int(self.sample_rate * self.window_ms / 1000)
        if win <= 0:
            return []
        flags: list[IntegrityFlag] = []
        start_ms = self._pending_start_ms or at_ms
        offset = 0
        while self._pending.size - offset >= win:
            window = self._pending[offset : offset + win]
            win_at = start_ms + int(offset / self.sample_rate * 1000)
            flags.extend(self._analyse_window(window, win_at, candidate_speaking))
            offset += win
        self._pending = self._pending[offset:]
        self._pending_start_ms = start_ms + int(offset / self.sample_rate * 1000)
        return flags

    def _analyse_window(
        self, window: np.ndarray, at_ms: int, candidate_speaking: bool
    ) -> list[IntegrityFlag]:
        flags: list[IntegrityFlag] = []
        pitch = estimate_pitch_hz(window, self.sample_rate) if candidate_speaking else None
        flag = self.second_voice.feed_pitch(pitch, at_ms)
        if flag is not None:
            flags.append(flag)
        half = window.size // 2
        for i, part in enumerate((window[:half], window[half:])):
            if part.size == 0:
                continue
            flag = self.cadence.feed_energy(rms(part), at_ms + i * (self.window_ms // 2))
            if flag is not None:
                flags.append(flag)
        return flags
