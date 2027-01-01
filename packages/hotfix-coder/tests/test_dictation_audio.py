"""Dictation audio: resample, squeeze known pauses, normalize, and encode."""

import io
import unittest
import wave

import numpy

from hotfix_coder.dictation import audio


RATE = 16000
FRAME = 320


def tone(seconds, amplitude=0.4, freq=440.0, rate=RATE):
    """Return a sine burst of ``seconds`` at ``rate``."""
    count = int(round(seconds * rate))
    times = numpy.arange(count, dtype=numpy.float32) / float(rate)
    return (amplitude * numpy.sin(2.0 * numpy.pi * freq * times)).astype(numpy.float32)


def quiet(seconds, rate=RATE):
    """Return digital silence of ``seconds``."""
    count = int(round(seconds * rate))
    return numpy.zeros(count, dtype=numpy.float32)


def noise(seconds, rms, rate=RATE, seed=1):
    """Return Gaussian noise with the given RMS."""
    count = int(round(seconds * rate))
    rng = numpy.random.RandomState(seed)
    samples = rng.normal(0.0, rms, count).astype(numpy.float32)
    return samples


def join(*parts):
    """Concatenate sample arrays."""
    return numpy.concatenate(parts).astype(numpy.float32)


def gap_seconds(samples, first_end, second_start):
    """Return the quiet gap between two burst regions, in seconds."""
    return float(second_start - first_end) / float(RATE)


def burst_spans(samples, amplitude=0.4):
    """Return ``(start, end)`` sample spans of sound frames.

    A sine crosses zero, so sample amplitude is the wrong detector. Frame
    loudness is the same measure ``squeeze_silence`` uses.
    """
    levels = audio.frame_levels(samples)
    mask = audio.sound_mask(levels, audio.SOUND_FLOOR, 3.0, 3)
    spans = []
    for is_sound, start, end in audio._runs(mask):
        if is_sound:
            spans.append((start * FRAME, end * FRAME))
    return spans


def gap_list(samples, amplitude=0.4):
    """Return the quiet gaps in seconds between loud bursts."""
    spans = burst_spans(samples, amplitude)
    gaps = []
    for index in range(len(spans) - 1):
        start = spans[index][1]
        end = spans[index + 1][0]
        gaps.append(float(end - start) / float(RATE))
    return gaps


