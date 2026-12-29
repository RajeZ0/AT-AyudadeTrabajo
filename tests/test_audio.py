"""Unit tests for CircularAudioBuffer, Energy VAD pause detector, and audio helpers."""

from __future__ import annotations

import io
import wave

import numpy as np
import pytest

from src.audio import (
    TARGET_SAMPLE_RATE,
    CircularAudioBuffer,
    FullAudioRecorder,
    LiveTranscriptChunker,
    VoiceActivityDetector,
    compute_rms,
    downsample_to_mono_16k,
    pcm16_to_wav_bytes,
)


def _tone(seconds: float, amplitude: int = 8000, freq: float = 440.0, rate: int = TARGET_SAMPLE_RATE) -> np.ndarray:
    t = np.arange(int(round(seconds * rate)), dtype=np.float32) / float(rate)
    return (amplitude * np.sin(2.0 * np.pi * freq * t)).astype(np.int16)


def _silence(seconds: float, rate: int = TARGET_SAMPLE_RATE) -> np.ndarray:
    return np.zeros(int(round(seconds * rate)), dtype=np.int16)


class TestCircularAudioBuffer:
    def test_stores_up_to_25_seconds_and_wraps_chronologically(self) -> None:
        buf = CircularAudioBuffer(max_seconds=25.0, sample_rate=100)
        # Write 35 seconds of monotonically increasing sample values (0..3499)
        data = np.arange(3500, dtype=np.int16)
        # Append in chunks to force multiple wraparounds
        for start in range(0, len(data), 400):
            buf.append(data[start : start + 400])

        assert buf.buffered_seconds == pytest.approx(25.0)

        last_25 = buf.get_last_seconds(25.0)
        assert len(last_25) == 2500
        assert np.array_equal(last_25, data[-2500:])

        last_20 = buf.get_last_seconds(20.0)
        assert len(last_20) == 2000
        assert np.array_equal(last_20, data[-2000:])

        last_15 = buf.get_last_seconds(15.0)
        assert len(last_15) == 1500
        assert np.array_equal(last_15, data[-1500:])

    def test_append_larger_than_capacity_keeps_newest(self) -> None:
        buf = CircularAudioBuffer(max_seconds=2.0, sample_rate=100)
        huge = np.arange(1000, dtype=np.int16)
        buf.append(huge)
        out = buf.get_last_seconds(2.0)
        assert np.array_equal(out, huge[-200:])

    def test_get_last_wav_produces_valid_16k_mono_pcm(self) -> None:
        buf = CircularAudioBuffer(max_seconds=25.0, sample_rate=TARGET_SAMPLE_RATE)
        assert buf.get_last_wav(5.0) is None

        buf.append(_tone(1.5))
        wav_bytes = buf.get_last_wav(1.0)
        assert wav_bytes is not None

        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == TARGET_SAMPLE_RATE
            assert wf.getnframes() == TARGET_SAMPLE_RATE

    def test_clear_resets_buffer(self) -> None:
        buf = CircularAudioBuffer(max_seconds=5.0, sample_rate=100)
        buf.append(np.ones(250, dtype=np.int16))
        assert buf.buffered_seconds == pytest.approx(2.5)
        buf.clear()
        assert buf.buffered_seconds == 0.0
        assert buf.get_last_seconds(2.0).size == 0


class TestAudioConversion:
    def test_downsample_stereo_48k_to_mono_16k(self) -> None:
        # 0.5s of 48kHz stereo PCM16
        frames = 24000
        left = np.full(frames, 10000, dtype=np.int16)
        right = np.full(frames, 2000, dtype=np.int16)
        stereo = np.column_stack((left, right)).reshape(-1)

        mono_16k = downsample_to_mono_16k(stereo.tobytes(), input_rate=48000, input_channels=2)
        assert mono_16k.dtype == np.int16
        assert mono_16k.size == 8000
        # Average of 10000 and 2000 is 6000
        assert int(np.mean(mono_16k)) == pytest.approx(6000, abs=5)

    def test_pcm16_to_wav_and_rms(self) -> None:
        tone = _tone(0.2, amplitude=16384)
        assert compute_rms(tone) > 0.3
        assert compute_rms(_silence(0.2)) == 0.0
        wav = pcm16_to_wav_bytes(tone)
        assert wav[:4] == b"RIFF"


