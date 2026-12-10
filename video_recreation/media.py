from __future__ import annotations

import json
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any


class MediaError(RuntimeError):
    pass


def convert_image_to_png(source_path: str | Path, output_path: str | Path) -> Path:
    source = Path(source_path)
    target = Path(output_path)
    if not source.is_file():
        raise MediaError(f"找不到图片文件：{source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image

        with Image.open(source) as image:
            has_alpha = "A" in image.getbands() or "transparency" in image.info
            mode = "RGBA" if has_alpha else "RGB"
            image.convert(mode).save(target, format="PNG")
    except Exception as exc:
        raise MediaError(f"无法将图片转换为 PNG：{exc}") from exc
    return target


def _run(command: list[str], timeout: int = 900) -> str:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise MediaError(f"找不到可执行文件：{command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaError("媒体处理超时，请检查文件大小或 FFmpeg 安装。") from exc
    if result.returncode:
        message = result.stderr.strip()[-1600:] or "未知 FFmpeg 错误"
        raise MediaError(message)
    return result.stdout


def probe_video(path: str | Path, ffprobe: str = "ffprobe") -> dict[str, Any]:
    source = Path(path)
    if not source.is_file():
        raise MediaError(f"找不到视频文件：{source}")
    raw = _run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(source),
        ],
        timeout=60,
    )
    data = json.loads(raw)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    duration = float(data.get("format", {}).get("duration") or video.get("duration") or 0)
    return {
        "duration": duration,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "has_audio": any(s.get("codec_type") == "audio" for s in data.get("streams", [])),
    }


def extract_video_first_frame(
    source_path: str | Path,
    output_path: str | Path,
    ffmpeg: str = "ffmpeg",
) -> Path:
    """Save the first decodable video frame as a compact JPEG cover image."""
    source = Path(source_path)
    target = Path(output_path)
    if not source.is_file():
        raise MediaError(f"找不到原视频：{source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-frames:v",
            "1",
            "-vf",
            "scale='min(1280,iw)':-2",
            "-q:v",
            "3",
            str(target),
        ],
        timeout=60,
    )
    return target


def detect_scenes(
    path: str | Path,
    threshold: float = 27.0,
    min_scene_frames: int = 12,
) -> list[dict[str, Any]]:
    try:
        from scenedetect import ContentDetector, SceneManager, open_video
    except ImportError as exc:
        raise MediaError("缺少 PySceneDetect，请先安装 requirements.txt。") from exc

    source = Path(path)
    if not source.is_file():
        raise MediaError(f"找不到视频文件：{source}")
    video = open_video(str(source))
    manager = SceneManager()
    manager.add_detector(
        ContentDetector(threshold=threshold, min_scene_len=min_scene_frames)
    )
    manager.detect_scenes(video, show_progress=False)
    scenes = manager.get_scene_list()
    if not scenes:
        info = probe_video(source)
        return [{"start": 0.0, "end": info["duration"], "name": "镜头 01"}]

    output: list[dict[str, Any]] = []
    for index, (start, end) in enumerate(scenes, start=1):
        output.append(
            {
                "start": max(0.0, start.get_seconds()),
                "end": max(0.0, end.get_seconds()),
                "name": f"镜头 {index:02d}",
            }
        )
    return output


def extract_scene_assets(
    source_path: str | Path,
    shots: list[dict[str, Any]],
    output_dir: str | Path,
    ffmpeg: str = "ffmpeg",
) -> list[dict[str, Any]]:
    source = Path(source_path)
    root = Path(output_dir)
    clips_dir = root / "clips"
    frames_dir = root / "frames" / "source"
    clips_dir.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(parents=True, exist_ok=True)
    output = []
    for index, shot in enumerate(shots, start=1):
        start = float(shot["start"])
        end = float(shot["end"])
        duration = max(0.08, end - start)
        shot_id = shot.get("id", f"shot-{index:02d}")
        clip_path = clips_dir / f"{shot_id}.mp4"
        frame_path = frames_dir / f"{shot_id}.png"
        frame_time = start + min(0.20, duration * 0.25)
        _run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{start:.4f}",
                "-i",
                str(source),
                "-t",
                f"{duration:.4f}",
                "-map",
                "0:v:0",
                "-map",
                "0:a:0?",
                "-vf",
                "scale='min(960,iw)':-2",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "25",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-ar",
                "48000",
                "-movflags",
                "+faststart",
                str(clip_path),
            ]
        )
        _run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{frame_time:.4f}",
                "-i",
                str(source),
                "-frames:v",
                "1",
                "-c:v",
                "png",
                str(frame_path),
            ],
            timeout=60,
        )
        enriched = dict(shot)
        enriched.update(
            {
                "source_clip": str(clip_path),
                "source_frame": str(frame_path),
            }
        )
        output.append(enriched)
    return output