class DictationAudioTests(unittest.TestCase):
    def test_resample_48000_and_44100_land_on_16k(self):
        """48 kHz and 44.1 kHz inputs come back at 16 kHz with the right length."""
        tone_48 = tone(0.5, rate=48000)
        out_48 = audio.resample_to_16k(tone_48, 48000)
        self.assertEqual(out_48.size, 8000)

        tone_44 = tone(0.5, rate=44100)
        out_44 = audio.resample_to_16k(tone_44, 44100)
        self.assertAlmostEqual(out_44.size / 16000.0, 0.5, places=2)

        same = tone(0.25)
        kept = audio.resample_to_16k(same, 16000)
        self.assertTrue(numpy.array_equal(kept, same))

    def test_pure_silence_has_no_speech(self):
        """A silent clip reports has_speech False."""
        samples, removed, has_speech = audio.squeeze_silence(quiet(1.0))
        self.assertFalse(has_speech)
        self.assertEqual(removed, 0.0)
        prepared = audio.prepare_audio(b"\x00\x00" * 16000, 16000, 1)
        self.assertFalse(prepared["has_speech"])

    def test_quiet_tone_is_raised_to_peak(self):
        """A quiet tone is raised toward a 0.9 peak."""
        quiet_tone = tone(0.2, amplitude=0.05)
        raised = audio.normalize(quiet_tone)
        peak = float(numpy.max(numpy.abs(raised)))
        self.assertAlmostEqual(peak, 0.4, places=2)
        louder = audio.normalize(tone(0.2, amplitude=0.2))
        self.assertAlmostEqual(float(numpy.max(numpy.abs(louder))), 0.9, places=2)

    def test_flac_round_trip_keeps_samples(self):
        """FLAC decodes back to the same 16-bit samples."""
        import soundfile

        original = tone(0.2, amplitude=0.3)
        data = audio.encode_flac(original)
        decoded, rate = soundfile.read(io.BytesIO(data), dtype="float32")
        self.assertEqual(rate, 16000)
        self.assertEqual(decoded.size, original.size)
        delta = numpy.max(numpy.abs(decoded.reshape(-1) - original))
        self.assertLess(delta, 2.0 / 32767.0)

    def test_wav_has_a_valid_header(self):
        """WAV output is 16 kHz mono 16-bit with a RIFF header."""
        data = audio.encode_wav(tone(0.1))
        self.assertTrue(data.startswith(b"RIFF"))
        with wave.open(io.BytesIO(data), "rb") as handle:
            self.assertEqual(handle.getnchannels(), 1)
            self.assertEqual(handle.getsampwidth(), 2)
            self.assertEqual(handle.getframerate(), 16000)

    def test_bursts_three_seconds_apart_come_out_one_second_apart(self):
        """Two bursts 3.0 s apart come out 1.0 s apart, within one frame plus the crossfade."""
        clip = join(tone(0.3), quiet(3.0), tone(0.3))
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        self.assertTrue(has_speech)
        gaps = gap_list(squeezed)
        self.assertEqual(len(gaps), 1)
        tolerance = (FRAME + audio.CROSSFADE) / float(RATE)
        self.assertAlmostEqual(gaps[0], 1.0, delta=tolerance)
        self.assertGreater(removed, 1.5)

    def test_bursts_under_one_second_apart_are_unchanged(self):
        """Two bursts 0.8 s apart come out unchanged."""
        clip = join(tone(0.3), quiet(0.8), tone(0.3))
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        self.assertTrue(has_speech)
        gaps = gap_list(squeezed)
        self.assertAlmostEqual(gaps[0], 0.8, delta=FRAME / float(RATE))
        self.assertLess(removed, 0.05)

    def test_bursts_exactly_one_second_apart_are_unchanged(self):
        """Two bursts exactly 1.0 s apart come out unchanged."""
        clip = join(tone(0.3), quiet(1.0), tone(0.3))
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        self.assertTrue(has_speech)
        gaps = gap_list(squeezed)
        self.assertAlmostEqual(gaps[0], 1.0, delta=FRAME / float(RATE))
        self.assertLess(removed, 0.05)

    def test_every_burst_sample_survives(self):
        """The count of samples above half the burst amplitude is the same before and after."""
        clip = join(tone(0.3), quiet(3.0), tone(0.3))
        before = int(numpy.count_nonzero(numpy.abs(clip) >= 0.2))
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        after = int(numpy.count_nonzero(numpy.abs(squeezed) >= 0.2))
        self.assertEqual(before, after)

    def test_four_bursts_keep_short_gaps_and_cap_long_ones(self):
        """Gaps of 0.4, 2, 6, and 0.9 s become 0.4, 1, 1, and 0.9 s."""
        clip = join(
            tone(0.25),
            quiet(0.4),
            tone(0.25),
            quiet(2.0),
            tone(0.25),
            quiet(6.0),
            tone(0.25),
            quiet(0.9),
            tone(0.25),
        )
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        gaps = gap_list(squeezed)
        self.assertEqual(len(gaps), 4)
        tolerance = (FRAME + audio.CROSSFADE) / float(RATE)
        self.assertAlmostEqual(gaps[0], 0.4, delta=tolerance)
        self.assertAlmostEqual(gaps[1], 1.0, delta=tolerance)
        self.assertAlmostEqual(gaps[2], 1.0, delta=tolerance)
        self.assertAlmostEqual(gaps[3], 0.9, delta=tolerance)

    def test_leading_and_trailing_quiet_are_trimmed(self):
        """Leading quiet of 2 s becomes 150 ms and trailing quiet of 2 s becomes 250 ms."""
        clip = join(quiet(2.0), tone(0.3), quiet(2.0))
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        spans = burst_spans(squeezed)
        self.assertEqual(len(spans), 1)
        lead = float(spans[0][0]) / float(RATE)
        tail = float(squeezed.size - spans[0][1]) / float(RATE)
        self.assertAlmostEqual(lead, 0.15, delta=FRAME / float(RATE))
        self.assertAlmostEqual(tail, 0.25, delta=FRAME / float(RATE))

    def test_noise_floor_keeps_the_same_gaps(self):
        """The same clip with noise at 0.002 RMS under everything gives the same gaps."""
        speech = join(tone(0.3), quiet(3.0), tone(0.3))
        floor = noise(speech.size / float(RATE), 0.002)
        clip = (speech + floor[: speech.size]).astype(numpy.float32)
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        gaps = gap_list(squeezed)
        tolerance = (FRAME + audio.CROSSFADE) / float(RATE)
        self.assertAlmostEqual(gaps[0], 1.0, delta=tolerance)

    def test_short_click_does_not_protect_a_long_pause(self):
        """A 20 ms click in the middle of a 4 s pause does not stop the pause from being shortened."""
        click = tone(0.02, amplitude=0.5)
        clip = join(tone(0.3), quiet(2.0), click, quiet(2.0), tone(0.3))
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        self.assertGreater(removed, 2.0)
        duration = float(squeezed.size) / float(RATE)
        self.assertLess(duration, 2.0)

    def test_real_burst_inside_a_pause_is_kept(self):
        """A 200 ms burst in the middle of a 4 s pause is kept, and both sides are shortened."""
        clip = join(tone(0.3), quiet(2.0), tone(0.2), quiet(2.0), tone(0.3))
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        spans = burst_spans(squeezed)
        self.assertEqual(len(spans), 3)
        gaps = gap_list(squeezed)
        tolerance = (FRAME + audio.CROSSFADE) / float(RATE)
        self.assertAlmostEqual(gaps[0], 1.0, delta=tolerance)
        self.assertAlmostEqual(gaps[1], 1.0, delta=tolerance)

    def test_squeeze_is_idempotent(self):
        """Running the function on its own output changes nothing."""
        clip = join(tone(0.3), quiet(3.0), tone(0.3))
        first, removed, has_speech = audio.squeeze_silence(clip)
        second, removed_again, has_speech_again = audio.squeeze_silence(first)
        self.assertTrue(has_speech_again)
        self.assertEqual(first.size, second.size)
        self.assertLess(removed_again, 0.03)
        self.assertTrue(numpy.allclose(first, second, atol=1e-5))

    def test_crossfade_jump_is_no_larger_than_noise(self):
        """The largest sample-to-sample jump at a cut is no larger than the largest jump inside the noise."""
        floor = noise(4.0, 0.01, seed=7)
        clip = join(tone(0.3), floor, tone(0.3))
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        noise_jumps = numpy.abs(numpy.diff(floor))
        max_noise_jump = float(numpy.max(noise_jumps))
        # The cut sits in the remaining 1 s of noise between the two tones.
        spans = burst_spans(squeezed)
        middle = squeezed[spans[0][1] : spans[1][0]]
        cut_jumps = numpy.abs(numpy.diff(middle))
        # Crossfade can add two neighbouring noise samples, so allow a little
        # more than one raw noise jump.
        self.assertLessEqual(float(numpy.max(cut_jumps)), max_noise_jump * 2.0 + 1e-3)

    def test_removed_seconds_matches_length_change(self):
        """removed_seconds equals the input length minus the output length."""
        clip = join(quiet(2.0), tone(0.3), quiet(3.0), tone(0.3), quiet(2.0))
        squeezed, removed, has_speech = audio.squeeze_silence(clip)
        expected = float(clip.size - squeezed.size) / float(RATE)
        self.assertAlmostEqual(removed, expected, places=5)

    def test_max_pause_zero_only_trims_edges(self):
        """With max_pause 0, only the edges are trimmed."""
        clip = join(quiet(2.0), tone(0.3), quiet(3.0), tone(0.3), quiet(2.0))
        squeezed, removed, has_speech = audio.squeeze_silence(clip, max_pause=0)
        gaps = gap_list(squeezed)
        self.assertAlmostEqual(gaps[0], 3.0, delta=FRAME / float(RATE))
        spans = burst_spans(squeezed)
        lead = float(spans[0][0]) / float(RATE)
        tail = float(squeezed.size - spans[-1][1]) / float(RATE)
        self.assertAlmostEqual(lead, 0.15, delta=FRAME / float(RATE))
        self.assertAlmostEqual(tail, 0.25, delta=FRAME / float(RATE))