class TestVoiceActivityDetector:
    def test_triggers_after_default_1_5s_speech_and_1_0s_pause_with_numpy_rms(self) -> None:
        vad = VoiceActivityDetector(
            sample_rate=TARGET_SAMPLE_RATE,
            rms_threshold=0.02,
            pre_roll_sec=0.3,
        )
        assert vad.min_speech_sec == pytest.approx(1.5)
        assert vad.silence_pause_sec == pytest.approx(1.0)

        # 0.4s initial silence (populates pre-roll)
        for _ in range(4):
            upd = vad.process_chunk(_silence(0.1))
            assert upd.state == "idle"
            assert upd.completed_segment is None

        # 1.6s of active speech (>= 1.5s)
        for _ in range(16):
            upd = vad.process_chunk(_tone(0.1, amplitude=9000))
            assert upd.is_speech is True
            assert upd.state == "speech"
            assert upd.completed_segment is None

        # 0.9s of silence (not yet 1.0s pause)
        for _ in range(9):
            upd = vad.process_chunk(_silence(0.1))
            assert upd.state == "trailing_silence"
            assert upd.completed_segment is None

        # Reaching 1.0s of silence triggers completed segment!
        final_upd = vad.process_chunk(_silence(0.1))
        assert final_upd.state == "triggered"
        assert final_upd.completed_segment is not None
        # Should include pre-roll + 1.6s speech + 1.0s pause (~2.9s)
        seg_sec = final_upd.completed_segment.size / float(TARGET_SAMPLE_RATE)
        assert seg_sec >= 2.6

        # Subsequent silence stays idle
        after = vad.process_chunk(_silence(0.1))
        assert after.state == "idle"
        assert after.completed_segment is None

    def test_ignores_short_noise_burst_below_min_speech(self) -> None:
        vad = VoiceActivityDetector(
            sample_rate=TARGET_SAMPLE_RATE,
            rms_threshold=0.02,
            min_speech_sec=1.5,
            silence_pause_sec=1.0,
        )

        # Only 0.8s of sound (< 1.5s)
        for _ in range(8):
            upd = vad.process_chunk(_tone(0.1, amplitude=9000))
            assert upd.completed_segment is None

        # Followed by 1.2s of silence -> should discard silently, never trigger
        for _ in range(12):
            upd = vad.process_chunk(_silence(0.1))
            assert upd.completed_segment is None
        assert upd.state == "idle"

    def test_runtime_reconfigure_sensitivity_and_pause_delay(self) -> None:
        vad = VoiceActivityDetector(sample_rate=TARGET_SAMPLE_RATE)
        vad.configure(rms_threshold=0.008, silence_pause_sec=0.6)
        assert vad.rms_threshold == pytest.approx(0.008)
        assert vad.silence_pause_sec == pytest.approx(0.6)

        # Quiet speech (~0.015 RMS) now triggers after 1.5s speech + 0.6s pause
        for _ in range(15):
            upd = vad.process_chunk(_tone(0.1, amplitude=700))
            assert upd.is_speech is True
        triggered = None
        for _ in range(6):
            upd = vad.process_chunk(_silence(0.1))
            if upd.completed_segment is not None:
                triggered = upd.completed_segment
        assert triggered is not None

    def test_brief_100ms_breath_during_pause_does_not_block_auto_trigger(self) -> None:
        vad = VoiceActivityDetector(
            sample_rate=TARGET_SAMPLE_RATE,
            rms_threshold=0.02,
            min_speech_sec=1.0,
            silence_pause_sec=0.8,
        )
        # 1.2s speech
        for _ in range(12):
            vad.process_chunk(_tone(0.1, amplitude=9000))
        # 0.4s silence, then 1 single 100ms breath/click, then 0.4s silence -> must still trigger!
        for _ in range(4):
            assert vad.process_chunk(_silence(0.1)).completed_segment is None
        assert vad.process_chunk(_tone(0.1, amplitude=6000)).completed_segment is None
        triggered = None
        for _ in range(4):
            upd = vad.process_chunk(_silence(0.1))
            if upd.completed_segment is not None:
                triggered = upd.completed_segment
        assert triggered is not None


