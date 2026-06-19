"""Audio inspection and concatenation helpers: MP3 duration, size, joining."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile


def probe_mp3(data: bytes) -> tuple[int, int]:
    """Return ``(duration_seconds, file_size_bytes)`` for MP3 bytes.

    Duration is read via mutagen and rounded to whole seconds; size is the byte
    length. Returns ``(0, len(data))`` if the duration can't be determined.
    """
    size = len(data)
    try:
        from mutagen.mp3 import MP3

        info = MP3(io.BytesIO(data)).info
        return int(round(info.length)), size
    except Exception:
        return 0, size


def _ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def _concat_with_ffmpeg(chunks: list[bytes]) -> bytes:
    """Concatenate MP3 chunks losslessly via ffmpeg's concat demuxer.

    Re-muxes the parts (``-c copy``) into a single clean MP3 so frame headers
    and timestamps stay consistent — better than gluing raw bytes, which can
    leave players unable to seek or report duration.

    Raises:
        RuntimeError: If ffmpeg exits non-zero or produces no output.
        OSError: If the subprocess can't be launched.
    """
    with tempfile.TemporaryDirectory(prefix="mp3concat-") as tmp:
        part_paths: list[str] = []
        for i, chunk in enumerate(chunks):
            part_path = os.path.join(tmp, f"part-{i:04d}.mp3")
            with open(part_path, "wb") as f:
                f.write(chunk)
            part_paths.append(part_path)

        list_path = os.path.join(tmp, "concat.txt")
        with open(list_path, "w") as f:
            for p in part_paths:
                # ffmpeg concat list format; single-quote and escape per its rules.
                escaped = p.replace("'", r"'\''")
                f.write(f"file '{escaped}'\n")

        out_path = os.path.join(tmp, "combined.mp3")
        proc = subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", list_path,
                "-c", "copy", out_path,
            ],
            capture_output=True,
        )
        if proc.returncode != 0 or not os.path.isfile(out_path):
            raise RuntimeError(
                f"ffmpeg concat failed (code {proc.returncode}): "
                f"{proc.stderr.decode('utf-8', 'replace').strip()}"
            )
        with open(out_path, "rb") as f:
            return f.read()


def combine_mp3_chunks(chunks: list[bytes]) -> tuple[bytes, int, int]:
    """Concatenate MP3 chunks and return ``(audio, duration_seconds, size_bytes)``.

    Uses ffmpeg's concat demuxer when ffmpeg is on PATH, which produces a clean,
    seekable MP3. If ffmpeg is unavailable or fails for any reason, falls back to
    raw byte concatenation — players are generally tolerant of joined MP3 frames,
    and this keeps the pipeline working without ffmpeg installed.

    Duration is summed per chunk (probed before concatenation) so it stays
    accurate regardless of which join path is taken.
    """
    total_duration = sum(probe_mp3(chunk)[0] for chunk in chunks)

    combined: bytes | None = None
    if chunks and _ffmpeg_available():
        try:
            combined = _concat_with_ffmpeg(chunks)
        except (RuntimeError, OSError):
            # Fall back to raw concatenation rather than failing the whole job.
            combined = None

    if combined is None:
        combined = b"".join(chunks)

    return combined, total_duration, len(combined)
