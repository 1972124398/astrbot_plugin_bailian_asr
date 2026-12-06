"""Convert local voice messages to the PCM format sent to Bailian."""

import asyncio
import subprocess
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from astrbot.core.utils.tencent_record_helper import tencent_silk_to_wav

from .bailian import BailianError

MAX_DURATION = 120
MAX_INPUT_BYTES = 32 * 1024 * 1024
CONVERSION_TIMEOUT = 30


def _read_source(path: Path, sample_rate: int) -> tuple[bytes | None, bool]:
    with path.open("rb") as source:
        if source.seek(0, 2) > MAX_INPUT_BYTES:
            raise BailianError("语音文件超过 32 MiB。")
        source.seek(0)
        prefix = source.read(10)
        if not prefix:
            raise BailianError("语音文件为空。")
        if prefix.startswith((b"#!SILK_V3", b"\x02#!SILK_V3", b"\x03#!SILK_V3")):
            return None, True
        source.seek(0)
        try:
            with wave.open(source, "rb") as wav:
                frames = wav.getnframes()
                if frames > wav.getframerate() * MAX_DURATION:
                    raise BailianError("语音时长超过 120 秒。")
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (
                    1,
                    2,
                    sample_rate,
                ):
                    pcm = wav.readframes(frames)
                    if not pcm or len(pcm) != frames * 2:
                        raise BailianError("WAV 文件为空或数据不完整。")
                    return pcm, False
        except (wave.Error, EOFError):
            pass  # FFmpeg can decode compressed audio and other WAV variants.
    return None, False


async def load_pcm(path: Path, sample_rate: int) -> bytes:
    pcm, is_silk = await asyncio.to_thread(_read_source, path, sample_rate)
    if pcm is not None:
        return pcm
    if is_silk:
        with TemporaryDirectory(prefix="astrbot-bailian-asr-") as directory:
            wav_path = Path(directory) / "silk.wav"
            try:
                await tencent_silk_to_wav(str(path), str(wav_path))
            except Exception:
                raise BailianError(
                    "SILK 语音解码失败，请检查音频和 silk-python。"
                ) from None
            return await _ffmpeg_pcm(wav_path, sample_rate)
    return await _ffmpeg_pcm(path, sample_rate)


async def _ffmpeg_pcm(path: Path, sample_rate: int) -> bytes:
    try:
        process = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(path.absolute()),
            "-map",
            "0:a:0",
            "-t",
            str(MAX_DURATION + 1),
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-f",
            "s16le",
            "pipe:1",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise BailianError(
            "转换此语音需要 FFmpeg，请将它加入 AstrBot 进程的 PATH。"
        ) from None
    try:
        async with asyncio.timeout(CONVERSION_TIMEOUT):
            pcm, _ = await process.communicate()
    except TimeoutError:
        raise BailianError("转换语音超时。") from None
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.communicate()
    if process.returncode != 0 or not pcm:
        raise BailianError("未能从文件中解码出音频。")
    if len(pcm) > sample_rate * 2 * MAX_DURATION:
        raise BailianError("语音时长超过 120 秒。")
    return pcm