def extract_scene_audio_segment(
    source_path: str | Path,
    start: float,
    end: float,
    output_path: str | Path,
    ffmpeg: str = "ffmpeg",
) -> Path:
    """Export only one scene's audio for scene-scoped ASR."""
    source = Path(source_path)
    target = Path(output_path)
    if not source.is_file():
        raise MediaError(f"找不到原视频：{source}")
    duration = float(end) - float(start)
    if duration <= 0:
        raise MediaError("场景时长必须大于 0。")
    target.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{float(start):.4f}",
            "-i",
            str(source),
            "-t",
            f"{duration:.4f}",
            "-map",
            "0:a:0",
            "-vn",
            "-c:a",
            "pcm_s16le",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(target),
        ]
    )
    return target


def make_silent_proxy(
    source_path: str | Path,
    output_path: str | Path,
    ffmpeg: str = "ffmpeg",
) -> Path:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source_path),
            "-an",
            "-vf",
            "scale='min(640,iw)':-2,fps=12",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "30",
            "-movflags",
            "+faststart",
            str(target),
        ]
    )
    return target


def compose_videos(
    video_paths: list[str | Path],
    output_path: str | Path,
    aspect_ratio: float,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
    bgm_path: str | Path | None = None,
    sfx_path: str | Path | None = None,
    subtitle_path: str | Path | None = None,
) -> Path:
    if not video_paths:
        raise MediaError("至少生成一个场景视频后才能合成。")
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    ratio = aspect_ratio if aspect_ratio > 0 else 9 / 16
    if ratio >= 1.55:
        width, height = 854, 480
    elif ratio <= 0.78:
        width, height = 480, 854
    else:
        width, height = 480, 480
    normalized_dir = output.parent / "normalized"
    normalized_dir.mkdir(parents=True, exist_ok=True)
    normalized: list[Path] = []
    for index, path_value in enumerate(video_paths, start=1):
        source = Path(path_value)
        if not source.is_file():
            continue
        info = probe_video(source, ffprobe)
        target = normalized_dir / f"{index:03d}.mp4"
        filters = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
            "setsar=1,fps=30,format=yuv420p"
        )
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
        ]
        if not info["has_audio"]:
            command.extend(
                ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
            )
        command.extend(["-vf", filters, "-map", "0:v:0"])
        if info["has_audio"]:
            command.extend(["-map", "0:a:0?", "-af", "aresample=48000"])
        else:
            command.extend(["-map", "1:a:0", "-shortest"])
        command.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-movflags",
                "+faststart",
                str(target),
            ]
        )
        _run(command)
        normalized.append(target)

    if not normalized:
        raise MediaError("没有找到可合成的视频文件。")
    listing = output.parent / "concat-list.txt"
    joined_output = output.parent / "joined.mp4"
    listing.write_text(
        "".join(f"file {shlex.quote(str(path.resolve()))}\n" for path in normalized),
        encoding="utf-8",
    )
    _run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(joined_output),
        ]
    )
    post_audio = [
        (Path(bgm_path), 0.22, True) if bgm_path else None,
        (Path(sfx_path), 0.85, False) if sfx_path else None,
    ]
    post_audio = [item for item in post_audio if item is not None]
    subtitle = Path(subtitle_path) if subtitle_path else None
    if subtitle and not subtitle.is_file():
        subtitle = None
    valid_audio = [(path, volume, loop) for path, volume, loop in post_audio if path.is_file()]
    if not valid_audio and not subtitle:
        shutil.copy2(joined_output, output)
        return output

    post_command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(joined_output),
    ]
    for path, _, loop in valid_audio:
        if loop:
            post_command.extend(["-stream_loop", "-1"])
        post_command.extend(["-i", str(path)])

    if valid_audio:
        filters = ["[0:a:0]aresample=48000,volume=1.0[a0]"]
        mix_inputs = ["[a0]"]
        for index, (_, volume, _) in enumerate(valid_audio, start=1):
            filters.append(
                f"[{index}:a:0]aresample=48000,volume={volume},apad[a{index}]"
            )
            mix_inputs.append(f"[a{index}]")
        filters.append(
            "".join(mix_inputs)
            + f"amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=2[aout]"
        )
        post_command.extend(["-filter_complex", ";".join(filters), "-map", "0:v:0", "-map", "[aout]"])
    else:
        post_command.extend(["-map", "0:v:0", "-map", "0:a:0?"])

    if subtitle:
        escaped_path = (
            str(subtitle.resolve())
            .replace("\\", "\\\\")
            .replace(":", "\\:")
            .replace("'", "\\'")
            .replace(",", "\\,")
        )
        post_command.extend(["-vf", f"subtitles=filename='{escaped_path}'"])
        post_command.extend(["-c:v", "libx264", "-preset", "medium", "-crf", "20"])
    else:
        post_command.extend(["-c:v", "copy"])
    post_command.extend(
        [
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(output),
        ]
    )
    _run(post_command)
    return output