class TestFullAudioRecorder:
    def test_records_full_audio_beyond_25s_pause_resume_and_reset(self) -> None:
        rec = FullAudioRecorder(max_seconds=300.0, sample_rate=100, recording=True)
        assert rec.is_recording is True
        assert rec.get_wav_bytes() is None

        # Record 40 seconds continuously (> 25s circular buffer)
        chunk_1 = np.arange(4000, dtype=np.int16)
        rec.append(chunk_1)
        assert rec.recorded_seconds == pytest.approx(40.0)

        # Pause ignores incoming audio
        rec.set_recording(False)
        rec.append(np.ones(500, dtype=np.int16))
        assert rec.recorded_seconds == pytest.approx(40.0)

        # Resume appends again
        rec.set_recording(True)
        chunk_2 = np.arange(4000, 4500, dtype=np.int16)
        rec.append(chunk_2)
        assert rec.recorded_seconds == pytest.approx(45.0)
        assert np.array_equal(rec.get_samples(), np.concatenate((chunk_1, chunk_2)))

        wav = rec.get_wav_bytes()
        assert wav is not None
        with wave.open(io.BytesIO(wav), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getframerate() == 100
            assert wf.getnframes() == 4500

        rec.clear()
        assert rec.recorded_seconds == 0.0
        assert rec.get_wav_bytes() is None

    def test_downsamples_long_recording_to_8khz_when_exceeding_max_bytes(self) -> None:
        rec = FullAudioRecorder(max_seconds=600.0, sample_rate=16000, recording=True)
        # Append 10 seconds at 16kHz -> ~320 KB PCM16
        rec.append(_tone(10.0, rate=16000))
        # Set tight max_bytes (~200 KB) so it must downsample cleanly to 8kHz (~160 KB)
        wav = rec.get_wav_bytes(max_bytes=200_000)
        assert wav is not None
        assert len(wav) <= 200_000
        with wave.open(io.BytesIO(wav), "rb") as wf:
            assert wf.getframerate() == 8000
            assert wf.getnframes() == 80000


class TestLiveTranscriptChunker:
    def test_flushes_continuous_speech_every_max_chunk_sec(self) -> None:
        chunker = LiveTranscriptChunker(
            sample_rate=TARGET_SAMPLE_RATE,
            rms_threshold=0.02,
            min_speech_sec=0.8,
            pause_flush_sec=0.9,
            max_chunk_sec=2.0,
        )
        emitted = None
        for i in range(1, 21):
            res = chunker.process_chunk(_tone(0.1, amplitude=9000), timestamp_sec=i * 0.1)
            if res is not None:
                emitted = res
        assert emitted is not None
        ts, samples = emitted
        assert ts == pytest.approx(0.0, abs=0.05)
        assert samples.size == TARGET_SAMPLE_RATE * 2

    def test_flushes_on_short_pause_and_ignores_silence(self) -> None:
        chunker = LiveTranscriptChunker(
            sample_rate=TARGET_SAMPLE_RATE,
            rms_threshold=0.02,
            min_speech_sec=0.8,
            pause_flush_sec=0.5,
            max_chunk_sec=4.5,
        )
        # Pure silence never emits
        for i in range(10):
            assert chunker.process_chunk(_silence(0.1), timestamp_sec=i * 0.1) is None

        # 1.0s speech + 0.5s pause emits promptly
        for i in range(10):
            assert chunker.process_chunk(_tone(0.1, amplitude=8000), timestamp_sec=1.0 + i * 0.1) is None
        emitted = None
        for i in range(5):
            res = chunker.process_chunk(_silence(0.1), timestamp_sec=2.0 + i * 0.1)
            if res is not None:
                emitted = res
        assert emitted is not None
        ts, samples = emitted
        assert ts >= 0.9
        assert samples.size >= int(TARGET_SAMPLE_RATE * 1.4)
