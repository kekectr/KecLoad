"""Offline integration coverage using small, synthetic FFmpeg media."""
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

from kecload.conversion_queue import ConversionQueue
from kecload.converter import Capabilities, ConversionOptions, Converter, FORMATS
from kecload.models import Status
from kecload.process import Cancelled


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg ve FFprobe gerekli")
class ConverterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.converter = Converter()
        cls.converter.discover()
        if cls.converter.availability("MP4") or cls.converter.availability("MP3"):
            raise unittest.SkipTest("Sentetik MP4/MP3 için H.264 ve MP3 kodlayıcıları gerekli")
        temp = tempfile.TemporaryDirectory(prefix="kecload-converter-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.source = cls.root / "sentetik video.mp4"
        video = cls.converter.capabilities.encoder("h264", {"h264": ("libx264", "libopenh264")})
        cls.ffmpeg("-f", "lavfi", "-i", "testsrc2=size=160x96:rate=24", "-f", "lavfi",
                   "-i", "sine=frequency=440:sample_rate=48000", "-t", "1.5",
                   "-c:v", video, "-c:a", "aac", str(cls.source))
        cls.media = cls.converter.probe(cls.source)
        cls.wav = cls.root / "tone.wav"
        cls.ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=44100:duration=0.8", str(cls.wav))

    @classmethod
    def ffmpeg(cls, *args):
        subprocess.run([cls.converter.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *args],
                       check=True, capture_output=True, timeout=30)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.output = self.work / "Dönüştürülenler"

    def convert(self, media, target, options=None):
        return self.converter.convert(media, target, options or ConversionOptions(), self.output)

    def test_every_target_format(self):
        for target in FORMATS:
            with self.subTest(target=target):
                reason = self.converter.availability(target, media=self.media)
                if reason:
                    self.skipTest(f"{target}: {reason}")
                output = self.convert(self.media, target)
                info = self.converter.probe(output)
                self.assertEqual(info.label, "MPEG" if target == "MPG" else target)
                self.assertEqual(output.suffix, "." + target.lower())
                self.assertEqual(bool(info.video), bool(FORMATS[target].video))

    def test_mkv_to_mp4_copies_compatible_video_and_audio(self):
        mkv = self.work / "input.mkv"
        self.ffmpeg("-i", str(self.source), "-c", "copy", str(mkv))
        media = self.converter.probe(mkv)
        plan = self.converter.plan("MP4", ConversionOptions(), media)
        self.assertEqual((plan.video_encoder, plan.audio_encoder), ("copy", "copy"))
        output = self.convert(media, "MP4")
        self.assertEqual(self.converter.probe(output).video.codec, "h264")

    def test_mov_to_mp4_preserves_video_and_encodes_incompatible_audio(self):
        mov = self.work / "input.mov"
        self.ffmpeg("-i", str(self.source), "-c:v", "copy", "-c:a", "pcm_s16le", str(mov))
        media = self.converter.probe(mov)
        plan = self.converter.plan("MP4", ConversionOptions(), media)
        self.assertEqual(plan.video_encoder, "copy")
        self.assertNotEqual(plan.audio_encoder, "copy")
        self.assertEqual(self.converter.probe(self.convert(media, "MP4")).audio.codec, "aac")

    def test_mp4_wav_and_flac_to_mp3_and_mp3_to_wav(self):
        flac = self.convert(self.converter.probe(self.wav), "FLAC")
        for source in (self.source, self.wav, flac):
            with self.subTest(source=source):
                media = self.converter.probe(source)
                mp3 = self.converter.convert(media, "MP3", ConversionOptions(audio_kbps=192), self.work / "mp3")
                self.assertEqual(self.converter.probe(mp3).audio.codec, "mp3")
                wav = self.convert(self.converter.probe(mp3), "WAV")
                self.assertEqual(self.converter.probe(wav).audio.codec, "pcm_s16le")

    def test_trim_rotation_scaling_mute_and_gif(self):
        output = self.convert(self.media, "MP4", ConversionOptions(resolution=(90, 90), rotation=90, mute=True,
                                                                   start=.25, end=1.25, fps=20))
        media = self.converter.probe(output)
        self.assertEqual((media.video.width, media.video.height), (54, 90))
        self.assertAlmostEqual(media.duration, 1, delta=.12)
        self.assertEqual(media.video.fps, 20)
        self.assertIsNone(media.audio)
        gif = self.convert(self.media, "GIF", ConversionOptions(start=.25, end=1.25, fps=10))
        self.assertEqual(self.converter.probe(gif).label, "GIF")

    def test_audio_edits_and_compression_estimate(self):
        media = self.converter.probe(self.wav)
        options = ConversionOptions(start=.1, end=.6, volume=.5, fade_in=.1, fade_out=.1, channels=1,
                                    sample_rate=32000, compress=True)
        self.assertEqual(self.converter.estimate("MP3", options, media), 6000)
        output = self.convert(media, "MP3", options)
        self.assertAlmostEqual(self.converter.probe(output).duration, .5, delta=.12)
        self.assertIsNone(self.converter.estimate("FLAC", ConversionOptions(), media))

    def test_codec_and_missing_muxer_checks(self):
        with self.assertRaisesRegex(ValueError, "uyumsuz"):
            self.converter.plan("MPEG", ConversionOptions(video_codec="copy"), self.media)
        with self.assertRaisesRegex(ValueError, "uyumsuz"):
            self.converter.plan("MP4", ConversionOptions(video_codec="copy", rotation=90), self.media)
        with self.assertRaisesRegex(ValueError, "Kayıpsız"):
            self.converter.plan("MP3", ConversionOptions(lossless=True), self.media)
        converter = Converter()
        converter.capabilities = Capabilities(frozenset({"mp4"}), frozenset())
        self.assertEqual(converter.plan("MP4", ConversionOptions(), self.media).video_encoder, "copy")
        self.assertIn("kodlayıcı", converter.availability("MP4"))
        self.assertIn("kapsayıcı", converter.availability("MPEG"))

    def test_no_gpu_falls_back_to_cpu(self):
        options = ConversionOptions(video_codec="h264", resolution=(128, 96), gpu=True)
        with patch.object(self.converter, "_gpu_encoders", return_value=[]) as detect:
            output = self.convert(self.media, "MP4", options)
        detect.assert_called_once()
        self.assertEqual(self.converter.probe(output).video.codec, "h264")

    def test_uncompressed_output_preserves_24_bit_pcm(self):
        flac = self.work / "24bit.flac"
        self.ffmpeg("-i", str(self.wav), "-sample_fmt", "s32", "-bits_per_raw_sample", "24", str(flac))
        source = self.converter.probe(flac)
        for target, codec in (("WAV", "pcm_s24le"), ("AIFF", "pcm_s24be")):
            with self.subTest(target=target):
                output = self.convert(source, target, ConversionOptions(lossless=True))
                self.assertEqual(self.converter.probe(output).audio.codec, codec)
        with self.assertRaisesRegex(ValueError, "farklı bir klasör"):
            self.converter.convert(source, "WAV", ConversionOptions(), flac.parent)

    def test_corrupt_input_and_wrong_or_truncated_output(self):
        broken = self.work / "broken.mp4"
        broken.write_bytes(b"not valid media")
        with self.assertRaisesRegex(ValueError, "bozuk"):
            self.converter.probe(broken)
        impostor = self.work / "false.mp4"
        shutil.copyfile(self.wav, impostor)
        plan = self.converter.plan("MP4", ConversionOptions(), self.media)
        with self.assertRaisesRegex(ValueError, "doğrulamadı"):
            self.converter._verify(impostor, "MP4", plan, Event())
        good = self.convert(self.media, "MP4", ConversionOptions(web=True))
        data = good.read_bytes()
        broken.write_bytes(data[:len(data) // 3])
        with self.assertRaises(ValueError):
            self.converter._verify(broken, "MP4", plan, Event())

    def test_cancel_in_progress_cleans_up_and_keeps_input(self):
        cancel = Event()
        seen = []
        original = self.source.read_bytes()

        def progress(event):
            seen.append(event)
            if event.phase == "Dönüştürülüyor":
                cancel.set()

        with self.assertRaises(Cancelled):
            self.converter.convert(self.media, "MPEG", ConversionOptions(), self.output, cancel, progress)
        self.assertTrue(any(event.phase == "Dönüştürülüyor" for event in seen))
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_batch_queue_overrides_collision_retry_and_removal(self):
        queue = ConversionQueue(self.converter)
        self.addCleanup(queue.close)
        jobs = [queue.add(self.wav, "Toplu Dönüştürme", "WAV" if index == 0 else None) for index in range(12)]
        self.pump(queue, lambda: all(job.status == Status.READY for job in jobs))
        self.output.mkdir()
        existing = self.output / "tone.mp3"
        existing.write_bytes(b"keep me")
        for job in jobs:
            queue.enqueue(job, job.override or "MP3", ConversionOptions(audio_kbps=192), self.output)
        queue.remove(jobs[-1])
        queue.cancel(jobs[-2])
        self.assertNotIn(jobs[-1].uid, queue.jobs)
        self.assertEqual(jobs[-2].status, Status.CANCELLED)
        self.pump(queue, lambda: not queue.busy)
        self.assertTrue(all(job.status == Status.DONE for job in jobs[:-2]),
                        [job.error for job in jobs if job.error])
        queue.retry(jobs[-2])
        self.pump(queue, lambda: not queue.busy)
        self.assertEqual(jobs[-2].status, Status.DONE)
        self.assertEqual(len({job.output for job in jobs[:-1]}), len(jobs) - 1)
        self.assertEqual(jobs[0].output.suffix, ".wav")
        self.assertEqual(existing.read_bytes(), b"keep me")

    def test_failed_job_can_retry_without_losing_target(self):
        queue = ConversionQueue(self.converter)
        self.addCleanup(queue.close)
        job = queue.add(self.wav, "Ses Dönüştür")
        self.pump(queue, lambda: not queue.busy)
        self.output.write_text("file in place of directory")
        queue.enqueue(job, "MP3", ConversionOptions(), self.output)
        self.pump(queue, lambda: not queue.busy)
        self.assertEqual(job.status, Status.ERROR)
        self.output.unlink()
        queue.retry(job)
        self.pump(queue, lambda: not queue.busy)
        self.assertEqual(job.status, Status.DONE)
        self.assertEqual(job.output.suffix, ".mp3")

    def pump(self, queue, condition):
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            queue.poll()
            if condition():
                return
            time.sleep(.02)
        self.fail("Dönüştürme kuyruğu zamanında beklenen duruma ulaşmadı")


if __name__ == "__main__":
    unittest.main()

