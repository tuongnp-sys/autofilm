from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from autofilm.core.config import get_settings
from autofilm.providers.base import ProviderError


def find_binary(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    winget_root = Path.home() / "AppData/Local/Microsoft/WinGet/Packages"
    if winget_root.exists():
        matches = list(winget_root.glob(f"Gyan.FFmpeg*/**/bin/{name}.exe"))
        if matches:
            return str(matches[0])
    raise ProviderError(f"{name} was not found on PATH")


def run_cmd(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise ProviderError(f"Command failed ({result.returncode}): {' '.join(args)}\n{result.stderr[-2000:]}")
    return result


def ffmpeg(args: list[str], cwd: Path | None = None) -> None:
    run_cmd([find_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", *args], cwd=cwd)


def probe(path: Path) -> dict:
    ffprobe = find_binary("ffprobe")
    result = run_cmd(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,width,height:stream_disposition=attached_pic",
            "-of",
            "json",
            str(path),
        ]
    )
    return json.loads(result.stdout)


def duration_seconds(path: Path) -> float:
    data = probe(path)
    return float(data.get("format", {}).get("duration") or 0.0)


def _encode_args() -> list[str]:
    media = get_settings().media
    return [
        "-c:v",
        media.video_codec,
        "-preset",
        media.ffmpeg_preset,
        "-crf",
        str(media.crf),
        "-pix_fmt",
        "yuv420p",
        "-r",
        "30",
        "-c:a",
        media.audio_codec,
        "-b:a",
        "160k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
    ]


def encode_args() -> list[str]:
    return _encode_args()


def extract_audio(source: Path, output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(["-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(output)])
    return output


def compress_audio(source: Path, output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(["-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(output)])
    return output


def cut_clip(source: Path, output: Path, start: float, end: float) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_binary("ffmpeg")
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-ss",
            f"{start:.3f}",
            "-to",
            f"{end:.3f}",
            "-i",
            str(source),
            *_encode_args(),
            str(output),
        ]
    )
    return output


def change_speed(source: Path, output: Path, speed: float) -> Path:
    if speed <= 0:
        raise ValueError("speed must be > 0")
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_binary("ffmpeg")
    # Keep pitch natural while changing tempo. atempo accepts 0.5-2.0 per filter.
    remaining = speed
    filters: list[str] = []
    while remaining < 0.5 or remaining > 2.0:
        step = 0.5 if remaining < 0.5 else 2.0
        filters.append(f"atempo={step}")
        remaining /= step
    filters.append(f"atempo={remaining:.4f}")
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-i",
            str(source),
            "-filter_complex",
            f"[0:v]setpts={1 / speed:.6f}*PTS[v];[0:a]{','.join(filters)}[a]",
            "-map",
            "[v]",
            "-map",
            "[a]",
            *_encode_args(),
            str(output),
        ]
    )
    return output


def reframe(source: Path, output: Path, width: int, height: int, *, blur_background: bool = True) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_binary("ffmpeg")
    if blur_background:
        filter_complex = (
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},boxblur=20:5[bg];"
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]"
        )
        run_cmd(
            [
                ffmpeg,
                "-y",
                "-i",
                str(source),
                "-filter_complex",
                filter_complex,
                "-map",
                "[v]",
                "-map",
                "0:a?",
                *_encode_args(),
                str(output),
            ]
        )
    else:
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1"
        )
        run_cmd(
            [
                ffmpeg,
                "-y",
                "-i",
                str(source),
                "-vf",
                vf,
                *_encode_args(),
                str(output),
            ]
        )
    return output


def burn_subtitles(source: Path, subtitle_path: Path, output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_binary("ffmpeg")
    # Escape Windows drive colon for the subtitles filter.
    sub = subtitle_path.resolve().as_posix().replace(":", r"\:")
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-i",
            str(source),
            "-vf",
            f"subtitles='{sub}'",
            *_encode_args(),
            str(output),
        ]
    )
    return output


def concat_videos(clips: list[Path], output: Path) -> Path:
    if not clips:
        raise ValueError("concat_videos requires at least one clip")
    output.parent.mkdir(parents=True, exist_ok=True)
    list_file = output.with_suffix(".concat.txt")
    lines = ["file '" + clip.resolve().as_posix().replace("'", "'\\''") + "'" for clip in clips]
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        ffmpeg(["-f", "concat", "-safe", "0", "-i", str(list_file), *_encode_args(), str(output)])
    finally:
        list_file.unlink(missing_ok=True)
    return output


def mix_bgm(video: Path, bgm: Path, output: Path, *, bgm_volume: float = 0.18) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_binary("ffmpeg")
    filter_complex = (
        "[0:a]asplit=2[voice][key];"
        f"[1:a]volume={bgm_volume}[bgm];"
        "[bgm][key]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=250[ducked];"
        "[voice][ducked]amix=inputs=2:duration=first:normalize=0[a]"
    )
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-i",
            str(video),
            "-stream_loop",
            "-1",
            "-i",
            str(bgm),
            "-filter_complex",
            filter_complex,
            "-map",
            "0:v",
            "-map",
            "[a]",
            *_encode_args(),
            "-shortest",
            str(output),
        ]
    )
    return output


def ken_burns(image: Path, output: Path, duration: float, width: int, height: int) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_binary("ffmpeg")
    frames = max(int(duration * 30), 1)
    vf = (
        f"scale={width * 2}:{height * 2},"
        f"zoompan=z='min(zoom+0.0008,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={frames}:s={width}x{height}:fps=30,setsar=1"
    )
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-loop",
            "1",
            "-i",
            str(image),
            "-vf",
            vf,
            "-t",
            f"{duration:.3f}",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            get_settings().media.video_codec,
            "-preset",
            get_settings().media.ffmpeg_preset,
            str(output),
        ]
    )
    return output


def make_test_video(output: Path, *, seconds: float = 2.0, width: int = 1280, height: int = 720) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_binary("ffmpeg")
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=blue:s={width}x{height}:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-shortest",
            *_encode_args(),
            str(output),
        ]
    )
    return output
