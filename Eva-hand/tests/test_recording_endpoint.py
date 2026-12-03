"""Granice nagrania na próbkach mono PCM16 z taką samą częstotliwością jak ReSpeaker."""
import contextlib
import io
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import voice_client as client
import wake_input as wake


def tone(seconds, amplitude):
    return struct.pack("<hh", amplitude, -amplitude) * round(wake.RATE * seconds / 2)


class EndpointTests(unittest.TestCase):
    def test_initial_silence_stops_at_three_seconds_without_transcription_or_chat(self):
        rec = wake.QuestionAudio(30)
        self.assertFalse(rec.feed(bytes(3 * wake.RATE * 2 - 1)))
        self.assertTrue(rec.feed(b"\x00"))
        self.assertEqual(rec.result(), b"")
        with patch.object(client, "capture_question", return_value=(b"", True)), \
             patch.object(client, "check_server", return_value={}), patch.object(client.shutil, "which", return_value=True), \
             patch.object(client, "load_vosk", return_value=(None, None)), patch.object(client, "transcribe_blocks") as stt, \
             patch.object(client, "ask_brain") as brain, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(client.main(["--once", "--wake-word"]), 1)
        stt.assert_not_called()
        brain.assert_not_called()

    def test_pause_resume_and_tail_across_unaligned_reads(self):
        rec = wake.QuestionAudio(30)
        prefix = tone(4, 750) + tone(2.98, 0) + tone(4, 750)
        for i in range(0, len(prefix), 379):
            self.assertFalse(rec.feed(prefix[i:i+379]))
        self.assertFalse(rec.feed(tone(2.98, 0)))
        self.assertTrue(rec.feed(tone(0.02, 0)))
        self.assertTrue(rec.result().startswith(prefix))
        self.assertEqual(rec.checked, len(prefix) + 3 * wake.RATE * 2)

    def test_continuous_noise_is_limited_to_thirty_seconds(self):
        rec = wake.QuestionAudio(30)
        for _ in range(29):
            self.assertFalse(rec.feed(tone(1, 2000)))
        self.assertTrue(rec.feed(tone(2, 2000)))
        self.assertEqual(len(rec.result()), 30 * wake.RATE * 2)

    def test_wall_time_limits_slow_device(self):
        audio = Mock()
        audio.fileno.return_value = 41
        with patch.object(wake.time, "monotonic", side_effect=[100, 100, 129.9, 130, 130]), \
             patch.object(wake.select, "select", return_value=([], [], [])) as select:
            with self.assertRaisesRegex(wake.WakeError, "nie dostarczył"):
                wake.wait_for_question(audio, io.BytesIO(), None, 30, None, Mock())
        self.assertAlmostEqual(select.call_args.args[3], 0.1)

    def test_room_noise_sampled_before_wake_does_not_count_as_speech(self):
        rec = wake.QuestionAudio(30, background=[200**2] * 24 + [2000**2] * 8)
        self.assertFalse(rec.feed(tone(1, 1000)))
        self.assertTrue(rec.feed(tone(3, 210)))
        self.assertEqual(rec.reason, "3 s ciszy")

    def test_slow_trickle_reaches_wall_limit_without_thirty_seconds_of_pcm(self):
        audio = Mock()
        audio.fileno.return_value = 41
        block = tone(0.1, 2000)
        # Trzy odczyty po 100 ms. Zegar ścienny od startu wskazuje już 30 s.
        with patch.object(wake.time, "monotonic", side_effect=[100, 100, 100, 101, 105, 106, 129, 130, 130]), \
             patch.object(wake.select, "select", return_value=([41], [], [])), \
             patch.object(wake.os, "read", return_value=block):
            pcm, by_voice = wake.wait_for_question(audio, io.BytesIO(), None, 30, None, Mock())
        self.assertFalse(by_voice)
        self.assertEqual(pcm, block * 3)
