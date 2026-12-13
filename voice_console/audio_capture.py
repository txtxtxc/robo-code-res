"""PCM input for the Windows frontend or an explicitly selected ALSA host."""
import os
import subprocess
import sys


class SoundDeviceCapture:
    """Small process-shaped wrapper; stop aborts a pending PortAudio read."""
    def __init__(self, *, device, sample_rate, frame_samples, stream_factory=None):
        if stream_factory is None:
            import sounddevice
            stream_factory = sounddevice.RawInputStream
        if device == "default":
            device = None
        elif isinstance(device, str) and device.isdigit():
            device = int(device)
        self.stream = stream_factory(device=device, samplerate=sample_rate,
                                     channels=1, dtype="int16", blocksize=frame_samples)
        self.stdout = self
        self.stderr = None
        self.closed = False
        try:
            self.stream.start()
        except Exception:
            self.stream.close()
            raise

    def read(self, size):
        data, overflow = self.stream.read(size // 2)
        if overflow:
            raise RuntimeError("AUDIO_OVERFLOW: 采集丢帧，请完整重说")
        return bytes(data)

    def poll(self):
        return 0 if self.closed else None

    def terminate(self):
        if not self.closed:
            self.closed = True
            try:
                self.stream.abort()
            finally:
                self.stream.close()

    kill = terminate

    def wait(self, timeout=None):
        return self.poll()


def open_capture(*, device, sample_rate, frame_samples):
    backend = os.environ.get("ATLAS_AUDIO_BACKEND", "auto")
    if backend == "auto":
        backend = "sounddevice" if sys.platform == "win32" else "alsa"
    if backend == "sounddevice":
        return SoundDeviceCapture(device=device, sample_rate=sample_rate, frame_samples=frame_samples)
    if backend != "alsa":
        raise ValueError("ATLAS_AUDIO_BACKEND 只能为 auto / sounddevice / alsa")
    return subprocess.Popen(
        ["arecord", "-q", "-D", device, "-f", "S16_LE", "-r", str(sample_rate),
         "-c", "1", "-t", "raw"], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
