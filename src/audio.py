"""WASAPI Loopback audio capture, 25s circular buffer, and lightweight Energy VAD."""

from __future__ import annotations

import io
import logging
import math
import threading
import time
import wave
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

logger = logging.getLogger("live_english_assistant.audio")

TARGET_SAMPLE_RATE = 16000
TARGET_CHANNELS = 1
SAMPLE_WIDTH_BYTES = 2  # 16-bit PCM


@dataclass
class AudioDeviceInfo:
    """Metadata for a Windows WASAPI Loopback device."""

    index: int
    name: str
    sample_rate: int
    channels: int
    is_default: bool = False


@dataclass
class VADUpdate:
    """Result returned by VoiceActivityDetector for each processed audio chunk."""

    rms: float
    level: float  # 0.0 to 1.0 perceptual UI meter level
    is_speech: bool
    state: str  # "idle" | "speech" | "trailing_silence" | "triggered"
    completed_segment: Optional[np.ndarray] = None


def pcm16_to_wav_bytes(samples: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    """Encode a 1D int16 numpy array into standard mono PCM16 WAV bytes."""
    arr = np.asarray(samples, dtype=np.int16).reshape(-1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(TARGET_CHANNELS)
        wf.setsampwidth(SAMPLE_WIDTH_BYTES)
        wf.setframerate(sample_rate)
        wf.writeframes(arr.tobytes())
    return buf.getvalue()


def compute_rms(samples: np.ndarray) -> float:
    """Return normalized RMS in [0.0, 1.0] for int16 PCM samples."""
    if samples.size == 0:
        return 0.0
    float_samples = samples.astype(np.float32) / 32768.0
    return float(np.sqrt(np.mean(float_samples * float_samples)))


def rms_to_meter_level(rms: float) -> float:
    """Map normalized RMS to a responsive 0.0..1.0 UI meter level (dB scale)."""
    if rms <= 1e-6:
        return 0.0
    db = 20.0 * math.log10(max(rms, 1e-6))
    # Map -55 dB .. -5 dB -> 0.0 .. 1.0
    normalized = (db + 55.0) / 50.0
    return max(0.0, min(1.0, normalized))


def downsample_to_mono_16k(
    pcm_bytes: bytes,
    input_rate: int,
    input_channels: int,
    target_rate: int = TARGET_SAMPLE_RATE,
) -> np.ndarray:
    """Convert interleaved int16 PCM bytes of any rate/channels to 16 kHz mono int16."""
    if not pcm_bytes:
        return np.empty(0, dtype=np.int16)

    samples = np.frombuffer(pcm_bytes, dtype=np.int16)
    if input_channels > 1:
        usable = (samples.size // input_channels) * input_channels
        if usable == 0:
            return np.empty(0, dtype=np.int16)
        mono = samples[:usable].reshape(-1, input_channels).astype(np.float32).mean(axis=1)
    else:
        mono = samples.astype(np.float32)

    if mono.size == 0:
        return np.empty(0, dtype=np.int16)

    if input_rate == target_rate:
        return np.clip(mono, -32768, 32767).astype(np.int16)

    target_len = max(1, int(round(mono.size * float(target_rate) / float(input_rate))))
    if mono.size == 1:
        resampled = np.full(target_len, mono[0], dtype=np.float32)
    else:
        old_idx = np.linspace(0.0, mono.size - 1, num=mono.size, dtype=np.float32)
        new_idx = np.linspace(0.0, mono.size - 1, num=target_len, dtype=np.float32)
        resampled = np.interp(new_idx, old_idx, mono)

    return np.clip(resampled, -32768, 32767).astype(np.int16)


class CircularAudioBuffer:
    """Thread-safe fixed-duration circular audio buffer (default 25 seconds)."""

    def __init__(
        self,
        max_seconds: float = 25.0,
        sample_rate: int = TARGET_SAMPLE_RATE,
    ) -> None:
        if max_seconds <= 0:
            raise ValueError("max_seconds must be positive")
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")

        self.max_seconds = float(max_seconds)
        self.sample_rate = int(sample_rate)
        self.capacity = int(round(self.max_seconds * self.sample_rate))
        self._buffer = np.zeros(self.capacity, dtype=np.int16)
        self._write_pos = 0
        self._filled = 0
        self._lock = threading.Lock()

    @property
    def buffered_seconds(self) -> float:
        with self._lock:
            return self._filled / float(self.sample_rate)

    def append(self, samples: np.ndarray) -> None:
        """Append 1D int16 samples into the ring buffer."""
        arr = np.asarray(samples, dtype=np.int16).reshape(-1)
        n = arr.size
        if n == 0:
            return

        with self._lock:
            if n >= self.capacity:
                # Only keep the newest `capacity` samples
                self._buffer[:] = arr[-self.capacity :]
                self._write_pos = 0
                self._filled = self.capacity
                return

            first_part = min(n, self.capacity - self._write_pos)
            self._buffer[self._write_pos : self._write_pos + first_part] = arr[:first_part]
            remaining = n - first_part
            if remaining > 0:
                self._buffer[:remaining] = arr[first_part:]

            self._write_pos = (self._write_pos + n) % self.capacity
            self._filled = min(self.capacity, self._filled + n)

    def get_last_seconds(self, seconds: float) -> np.ndarray:
        """Return chronological int16 samples for up to the last `seconds`."""
        if seconds <= 0:
            return np.empty(0, dtype=np.int16)

        with self._lock:
            if self._filled == 0:
                return np.empty(0, dtype=np.int16)

            requested = min(int(round(seconds * self.sample_rate)), self._filled)
            start = (self._write_pos - requested) % self.capacity

            if start + requested <= self.capacity:
                return self._buffer[start : start + requested].copy()

            first_chunk = self._buffer[start:]
            second_chunk = self._buffer[: requested - first_chunk.size]
            return np.concatenate((first_chunk, second_chunk))

    def get_last_wav(self, seconds: float) -> Optional[bytes]:
        """Return WAV bytes for the last `seconds`, or None if buffer is empty."""
        samples = self.get_last_seconds(seconds)
        if samples.size == 0:
            return None
        return pcm16_to_wav_bytes(samples, self.sample_rate)

    def clear(self) -> None:
        """Reset all stored audio."""
        with self._lock:
            self._buffer.fill(0)
            self._write_pos = 0
            self._filled = 0


class FullAudioRecorder:
    """Thread-safe full-session audio recorder for long listening tracks (up to 30 min)."""

    def __init__(
        self,
        max_seconds: float = 1800.0,
        sample_rate: int = TARGET_SAMPLE_RATE,
        recording: bool = True,
    ) -> None:
        if max_seconds <= 0:
            raise ValueError("max_seconds must be positive")
        self.max_seconds = float(max_seconds)
        self.sample_rate = int(sample_rate)
        self._max_samples = int(round(self.max_seconds * self.sample_rate))
        self._chunks: deque[np.ndarray] = deque()
        self._total_samples = 0
        self._recording = bool(recording)
        self._lock = threading.Lock()

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    @property
    def recorded_seconds(self) -> float:
        with self._lock:
            return self._total_samples / float(self.sample_rate)

    def set_recording(self, enabled: bool) -> None:
        with self._lock:
            self._recording = bool(enabled)

    def append(self, samples: np.ndarray) -> None:
        """Append 1D int16 samples if recording is active."""
        arr = np.asarray(samples, dtype=np.int16).reshape(-1)
        if arr.size == 0:
            return
        with self._lock:
            if not self._recording:
                return
            self._chunks.append(arr.copy())
            self._total_samples += arr.size
            while self._total_samples > self._max_samples and self._chunks:
                excess = self._total_samples - self._max_samples
                head = self._chunks[0]
                if head.size <= excess:
                    self._chunks.popleft()
                    self._total_samples -= head.size
                else:
                    self._chunks[0] = head[excess:]
                    self._total_samples -= excess

    def get_samples(self) -> np.ndarray:
        """Return all recorded int16 samples in chronological order."""
        with self._lock:
            if not self._chunks:
                return np.empty(0, dtype=np.int16)
            return np.concatenate(list(self._chunks))

    def get_wav_bytes(self, max_bytes: int = 18_000_000) -> Optional[bytes]:
        """Export full recording as PCM16 WAV, downsampling to 8 kHz if needed for API size limits."""
        samples = self.get_samples()
        if samples.size == 0:
            return None

        target_rate = self.sample_rate
        wav_overhead = 44
        max_samples_allowed = max(1, (max_bytes - wav_overhead) // SAMPLE_WIDTH_BYTES)

        if samples.size > max_samples_allowed and target_rate >= 16000:
            # Downsample cleanly by 2x to 8 kHz mono (crystal clear speech, half the size)
            usable = (samples.size // 2) * 2
            if usable >= 2:
                samples = (
                    samples[:usable]
                    .reshape(-1, 2)
                    .astype(np.float32)
                    .mean(axis=1)
                    .astype(np.int16)
                )
                target_rate = target_rate // 2

        if samples.size > max_samples_allowed:
            samples = samples[-max_samples_allowed:]

        return pcm16_to_wav_bytes(samples, sample_rate=target_rate)

    def clear(self) -> None:
        """Clear all recorded audio back to 0:00."""
        with self._lock:
            self._chunks.clear()
            self._total_samples = 0


class LiveTranscriptChunker:
    """Emits short speech chunks (~4.5s or on pause) for live real-time transcription."""

    def __init__(
        self,
        sample_rate: int = TARGET_SAMPLE_RATE,
        rms_threshold: float = 0.012,
        min_speech_sec: float = 0.8,
        pause_flush_sec: float = 0.9,
        max_chunk_sec: float = 4.5,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.rms_threshold = float(rms_threshold)
        self.min_speech_sec = float(min_speech_sec)
        self.pause_flush_sec = float(pause_flush_sec)
        self.max_chunk_sec = float(max_chunk_sec)

        self._chunks: list[np.ndarray] = []
        self._total_samples = 0
        self._speech_samples = 0
        self._silence_samples = 0
        self._chunk_start_ts: Optional[float] = None

    def configure(self, rms_threshold: Optional[float] = None) -> None:
        if rms_threshold is not None:
            self.rms_threshold = max(0.001, float(rms_threshold))

    def reset(self) -> None:
        self._chunks.clear()
        self._total_samples = 0
        self._speech_samples = 0
        self._silence_samples = 0
        self._chunk_start_ts = None

    def _emit_and_reset(self) -> tuple[float, np.ndarray]:
        ts = self._chunk_start_ts if self._chunk_start_ts is not None else 0.0
        segment = np.concatenate(self._chunks) if self._chunks else np.empty(0, dtype=np.int16)
        self.reset()
        return ts, segment

    def process_chunk(
        self,
        samples: np.ndarray,
        timestamp_sec: float = 0.0,
    ) -> Optional[tuple[float, np.ndarray]]:
        """Accumulate speech and emit (start_timestamp_sec, pcm_samples) when ready."""
        chunk = np.asarray(samples, dtype=np.int16).reshape(-1)
        if chunk.size == 0:
            return None

        rms = compute_rms(chunk)
        is_speech = rms >= self.rms_threshold
        min_speech_samples = int(round(self.min_speech_sec * self.sample_rate))
        pause_samples = int(round(self.pause_flush_sec * self.sample_rate))
        max_samples = int(round(self.max_chunk_sec * self.sample_rate))

        if not self._chunks:
            if not is_speech:
                return None
            self._chunk_start_ts = max(0.0, float(timestamp_sec) - (chunk.size / float(self.sample_rate)))

        self._chunks.append(chunk.copy())
        self._total_samples += chunk.size

        if is_speech:
            self._speech_samples += chunk.size
            self._silence_samples = 0
            if self._total_samples >= max_samples and self._speech_samples >= min_speech_samples:
                return self._emit_and_reset()
            return None

        self._silence_samples += chunk.size
        if self._silence_samples >= pause_samples:
            if self._speech_samples >= min_speech_samples:
                return self._emit_and_reset()
            self.reset()
        return None


class VoiceActivityDetector:
    """Lightweight numpy RMS-based VAD that triggers after >=1.5s speech + ~1.0s pause."""

    def __init__(
        self,
        sample_rate: int = TARGET_SAMPLE_RATE,
        rms_threshold: float = 0.015,
        min_speech_sec: float = 1.5,
        silence_pause_sec: float = 1.0,
        pre_roll_sec: float = 0.5,
        max_segment_sec: float = 25.0,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.rms_threshold = float(rms_threshold)
        self.min_speech_sec = float(min_speech_sec)
        self.silence_pause_sec = float(silence_pause_sec)
        self.pre_roll_sec = float(pre_roll_sec)
        self.max_segment_sec = float(max_segment_sec)

        self._pre_roll: deque[np.ndarray] = deque()
        self._pre_roll_samples = 0
        self._max_pre_roll_samples = int(round(self.pre_roll_sec * self.sample_rate))

        self._in_speech = False
        self._speech_samples = 0
        self._silence_samples = 0
        self._resume_speech_streak = 0
        self._noise_floor = 0.0
        self._segment_chunks: list[np.ndarray] = []
        self._segment_samples = 0

    def configure(
        self,
        rms_threshold: Optional[float] = None,
        min_speech_sec: Optional[float] = None,
        silence_pause_sec: Optional[float] = None,
    ) -> None:
        """Update VAD thresholds safely at runtime."""
        if rms_threshold is not None:
            self.rms_threshold = max(0.001, float(rms_threshold))
        if min_speech_sec is not None:
            self.min_speech_sec = max(0.3, float(min_speech_sec))
        if silence_pause_sec is not None:
            self.silence_pause_sec = max(0.3, float(silence_pause_sec))

    def reset(self) -> None:
        """Reset internal speech state."""
        self._pre_roll.clear()
        self._pre_roll_samples = 0
        self._in_speech = False
        self._speech_samples = 0
        self._silence_samples = 0
        self._resume_speech_streak = 0
        self._noise_floor = 0.0
        self._segment_chunks.clear()
        self._segment_samples = 0

    def _push_pre_roll(self, chunk: np.ndarray) -> None:
        self._pre_roll.append(chunk)
        self._pre_roll_samples += chunk.size
        while self._pre_roll and self._pre_roll_samples - self._pre_roll[0].size >= self._max_pre_roll_samples:
            removed = self._pre_roll.popleft()
            self._pre_roll_samples -= removed.size

    def _finalize_segment(self) -> np.ndarray:
        segment = np.concatenate(self._segment_chunks) if self._segment_chunks else np.empty(0, dtype=np.int16)
        max_samples = int(round(self.max_segment_sec * self.sample_rate))
        if segment.size > max_samples:
            segment = segment[-max_samples:]
        self._in_speech = False
        self._speech_samples = 0
        self._silence_samples = 0
        self._resume_speech_streak = 0
        self._segment_chunks.clear()
        self._segment_samples = 0
        self._pre_roll.clear()
        self._pre_roll_samples = 0
        return segment

    def process_chunk(self, samples: np.ndarray) -> VADUpdate:
        """Process a 1D int16 chunk and optionally emit a completed speech segment."""
        chunk = np.asarray(samples, dtype=np.int16).reshape(-1)
        rms = compute_rms(chunk)
        level = rms_to_meter_level(rms)
        if chunk.size == 0:
            return VADUpdate(rms=0.0, level=0.0, is_speech=False, state="idle")

        # Adaptive noise floor prevents steady call hiss from blocking pause detection
        effective_threshold = max(self.rms_threshold, min(self._noise_floor * 2.2, self.rms_threshold * 2.5))
        is_speech = rms >= effective_threshold
        min_speech_samples = int(round(self.min_speech_sec * self.sample_rate))
        silence_pause_samples = int(round(self.silence_pause_sec * self.sample_rate))
        max_segment_samples = int(round(self.max_segment_sec * self.sample_rate))

        if not self._in_speech:
            if is_speech:
                self._in_speech = True
                self._speech_samples = chunk.size
                self._silence_samples = 0
                self._resume_speech_streak = 0
                self._segment_chunks = list(self._pre_roll) + [chunk.copy()]
                self._segment_samples = sum(c.size for c in self._segment_chunks)
                self._pre_roll.clear()
                self._pre_roll_samples = 0
                return VADUpdate(rms=rms, level=level, is_speech=True, state="speech")

            # Smoothly track quiet ambient noise floor while idle
            if rms > 0.0:
                self._noise_floor = rms if self._noise_floor == 0.0 else (0.9 * self._noise_floor + 0.1 * rms)
            self._push_pre_roll(chunk.copy())
            return VADUpdate(rms=rms, level=level, is_speech=False, state="idle")

        # Currently inside an active speech episode
        self._segment_chunks.append(chunk.copy())
        self._segment_samples += chunk.size

        if is_speech:
            self._speech_samples += chunk.size
            # During trailing silence, require 2 consecutive speech chunks (~200ms) to cancel pause
            # so a brief breath or click does not prevent auto-answering
            if self._silence_samples > 0:
                self._resume_speech_streak += 1
                if self._resume_speech_streak >= 2:
                    self._silence_samples = 0
                    self._resume_speech_streak = 0
            else:
                self._resume_speech_streak = 0

            if self._segment_samples >= max_segment_samples:
                segment = self._finalize_segment()
                return VADUpdate(
                    rms=rms,
                    level=level,
                    is_speech=True,
                    state="triggered",
                    completed_segment=segment,
                )
            return VADUpdate(rms=rms, level=level, is_speech=True, state="speech")

        # Silence while in speech episode
        self._resume_speech_streak = 0
        self._silence_samples += chunk.size
        if self._silence_samples >= silence_pause_samples:
            if self._speech_samples >= min_speech_samples:
                segment = self._finalize_segment()
                return VADUpdate(
                    rms=rms,
                    level=level,
                    is_speech=False,
                    state="triggered",
                    completed_segment=segment,
                )
            # Too short to be a real spoken question; discard quietly
            self._in_speech = False
            self._speech_samples = 0
            self._silence_samples = 0
            self._resume_speech_streak = 0
            self._segment_chunks.clear()
            self._segment_samples = 0
            return VADUpdate(rms=rms, level=level, is_speech=False, state="idle")

        return VADUpdate(rms=rms, level=level, is_speech=False, state="trailing_silence")


class LoopbackAudioCapture:
    """Continuous Windows WASAPI Loopback recorder with auto-reconnect and VAD."""

    CHUNK_DURATION_SEC = 0.1  # 100 ms frames for snappy level meter + VAD

    def __init__(
        self,
        buffer_seconds: float = 25.0,
        rms_threshold: float = 0.015,
        min_speech_sec: float = 1.5,
        silence_pause_sec: float = 1.0,
        on_level: Optional[Callable[[float, float, str], None]] = None,
        on_vad_segment: Optional[Callable[[bytes], None]] = None,
        on_transcript_chunk: Optional[Callable[[float, bytes], None]] = None,
        on_status: Optional[Callable[[str, str], None]] = None,
        on_devices_refreshed: Optional[Callable[[list[AudioDeviceInfo]], None]] = None,
    ) -> None:
        self.buffer = CircularAudioBuffer(max_seconds=buffer_seconds, sample_rate=TARGET_SAMPLE_RATE)
        self.full_recorder = FullAudioRecorder(
            max_seconds=1800.0,
            sample_rate=TARGET_SAMPLE_RATE,
            recording=True,
        )
        self.transcript_chunker = LiveTranscriptChunker(
            sample_rate=TARGET_SAMPLE_RATE,
            rms_threshold=rms_threshold,
        )
        self.vad = VoiceActivityDetector(
            sample_rate=TARGET_SAMPLE_RATE,
            rms_threshold=rms_threshold,
            min_speech_sec=min_speech_sec,
            silence_pause_sec=silence_pause_sec,
            max_segment_sec=min(14.0, buffer_seconds),
        )

        self._on_level = on_level
        self._on_vad_segment = on_vad_segment
        self._on_transcript_chunk = on_transcript_chunk
        self._on_status = on_status
        self._on_devices_refreshed = on_devices_refreshed

        self._auto_mode = True
        self._live_transcript_enabled = True
        self._selected_device_index: Optional[int] = None  # None => follow system default WASAPI loopback
        self._selected_device_name: str = ""
        self._active_device_name: str = ""
        self._latest_rms: float = 0.0
        self._latest_level: float = 0.0
        self._last_error: str = ""
        self._is_streaming: bool = False

        self._stop_event = threading.Event()
        self._reconnect_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    @property
    def auto_mode(self) -> bool:
        return self._auto_mode

    def set_auto_mode(self, enabled: bool) -> None:
        self._auto_mode = bool(enabled)
        self.vad.reset()
        logger.info("Auto VAD mode set to: %s", self._auto_mode)

    def configure_vad(
        self,
        rms_threshold: Optional[float] = None,
        min_speech_sec: Optional[float] = None,
        silence_pause_sec: Optional[float] = None,
    ) -> None:
        self.vad.configure(
            rms_threshold=rms_threshold,
            min_speech_sec=min_speech_sec,
            silence_pause_sec=silence_pause_sec,
        )
        self.transcript_chunker.configure(rms_threshold=rms_threshold)

    @property
    def live_transcript_enabled(self) -> bool:
        return self._live_transcript_enabled

    def set_live_transcript(self, enabled: bool) -> None:
        self._live_transcript_enabled = bool(enabled)
        self.transcript_chunker.reset()
        logger.info("Live audio transcript set to: %s", self._live_transcript_enabled)

    def select_device(self, device_index: Optional[int], device_name: str = "") -> None:
        """Select a specific WASAPI loopback device index (or None for System Default)."""
        with self._lock:
            self._selected_device_index = device_index
            self._selected_device_name = device_name
        self._reconnect_event.set()
        logger.info("Audio device selection changed -> index=%s name=%s", device_index, device_name or "System Default")

    @staticmethod
    def list_loopback_devices() -> list[AudioDeviceInfo]:
        """Enumerate available Windows WASAPI loopback devices via PyAudioWPatch."""
        try:
            import pyaudiowpatch as pyaudio
        except Exception as exc:  # noqa: BLE001
            logger.warning("PyAudioWPatch import failed: %s", exc)
            return []

        devices: list[AudioDeviceInfo] = []
        pa = None
        try:
            pa = pyaudio.PyAudio()
            default_loopback_index: Optional[int] = None
            try:
                default_lb = pa.get_default_wasapi_loopback()
                default_loopback_index = int(default_lb["index"])
            except Exception:  # noqa: BLE001
                default_loopback_index = None

            for dev in pa.get_loopback_device_info_generator():
                idx = int(dev["index"])
                devices.append(
                    AudioDeviceInfo(
                        index=idx,
                        name=str(dev.get("name", f"Loopback {idx}")),
                        sample_rate=int(dev.get("defaultSampleRate", 48000)),
                        channels=max(1, int(dev.get("maxInputChannels", 2))),
                        is_default=(idx == default_loopback_index),
                    )
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Error enumerating WASAPI loopback devices: %s", exc)
        finally:
            if pa is not None:
                try:
                    pa.terminate()
                except Exception:  # noqa: BLE001
                    pass

        return devices

    def start(self) -> None:
        """Start background WASAPI loopback capture thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._reconnect_event.clear()
        self._thread = threading.Thread(target=self._capture_loop, name="WasapiLoopbackThread", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop background capture thread cleanly."""
        self._stop_event.set()
        self._reconnect_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        self._is_streaming = False

    def get_snapshot_wav(self, seconds: float = 20.0) -> Optional[bytes]:
        """Return WAV bytes for the last `seconds` of buffered system audio."""
        return self.buffer.get_last_wav(seconds)

    @property
    def recorded_seconds(self) -> float:
        return self.full_recorder.recorded_seconds

    @property
    def is_full_recording(self) -> bool:
        return self.full_recorder.is_recording

    def set_full_recording(self, enabled: bool) -> None:
        self.full_recorder.set_recording(bool(enabled))
        logger.info("Full session audio recording set to: %s", bool(enabled))

    def reset_full_recording(self) -> None:
        self.full_recorder.clear()
        self.transcript_chunker.reset()
        logger.info("Full session audio recording cleared.")

    def get_full_recording_wav(self, max_bytes: int = 18_000_000) -> Optional[bytes]:
        """Return WAV bytes for the entire recorded session audio."""
        return self.full_recorder.get_wav_bytes(max_bytes=max_bytes)

    def get_diagnostics(self) -> dict[str, object]:
        """Return live loopback diagnostics for Self-Test panel."""
        return {
            "streaming": self._is_streaming,
            "device": self._active_device_name or "None",
            "rms": round(self._latest_rms, 5),
            "level_pct": int(round(self._latest_level * 100)),
            "buffered_sec": round(self.buffer.buffered_seconds, 1),
            "error": self._last_error,
        }

    def _emit_status(self, state: str, message: str) -> None:
        if self._on_status is not None:
            try:
                self._on_status(state, message)
            except Exception:  # noqa: BLE001
                logger.exception("Error in audio status callback")

    def _resolve_target_device(self, pa) -> Optional[dict]:
        """Resolve either the user-chosen loopback device or the current Windows default loopback."""
        with self._lock:
            target_index = self._selected_device_index
            target_name = self._selected_device_name

        loopbacks = list(pa.get_loopback_device_info_generator())
        if not loopbacks:
            return None

        if target_index is not None:
            for dev in loopbacks:
                if int(dev["index"]) == target_index:
                    return dev
            # Device index shifted after replug — try matching by name
            if target_name:
                for dev in loopbacks:
                    if str(dev.get("name", "")) == target_name:
                        return dev

        # Default: Windows default WASAPI output's loopback
        try:
            return pa.get_default_wasapi_loopback()
        except Exception:  # noqa: BLE001
            return loopbacks[0]

    def _capture_loop(self) -> None:
        try:
            import pyaudiowpatch as pyaudio
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"PyAudioWPatch unavailable: {exc}"
            self._emit_status("error", self._last_error)
            logger.error("Cannot start audio capture: %s", exc)
            return

        while not self._stop_event.is_set():
            pa = None
            stream = None
            try:
                self._reconnect_event.clear()
                pa = pyaudio.PyAudio()
                device = self._resolve_target_device(pa)
                if device is None:
                    self._is_streaming = False
                    self._last_error = "No WASAPI loopback device found"
                    self._emit_status("reconnecting", "No audio output detected — retrying...")
                    self._stop_event.wait(1.5)
                    continue

                # Refresh UI device list whenever we (re)connect
                if self._on_devices_refreshed is not None:
                    try:
                        devices = []
                        try:
                            def_idx = int(pa.get_default_wasapi_loopback()["index"])
                        except Exception:  # noqa: BLE001
                            def_idx = -1
                        for d in pa.get_loopback_device_info_generator():
                            idx = int(d["index"])
                            devices.append(
                                AudioDeviceInfo(
                                    index=idx,
                                    name=str(d.get("name", f"Loopback {idx}")),
                                    sample_rate=int(d.get("defaultSampleRate", 48000)),
                                    channels=max(1, int(d.get("maxInputChannels", 2))),
                                    is_default=(idx == def_idx),
                                )
                            )
                        self._on_devices_refreshed(devices)
                    except Exception:  # noqa: BLE001
                        pass

                dev_index = int(device["index"])
                dev_name = str(device.get("name", f"Loopback {dev_index}"))
                dev_rate = int(device.get("defaultSampleRate", 48000))
                dev_channels = max(1, int(device.get("maxInputChannels", 2)))
                frames_per_buffer = max(256, int(dev_rate * self.CHUNK_DURATION_SEC))

                stream = pa.open(
                    format=pyaudio.paInt16,
                    channels=dev_channels,
                    rate=dev_rate,
                    frames_per_buffer=frames_per_buffer,
                    input=True,
                    input_device_index=dev_index,
                )

                self._active_device_name = dev_name
                self._is_streaming = True
                self._last_error = ""
                self._emit_status("listening", f"Loopback active: {dev_name}")
                logger.info(
                    "Opened WASAPI loopback stream: %s (index=%d, rate=%d, ch=%d)",
                    dev_name,
                    dev_index,
                    dev_rate,
                    dev_channels,
                )

                last_default_check = time.monotonic()

                while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                    raw = stream.read(frames_per_buffer, exception_on_overflow=False)
                    samples_16k = downsample_to_mono_16k(raw, dev_rate, dev_channels, TARGET_SAMPLE_RATE)
                    self.buffer.append(samples_16k)
                    self.full_recorder.append(samples_16k)

                    if (
                        self._live_transcript_enabled
                        and self.full_recorder.is_recording
                        and self._on_transcript_chunk is not None
                    ):
                        ready_chunk = self.transcript_chunker.process_chunk(
                            samples_16k,
                            timestamp_sec=self.full_recorder.recorded_seconds,
                        )
                        if ready_chunk is not None:
                            chunk_ts, chunk_pcm = ready_chunk
                            chunk_wav = pcm16_to_wav_bytes(chunk_pcm, TARGET_SAMPLE_RATE)
                            try:
                                self._on_transcript_chunk(chunk_ts, chunk_wav)
                            except Exception:  # noqa: BLE001
                                logger.exception("Error in live transcript chunk callback")

                    if self._auto_mode:
                        vad_update = self.vad.process_chunk(samples_16k)
                        rms = vad_update.rms
                        level = vad_update.level
                        vad_state = vad_update.state
                        if vad_update.completed_segment is not None and self._on_vad_segment is not None:
                            wav_bytes = pcm16_to_wav_bytes(vad_update.completed_segment, TARGET_SAMPLE_RATE)
                            try:
                                self._on_vad_segment(wav_bytes)
                            except Exception:  # noqa: BLE001
                                logger.exception("Error in VAD segment callback")
                    else:
                        rms = compute_rms(samples_16k)
                        level = rms_to_meter_level(rms)
                        vad_state = "listening"

                    self._latest_rms = rms
                    self._latest_level = level
                    if self._on_level is not None:
                        try:
                            self._on_level(level, rms, vad_state)
                        except Exception:  # noqa: BLE001
                            pass

                    # If following System Default, check every 2.5s if Windows switched audio output (e.g. headphones)
                    with self._lock:
                        following_default = self._selected_device_index is None
                    if following_default and (time.monotonic() - last_default_check) >= 2.5:
                        last_default_check = time.monotonic()
                        try:
                            cur_def = pa.get_default_wasapi_loopback()
                            if str(cur_def.get("name", "")) != dev_name:
                                logger.info(
                                    "Detected default audio output change: %s -> %s",
                                    dev_name,
                                    cur_def.get("name", ""),
                                )
                                break
                        except Exception:  # noqa: BLE001
                            break

            except Exception as exc:  # noqa: BLE001
                self._is_streaming = False
                self._last_error = str(exc)
                logger.warning("WASAPI loopback stream interrupted (%s). Reconnecting...", exc)
                self._emit_status("reconnecting", "Audio device changed — reconnecting...")
                self._stop_event.wait(0.8)
            finally:
                if stream is not None:
                    try:
                        stream.stop_stream()
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass
                if pa is not None:
                    try:
                        pa.terminate()
                    except Exception:  # noqa: BLE001
                        pass

        self._is_streaming = False
        self._emit_status("stopped", "Audio capture stopped")
