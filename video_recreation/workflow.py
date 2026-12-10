from __future__ import annotations

import asyncio
import json
import math
import re
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Callable
from uuid import NAMESPACE_URL, uuid4, uuid5

from .config import load_settings, project_dir
from .media import (
    compose_videos,
    detect_scenes,
    extract_scene_assets,
    extract_scene_audio_segment,
    extract_video_first_frame,
    make_silent_proxy,
    probe_video,
)
from .providers import (
    ProviderError,
    SceneApiNotFoundError,
    chat_completion,
    detect_scenes_api,
    generate_image,
    generate_wan_video,
    parse_json_object,
    transcribe_audio,
)
from .store import ProjectStore


class Workflow:
    def __init__(self, store: ProjectStore, username: str = "admin") -> None:
        self.store = store
        self.username = username

    def _settings(self) -> dict[str, Any]:
        return load_settings(self.username)

    @staticmethod
    def normalize_video_generation_duration(value: Any, shot_duration: Any = 0) -> int:
        try:
            duration = float(value)
        except (TypeError, ValueError):
            try:
                duration = float(shot_duration)
            except (TypeError, ValueError):
                duration = 3.0
        if not math.isfinite(duration):
            duration = 3.0
        rounded = math.floor(duration + 0.5)
        return max(3, min(15, int(rounded)))

    @classmethod
    def initialize_video_generation_duration(cls, shot: dict[str, Any]) -> int:
        stored_value = (
            shot.get("video_generation_duration")
            if shot.get("video_generation_duration_customized")
            else None
        )
        duration = cls.normalize_video_generation_duration(
            stored_value, shot.get("duration", 0)
        )
        shot["video_generation_duration"] = duration
        shot.setdefault("video_generation_duration_customized", False)
        return duration

    @staticmethod
    def dialogue_sentences_from_asr(text: str) -> list[str]:
        """Split ASR text into editable utterances, omitting display timestamps."""
        sentences: list[str] = []
        for raw_line in str(text or "").splitlines():
            line = re.sub(
                r"^\s*\[\s*\d+(?:\.\d+)?\s*[–—-]\s*\d+(?:\.\d+)?\s*s?\s*\]\s*",
                "",
                raw_line,
            ).strip()
            if not line:
                continue
            for sentence in re.split(r"(?<=[。！？!?；;])\s*", line):
                sentence = sentence.strip()
                if sentence:
                    sentences.append(sentence)
        return sentences

    @staticmethod
    def dialogue_text_from_lines(lines: list[dict[str, Any]]) -> str:
        return "\n".join(
            str(line.get("text", "")).strip()
            for line in lines
            if str(line.get("text", "")).strip()
        )

    @classmethod
    def initialize_shot_dialogue_lines(
        cls, shot: dict[str, Any], *, force: bool = False
    ) -> list[dict[str, Any]]:
        """Copy ASR utterances once, or explicitly replace them when requested."""
        if shot.get("dialogue_lines_initialized") and not force:
            return list(shot.get("dialogue_lines") or [])
        source_text = str(shot.get("original_dialogue", ""))
        sentences = cls.dialogue_sentences_from_asr(source_text)
        if not sentences and not force:
            # Older projects may have a Qwen draft but have not run ASR yet.
            # Keep that text editable until ASR becomes available.
            sentences = cls.dialogue_sentences_from_asr(
                str(shot.get("new_dialogue", ""))
            )
            if not sentences:
                return list(shot.get("dialogue_lines") or [])
        lines = [
            {"text": sentence, "speaker_id": "", "speaker_label": ""}
            for sentence in sentences
        ]
        shot["dialogue_lines"] = lines
        shot["new_dialogue"] = cls.dialogue_text_from_lines(lines)
        shot["dialogue_lines_initialized"] = True
        return lines

    async def create_from_video_upload(
        self, name: str, upload_name: str, upload_file: Any
    ) -> dict[str, Any]:
        suffix = Path(upload_name).suffix.lower() or ".mp4"
        project = self.store.create_project(name or Path(upload_name).stem)
        folder = project_dir(project["id"])
        source = folder / "source" / f"source{suffix}"
        try:
            source.parent.mkdir(parents=True, exist_ok=True)
            with source.open("wb") as output:
                async for chunk in upload_file.iterate():
                    output.write(chunk)
            info = await asyncio.to_thread(
                probe_video,
                source,
                self._settings()["ffprobe_path"],
            )
            cover_image = await asyncio.to_thread(
                extract_video_first_frame,
                source,
                folder / "cover.jpg",
                self._settings()["ffmpeg_path"],
            )
        except Exception:
            self.store.delete_project(project["id"])
            shutil.rmtree(folder, ignore_errors=True)
            raise
        project.update(
            {
                "source_video": str(source),
                "cover_image": str(cover_image),
                "duration": info["duration"],
                "width": info["width"],
                "height": info["height"],
                "aspect_ratio": info["width"] / info["height"] if info["height"] else 9 / 16,
                "status": "uploaded",
            }
        )
        return self.store.save_project(project)

    def ensure_project_cover(self, project_id: str) -> dict[str, Any]:
        """Backfill a first-frame cover for older projects when possible."""
        project = self._required_project(project_id)
        current = Path(str(project.get("cover_image") or ""))
        if current.is_file():
            return project

        source = Path(str(project.get("source_video") or ""))
        if source.is_file():
            cover_path = Path(project.get("folder") or project_dir(project_id)) / "cover.jpg"
            if cover_path.is_file():
                project["cover_image"] = str(cover_path)
                return project
            try:
                cover = extract_video_first_frame(
                    source,
                    cover_path,
                    str(self._settings().get("ffmpeg_path", "ffmpeg")),
                )
            except Exception:
                cover = None
            if cover:
                project["cover_image"] = str(cover)
                return project

        # If an older project has no source video, use its opening scene frame.
        existing_frame = next(
            (
                Path(str(shot.get("source_frame")))
                for shot in project.get("shots", [])
                if shot.get("source_frame")
                and Path(str(shot["source_frame"])).is_file()
            ),
            None,
        )
        if existing_frame:
            project["cover_image"] = str(existing_frame)
        return project

    def detect_project_scenes(
        self, project_id: str, threshold: float = 27.0
    ) -> dict[str, Any]:
        project = self._required_project(project_id)
        source = project.get("source_video")
        if not source or not Path(source).is_file():
            raise ProviderError("项目没有可访问的原视频，请重新上传。")
        scene_api_url = str(self._settings().get("scene_api_url", "")).strip()
        if scene_api_url:
            try:
                raw_scenes = detect_scenes_api(
                    scene_api_url, source, threshold=threshold
                )
            except SceneApiNotFoundError:
                # The HTTP service is optional; use the installed PySceneDetect
                # library when a stale or incorrect endpoint returns 404.
                raw_scenes = detect_scenes(source, threshold=threshold)
        else:
            raw_scenes = detect_scenes(source, threshold=threshold)
        shots = []
        for index, scene in enumerate(raw_scenes, start=1):
            start = float(scene["start"])
            end = float(scene["end"])
            shots.append(
                {
                    "id": f"shot-{index:02d}",
                    "index": index,
                    "name": scene.get("name") or f"镜头 {index:02d}",
                    "start": start,
                    "end": end,
                    "duration": max(0.0, end - start),
                    "source_clip": None,
                    "source_frame": None,
                    "frame_prompt": "",
                    "generated_frame": None,
                    "original_dialogue": "",
                    "new_dialogue": "",
                    "dialogue_lines": [],
                    "dialogue_lines_initialized": False,
                    "scene_summary": "",
                    "video_prompt": "",
                    "video_prompt_approved": False,
                    "video_task_id": None,
                    "generated_video": None,
                    "status": "detected",
                }
            )
        project["shots"] = shots
        project["status"] = "scenes_detected"
        self.store.save_project(project)
        return project

    def extract_project_assets(self, project_id: str) -> dict[str, Any]:
        project = self._required_project(project_id)
        if not project.get("shots"):
            raise ProviderError("请先拆分镜头。")
        settings = self._settings()
        enriched = extract_scene_assets(
            project["source_video"],
            project["shots"],
            project_dir(project_id),
            ffmpeg=settings["ffmpeg_path"],
        )
        project["shots"] = enriched
        project["status"] = "assets_ready"
        self.store.save_project(project)
        return project

    async def transcribe_project(
        self,
        project_id: str,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        project = self._required_project(project_id)
        if not project.get("source_video"):
            raise ProviderError("项目没有原视频，无法执行 ASR。")
        shots = project.get("shots", [])
        if not shots:
            raise ProviderError("请先使用 PySceneDetect 拆分镜头，再按镜头执行 ASR。")

        settings = self._settings()
        scene_raw: dict[str, Any] = {}
        segments: list[dict[str, Any]] = []
        transcript_text_parts = []
        for index, shot in enumerate(shots, start=1):
            if progress_callback:
                progress_callback(index, len(shots))
            shot_id = str(shot.get("id", ""))
            start = float(shot.get("start", 0))
            end = float(shot.get("end", 0))
            duration = end - start
            if duration <= 0:
                raise ProviderError(f"{shot.get('name', shot_id)} 的场景时长无效，无法执行 ASR。")
            clip_path = project_dir(project_id) / "analysis" / "asr" / f"{shot_id}.wav"
            try:
                await asyncio.to_thread(
                    extract_scene_audio_segment,
                    project["source_video"],
                    start,
                    end,
                    clip_path,
                    str(settings.get("ffmpeg_path", "ffmpeg")),
                )
                raw = await transcribe_audio(settings, clip_path)
                scene_raw[shot_id] = raw
                scene_segments = self._normalize_segments(raw)
                if isinstance(raw, dict) and raw.get("text"):
                    transcript_text_parts.append(str(raw["text"]).strip())
                for segment in scene_segments:
                    localized = dict(segment)
                    localized["shot_id"] = shot_id
                    if localized.get("has_timestamps"):
                        local_start = min(max(0.0, float(localized.get("start", 0))), duration)
                        local_end = min(max(local_start, float(localized.get("end", local_start))), duration)
                        localized["start"] = start + local_start
                        localized["end"] = start + local_end
                    segments.append(localized)
                shot["dialogue_refinement_error"] = None
            except Exception as exc:
                raise ProviderError(
                    f"{shot.get('name', shot_id)} 的场景内 ASR 失败：{exc}"
                ) from exc
            finally:
                clip_path.unlink(missing_ok=True)

        project["transcript_raw"] = {"mode": "per_scene", "scenes": scene_raw}
        project["transcript_segments"] = segments
        project["transcript_refinements"] = {}
        project["transcript_text"] = "\n".join(
            part for part in transcript_text_parts if part
        ) or "\n".join(segment["text"] for segment in segments if segment.get("text"))
        self._apply_transcript_to_shots(project)
        project["status"] = "transcribed"
        return self.store.save_project(project)

    def draft_character_prompt(self, project_id: str) -> str:
        result = self.analyze_main_characters(project_id)
        return result["characters"][0]["prompt"]

    @staticmethod
    def _gender_key(value: Any) -> str:
        normalized = str(value or "").strip().lower()
        if normalized in {"male", "man", "m", "男性", "男", "男人"}:
            return "male"
        if normalized in {"female", "woman", "f", "女性", "女", "女人"}:
            return "female"
        return "unknown"

    @staticmethod
    def _gender_label(gender: str) -> str:
        return {"male": "男性", "female": "女性", "unknown": "待确认"}.get(
            gender, "待确认"
        )

    @staticmethod
    def _role_name(gender: str, rank: int) -> str:
        numerals = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十"]
        number = numerals[rank - 1] if 0 < rank <= len(numerals) else str(rank)
        prefix = {"male": "男", "female": "女"}.get(gender)
        return f"{prefix}{number}号" if prefix else f"角色{rank}号"

    @classmethod
    def _assign_role_names(cls, characters: list[dict[str, Any]]) -> None:
        ranks = {"male": 0, "female": 0, "unknown": 0}
        for character in characters:
            gender = cls._gender_key(character.get("gender"))
            ranks[gender] += 1
            character["gender"] = gender
            character["role_rank"] = ranks[gender]
            character["role_name"] = cls._role_name(gender, ranks[gender])

    @staticmethod
    def _project_characters(project: dict[str, Any]) -> list[dict[str, Any]]:
        characters = project.get("characters") or []
        if characters:
            for character in characters:
                if isinstance(character, dict):
                    Workflow._ensure_character_reference_history(character)
            return characters
        # Older projects used a single project level character prompt and image.
        legacy_prompt = str(project.get("character_prompt") or "").strip()
        if legacy_prompt:
            characters = [
                {
                    "id": "char-01",
                    "role_name": "主角",
                    "gender": "unknown",
                    "description": "从旧版单角色设定迁移",
                    "prompt": legacy_prompt,
                    "prompt_approved": bool(project.get("character_prompt_approved")),
                    "reference_image": project.get("character_reference"),
                    "reference_approved": bool(
                        project.get("character_reference_approved")
                    ),
                }
            ]
            Workflow._ensure_character_reference_history(characters[0])
            return characters
        return []

    @staticmethod
    def _ensure_character_reference_history(
        character: dict[str, Any],
    ) -> list[dict[str, Any]]:
        raw_history = character.get("reference_images")
        history: list[dict[str, Any]] = []
        by_path: dict[str, dict[str, Any]] = {}
        if isinstance(raw_history, list):
            for index, entry in enumerate(raw_history):
                if not isinstance(entry, dict) or not entry.get("path"):
                    continue
                path = str(entry["path"])
                image_id = str(
                    entry.get("id")
                    or uuid5(
                        NAMESPACE_URL,
                        f"{character.get('id', 'character')}:{path}:{index}",
                    ).hex
                )
                normalized = {
                    "id": image_id,
                    "path": path,
                    "source": str(entry.get("source") or "legacy"),
                    "created_at": str(entry.get("created_at") or ""),
                }
                history.append(normalized)
                by_path[path] = normalized

        legacy_path = str(character.get("reference_image") or "")
        if legacy_path and legacy_path not in by_path:
            legacy_id = str(
                character.get("final_reference_id")
                or uuid5(
                    NAMESPACE_URL,
                    f"{character.get('id', 'character')}:{legacy_path}",
                ).hex
            )
            legacy = {
                "id": legacy_id,
                "path": legacy_path,
                "source": "legacy",
                "created_at": "",
            }
            history.append(legacy)
            by_path[legacy_path] = legacy

        final_id = str(character.get("final_reference_id") or "")
        final_image = next(
            (entry for entry in history if entry["id"] == final_id), None
        )
        if final_image is None and legacy_path and character.get("reference_approved"):
            final_image = by_path.get(legacy_path)
        if final_image:
            character["final_reference_id"] = final_image["id"]
            character["reference_image"] = final_image["path"]
            character["reference_approved"] = True
        else:
            character["final_reference_id"] = None
            character["reference_image"] = None
            character["reference_approved"] = False
        character["reference_images"] = history
        return history

    @staticmethod
    def _sync_legacy_character_fields(
        project: dict[str, Any], characters: list[dict[str, Any]]
    ) -> None:
        first = characters[0] if characters else {}
        project["character_prompt"] = first.get("prompt", "")
        project["character_prompt_approved"] = bool(first.get("prompt_approved"))
        project["character_reference"] = first.get("reference_image")
        project["character_reference_approved"] = bool(
            first.get("reference_approved")
        )

    @staticmethod
    def _merge_reference_images(
        *histories: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for history in histories:
            for entry in history:
                key = str(entry.get("path") or entry.get("id") or "")
                if key and key not in seen:
                    merged.append(dict(entry))
                    seen.add(key)
        return merged

    def _record_character_reference(
        self,
        project: dict[str, Any],
        characters: list[dict[str, Any]],
        character: dict[str, Any],
        image_path: Path,
        source: str,
    ) -> dict[str, Any]:
        history = self._ensure_character_reference_history(character)
        image = {
            "id": uuid4().hex,
            "path": str(image_path),
            "source": source,
            "created_at": datetime.now().astimezone().isoformat(
                timespec="seconds"
            ),
        }
        history.append(image)
        character["reference_images"] = history
        changed = (
            character.get("reference_image") != image["path"]
            or not character.get("reference_approved")
        )
        character["final_reference_id"] = image["id"]
        character["reference_image"] = image["path"]
        character["reference_approved"] = True
        if changed:
            self._invalidate_character_shots(
                project, str(character.get("id", "")), characters
            )
        project["characters"] = characters
        self._sync_legacy_character_fields(project, characters)
        return self.store.save_project(project)

    @staticmethod
    def _character_context(
        characters: list[dict[str, Any]], selected_ids: list[str] | None = None
    ) -> str:
        selected = set(selected_ids or [])
        items = [
            character
            for character in characters
            if not selected or character.get("id") in selected
        ]
        if not items:
            return "未分析出角色；请使用外观与原片人物不同的原创虚构角色。"
        return "\n".join(
            f"{item.get('role_name', '角色')}（{Workflow._gender_label(Workflow._gender_key(item.get('gender')))}）："
            f"{item.get('description') or '原创角色'}；角色外观设定：{item.get('prompt') or '原创虚构人物'}"
            for item in items
        )

    @staticmethod
    def _make_contact_sheet(
        image_paths: list[str | Path], output_path: Path, labels: list[str]
    ) -> Path:
        from PIL import Image, ImageDraw

        columns = 3 if len(image_paths) > 2 else max(1, len(image_paths))
        cell_width, cell_height, label_height = 480, 300, 30
        rows = (len(image_paths) + columns - 1) // columns
        sheet = Image.new(
            "RGB",
            (columns * cell_width, rows * (cell_height + label_height)),
            "#202431",
        )
        draw = ImageDraw.Draw(sheet)
        for index, (image_path, label) in enumerate(zip(image_paths, labels)):
            with Image.open(image_path) as source:
                image = source.convert("RGB")
                image.thumbnail((cell_width, cell_height))
                x = (index % columns) * cell_width
                y = (index // columns) * (cell_height + label_height)
                sheet.paste(
                    image,
                    (x + (cell_width - image.width) // 2, y + (cell_height - image.height) // 2),
                )
                draw.text((x + 8, y + cell_height + 6), label[:48], fill="white")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(output_path, format="PNG")
        return output_path

    def analyze_main_characters(self, project_id: str) -> dict[str, Any]:
        project = self._required_project(project_id)
        old_characters = self._project_characters(project)
        raw_archive = project.get("character_reference_history_archive") or {}
        history_archive = (
            {key: dict(value) for key, value in raw_archive.items() if isinstance(value, dict)}
            if isinstance(raw_archive, dict)
            else {}
        )
        source_frames = [
            (shot.get("source_frame"), shot)
            for shot in project.get("shots", [])
            if shot.get("source_frame") and Path(shot["source_frame"]).is_file()
        ]
        if not source_frames:
            raise ProviderError("请先拆镜并提取镜头首帧，再分析主要角色。")
        sample_count = min(12, len(source_frames))
        if sample_count == 1:
            samples = source_frames
        else:
            indexes = sorted(
                {round(index * (len(source_frames) - 1) / (sample_count - 1)) for index in range(sample_count)}
            )
            samples = [source_frames[index] for index in indexes]
        sheet_path = project_dir(project_id) / "analysis" / "character-contact-sheet.png"
        self._make_contact_sheet(
            [str(path) for path, _ in samples],
            sheet_path,
            [f"Frame {index + 1:02d}" for index in range(len(samples))],
        )
        system = (
            "你是影视角色分析与原创角色设计师。依据输入的同一支短视频代表性镜头拼图和对白，"
            "判断反复出现且推动剧情的主要角色人数；不要把路人、群演或只出现一次的背景人物计为主角。"
            "按剧情重要性从高到低列出角色，并判断画面呈现的性别（male、female；看不清时 unknown）。"
            "只参考角色在故事里的功能、题材和整体画风，必须设计全新的虚构外观，不复制真人脸、发型、服装或身份。"
            "每个角色都要给出适合保持跨镜头一致性的中文图像生成 Prompt，包含年龄段、脸型、发型、服装、气质、画风和单人角色设定图构图。"
            "只返回 JSON 对象，字段为 story_summary（简短剧情摘要）和 characters 数组；"
            "每项字段为 gender、description、prompt。按视频实际的主要角色人数返回，不要凑数。"
        )
        context = project.get("transcript_text", "")
        if project.get("story_summary"):
            context = f"用户剧情/改编方向：{project['story_summary']}\n原视频对白：{context}"
        user = (
            f"视频时长：{project.get('duration', 0):.2f} 秒。"
            f"\n对白参考（只用于识别角色关系与剧情）：\n{context[:7000] or '没有可用转写，请结合画面分析。'}"
            "\n请按角色在故事中的重要性排序，并分别提供原创角色 Prompt。"
        )
        settings = self._settings()
        response = chat_completion(
            settings,
            settings["qwen_frame_model"],
            system,
            user,
            image_path=sheet_path,
        )
        result = parse_json_object(response)
        raw_characters = result.get("characters")
        if not isinstance(raw_characters, list) or not raw_characters:
            raise ProviderError("角色分析没有返回主要角色，请重试或检查代表性首帧。")
        characters: list[dict[str, Any]] = []
        for index, item in enumerate(raw_characters, start=1):
            if not isinstance(item, dict):
                continue
            gender = self._gender_key(
                item.get(
                    "gender",
                    item.get("gender_presentation", item.get("性别", "unknown")),
                )
            )
            prompt = str(
                item.get(
                    "prompt",
                    item.get("image_prompt", item.get("角色参考图Prompt", "")),
                )
            ).strip()
            description = str(
                item.get(
                    "description",
                    item.get("role", item.get("角色描述", "")),
                )
            ).strip()
            if not prompt:
                prompt = (
                    f"原创虚构{self._gender_label(gender)}主角，{description or '贴合故事题材的鲜明人物'}。"
                    "请设计独特脸型、发型与服装，采用电影概念设计风格，单人全身角色设定图，背景简洁，"
                    "外观与原片人物明显不同。"
                )
            characters.append(
                {
                    "id": f"char-{index:02d}",
                    "gender": gender,
                    "description": description,
                    "prompt": prompt,
                    "prompt_approved": False,
                    "reference_image": None,
                    "reference_approved": False,
                }
            )
        if not characters:
            raise ProviderError("角色分析没有返回有效角色。")
        self._assign_role_names(characters)

        new_role_names = {str(character.get("role_name")) for character in characters}
        old_by_role = {
            str(character.get("role_name")): character
            for character in old_characters
            if character.get("role_name")
        }
        if len(old_characters) == 1 and len(characters) == 1:
            old_by_role.setdefault(str(characters[0]["role_name"]), old_characters[0])
        matched_old = {
            id(old_by_role[role_name])
            for role_name in new_role_names
            if role_name in old_by_role
        }

        for old in old_characters:
            role_name = str(old.get("role_name") or "历史角色")
            history = self._ensure_character_reference_history(old)
            if id(old) in matched_old or not history:
                continue
            archived = history_archive.get(role_name, {})
            archived_history = archived.get("reference_images", [])
            history_archive[role_name] = {
                "role_name": role_name,
                "gender": old.get("gender", "unknown"),
                "role_rank": old.get("role_rank"),
                "reference_images": self._merge_reference_images(
                    archived_history if isinstance(archived_history, list) else [],
                    history,
                ),
                "final_reference_id": archived.get("final_reference_id")
                or old.get("final_reference_id"),
            }

        for character in characters:
            role_name = str(character.get("role_name") or "")
            previous = old_by_role.get(role_name)
            archived = history_archive.pop(role_name, {})
            previous_history = (
                self._ensure_character_reference_history(previous)
                if previous
                else []
            )
            archived_history = archived.get("reference_images", [])
            history = self._merge_reference_images(
                previous_history,
                archived_history if isinstance(archived_history, list) else [],
            )
            final_id = (
                (previous or {}).get("final_reference_id")
                or archived.get("final_reference_id")
            )
            final_image = next(
                (image for image in history if image.get("id") == final_id), None
            )
            character["reference_images"] = history
            character["final_reference_id"] = final_image.get("id") if final_image else None
            character["reference_image"] = final_image.get("path") if final_image else None
            character["reference_approved"] = bool(final_image)

        project["character_reference_history_archive"] = history_archive
        project["characters"] = characters
        project["character_analysis"] = {
            "count": len(characters),
            "male_count": sum(item["gender"] == "male" for item in characters),
            "female_count": sum(item["gender"] == "female" for item in characters),
            "unknown_count": sum(item["gender"] == "unknown" for item in characters),
            "summary": str(
                result.get("story_summary", result.get("剧情摘要", ""))
            ).strip(),
            "sampled_frames": len(samples),
        }
        self._sync_legacy_character_fields(project, characters)
        for shot in project.get("shots", []):
            shot.update(
                {
                    "selected_character_ids": [],
                    "generated_frame": None,
                    "video_prompt_approved": False,
                }
            )
        self.store.save_project(project)
        return project["character_analysis"] | {"characters": characters}

    def update_character(
        self, project_id: str, character_id: str, field: str, value: Any
    ) -> dict[str, Any]:
        if field not in {"prompt", "gender"}:
            raise ProviderError("不支持修改这个角色字段。")
        project = self._required_project(project_id)
        characters = self._project_characters(project)
        character = next((item for item in characters if item.get("id") == character_id), None)
        if character is None:
            raise ProviderError("找不到这个角色，请重新分析视频角色。")
        if field == "prompt":
            character["prompt"] = str(value or "")
            character["prompt_approved"] = False
        else:
            character["gender"] = self._gender_key(value)
            self._assign_role_names(characters)
            if project.get("character_analysis"):
                project["character_analysis"].update(
                    {
                        "male_count": sum(item["gender"] == "male" for item in characters),
                        "female_count": sum(item["gender"] == "female" for item in characters),
                        "unknown_count": sum(item["gender"] == "unknown" for item in characters),
                    }
                )
        project["characters"] = characters
        first = characters[0] if characters else {}
        project["character_prompt"] = first.get("prompt", "")
        project["character_prompt_approved"] = bool(first.get("prompt_approved"))
        project["character_reference"] = first.get("reference_image")
        project["character_reference_approved"] = bool(first.get("reference_approved"))
        for shot in project.get("shots", []):
            shot.update(
                {
                    "generated_frame": None,
                    "video_prompt_approved": False,
                }
            )
        return self.store.save_project(project)

    def approve_character_prompt(self, project_id: str, character_id: str) -> None:
        project = self._required_project(project_id)
        characters = self._project_characters(project)
        character = next((item for item in characters if item.get("id") == character_id), None)
        if character is None or not str(character.get("prompt", "")).strip():
            raise ProviderError("先填写或起草这个角色的 Prompt。")
        character["prompt_approved"] = True
        project["characters"] = characters
        if characters:
            project["character_prompt"] = characters[0].get("prompt", "")
            project["character_prompt_approved"] = bool(characters[0].get("prompt_approved"))
        self.store.save_project(project)

    def approve_character_reference(self, project_id: str, character_id: str) -> None:
        project = self._required_project(project_id)
        characters = self._project_characters(project)
        character = next((item for item in characters if item.get("id") == character_id), None)
        if character is None:
            raise ProviderError("请先上传或生成这个角色的参考图。")
        history = self._ensure_character_reference_history(character)
        if not history:
            raise ProviderError("请先上传或生成这个角色的参考图。")
        self.select_character_reference(project_id, character_id, history[-1]["id"])

    @staticmethod
    def _invalidate_character_shots(
        project: dict[str, Any], character_id: str, characters: list[dict[str, Any]]
    ) -> None:
        for shot in project.get("shots", []):
            selected = [str(value) for value in shot.get("selected_character_ids", [])]
            applies = character_id in selected or (not selected and len(characters) == 1)
            if applies:
                shot.update(
                    {
                        "generated_frame": None,
                        "video_prompt_approved": False,
                    }
                )

    def select_character_reference(
        self, project_id: str, character_id: str, image_id: str
    ) -> dict[str, Any]:
        project = self._required_project(project_id)
        characters = self._project_characters(project)
        character = next(
            (item for item in characters if item.get("id") == character_id), None
        )
        if character is None:
            raise ProviderError("找不到这个角色，请重新分析视频角色。")
        history = self._ensure_character_reference_history(character)
        image = next((item for item in history if item.get("id") == image_id), None)
        if image is None:
            raise ProviderError("找不到这张历史参考图，请重新打开历史图片。")
        if not Path(image["path"]).is_file():
            raise ProviderError("这张历史参考图文件已不存在，请选择其他图片。")
        changed = (
            character.get("reference_image") != image.get("path")
            or not character.get("reference_approved")
        )
        character["final_reference_id"] = image["id"]
        character["reference_image"] = image["path"]
        character["reference_approved"] = True
        project["characters"] = characters
        self._sync_legacy_character_fields(project, characters)
        if changed:
            self._invalidate_character_shots(project, character_id, characters)
        return self.store.save_project(project)

    def upload_character_reference(
        self, project_id: str, character_id: str, image_bytes: bytes
    ) -> dict[str, Any]:
        project = self._required_project(project_id)
        characters = self._project_characters(project)
        character = next(
            (item for item in characters if item.get("id") == character_id), None
        )
        if character is None:
            raise ProviderError("找不到这个角色，请重新分析视频角色。")
        if not image_bytes:
            raise ProviderError("上传的图片为空，请重新选择图片。")

        from PIL import Image, ImageOps

        asset_id = uuid4().hex
        try:
            with Image.open(BytesIO(image_bytes)) as source:
                image = ImageOps.exif_transpose(source)
                image.thumbnail((1536, 1536))
                has_alpha = "A" in image.getbands() or "transparency" in image.info
                if has_alpha:
                    target = (
                        project_dir(project_id)
                        / "images"
                        / "characters"
                        / f"{character_id}-reference-{asset_id}.png"
                    )
                    image = image.convert("RGBA")
                    image_format = "PNG"
                    save_options = {"optimize": True}
                else:
                    target = (
                        project_dir(project_id)
                        / "images"
                        / "characters"
                        / f"{character_id}-reference-{asset_id}.jpg"
                    )
                    image = image.convert("RGB")
                    image_format = "JPEG"
                    save_options = {"quality": 92, "optimize": True}
                target.parent.mkdir(parents=True, exist_ok=True)
                image.save(target, format=image_format, **save_options)
        except Exception as exc:
            raise ProviderError(
                "无法读取这张图片，请上传有效的 PNG、JPG 或 WebP 文件。"
            ) from exc
        return self._record_character_reference(
            project, characters, character, target, "uploaded"
        )

    def draft_frame_prompt(self, project_id: str, shot_id: str) -> str:
        project, shot = self._required_shot(project_id, shot_id)
        frame = shot.get("source_frame")
        if not frame or not Path(frame).is_file():
            raise ProviderError("请先提取这个镜头的候选首帧。")
        characters = self._project_characters(project)
        character_context = self._character_context(
            characters, shot.get("selected_character_ids") or None
        )
        system = (
            "你是电影分镜和文生图 Prompt 专家。分析输入首帧，保留场景、道具、"
            "构图、色彩、光线、景别和剧情作用；人物必须改成项目角色设定中的新虚构人物，"
            "不能描述或复刻原片人物的身份、脸部细节、发型或服装。输出一段完整中文图像生成 Prompt，"
            "不要解释，不要加标题，不要出现字幕、贴纸、Logo 或水印。"
        )
        user = (
            f"本镜头新角色设定：\n{character_context}"
            f"\n镜头名称：{shot.get('name')}"
            f"\n镜头时长：{shot.get('duration', 0):.2f} 秒"
            f"\n剧情参考：{shot.get('original_dialogue') or project.get('story_summary') or '无'}"
            "\n请写一段用于生成这个镜头新首帧的 Prompt。"
        )
        settings = self._settings()
        return chat_completion(
            settings,
            settings["qwen_frame_model"],
            system,
            user,
            image_path=frame,
        )

    def draft_video_prompt(self, project_id: str, shot_id: str) -> dict[str, str]:
        project, shot = self._required_shot(project_id, shot_id)
        clip = shot.get("source_clip")
        if not clip or not Path(clip).is_file():
            raise ProviderError("请先提取这个镜头的视频片段。")
        proxy = project_dir(project_id) / "analysis" / f"{shot_id}-silent.mp4"
        settings = self._settings()
        make_silent_proxy(clip, proxy, ffmpeg=settings["ffmpeg_path"])
        system = (
            "你是 Wan3.0-video 的分镜提示词编剧。你会看到一个已经拆分出的短视频镜头，"
            "并收到该镜头对应的原片 ASR 文本。结合画面动作、镜头运动、场景变化和对白语义，"
            "总结这个镜头的剧情功能，并写出可供 Wan3.0 首帧图生视频使用的中文画面 Prompt。"
            "保留故事节拍、动作逻辑、镜头景别、运镜节奏和情绪；人物必须替换为用户提供的新角色设定，"
            "不要复刻原人物外观。原对白只用于理解剧情，不要改写、引用或输出任何对白。"
            "ASR 片段可能跨越多个镜头；需要结合当前视频片段和时间范围判断哪些语句属于当前镜头，"
            "不要默认整段 ASR 都在当前镜头中说出。不要生成背景音乐、字幕、文字贴纸或对白。"
            "wan_prompt 只写画面、动作、运镜和情绪。只返回 JSON 对象，字段为 scene_summary、wan_prompt。"
        )
        user = (
            f"场景名称：{shot.get('name')}"
            f"\n片段时长：{shot.get('duration', 0):.2f} 秒"
            f"\n角色设定：{self._character_context(self._project_characters(project), shot.get('selected_character_ids') or None)}"
            f"\n该时间范围内匹配的原片 ASR 对白（只用于理解剧情，不要输出或改写）：\n{shot.get('original_dialogue') or '无'}"
            f"\nASR 是否跨镜头：{'是，请只选取匹配当前画面的台词。' if shot.get('dialogue_alignment_warning') else '否'}"
            "\nwan_prompt 描述动作、主体、场景、镜头景别和运镜、光线、节奏、情绪。"
            "此 Prompt 将和一张已经生成的新角色首帧一起交给 Wan3.0。"
        )
        text = chat_completion(
            settings,
            settings["qwen_video_model"],
            system,
            user,
            video_path=proxy,
        )
        result = parse_json_object(text)
        return {
            "scene_summary": str(result.get("scene_summary", "")),
            "wan_prompt": str(result.get("wan_prompt", "")),
        }

    def generate_character_reference(
        self, project_id: str, character_id: str | None = None
    ) -> dict[str, Any]:
        project = self._required_project(project_id)
        characters = self._project_characters(project)
        if not characters:
            raise ProviderError("请先分析视频并生成角色 Prompt。")
        character = next(
            (item for item in characters if item.get("id") == character_id),
            characters[0] if character_id is None else None,
        )
        if character is None:
            raise ProviderError("找不到这个角色，请重新分析视频角色。")
        if not character.get("prompt_approved"):
            raise ProviderError("请先确认这个角色的参考图 Prompt。")
        asset_id = uuid4().hex
        target = (
            project_dir(project_id)
            / "images"
            / "characters"
            / f"{character['id']}-reference-{asset_id}.png"
        )
        generate_image(
            self._settings(),
            str(character.get("prompt", "")),
            target,
            size="1024x1024",
        )
        return self._record_character_reference(
            project, characters, character, target, "generated"
        )

    def generate_shot_frame(self, project_id: str, shot_id: str) -> dict[str, Any]:
        project, shot = self._required_shot(project_id, shot_id)
        characters = self._project_characters(project)
        selected_ids = shot.get("selected_character_ids") or []
        if not selected_ids and len(characters) == 1:
            selected_ids = [characters[0].get("id")]
        selected = [item for item in characters if item.get("id") in selected_ids]
        if not selected:
            raise ProviderError("请先为这个镜头选择角色。")
        missing = [
            item.get("role_name", "角色")
            for item in selected
            if not item.get("reference_image") or not item.get("reference_approved")
        ]
        if missing:
            raise ProviderError("请先为这些角色选择最终定妆照：" + "、".join(missing))
        frame_prompt = str(shot.get("frame_prompt") or "").strip()
        if not frame_prompt:
            raise ProviderError("请先生成或填写这个镜头的首帧 Prompt。")
        target = project_dir(project_id) / "images" / f"{shot_id}-first-frame.png"
        ratio = float(project.get("aspect_ratio") or 9 / 16)
        if ratio >= 1.55:
            image_size = "1792x1024"
        elif ratio <= 0.78:
            image_size = "1024x1792"
        else:
            image_size = "1024x1024"
        reference_images = [str(item["reference_image"]) for item in selected]
        if len(reference_images) == 1:
            reference_image = reference_images[0]
        else:
            reference_image = str(
                self._make_contact_sheet(
                    reference_images,
                    project_dir(project_id)
                    / "images"
                    / "characters"
                    / f"{shot_id}-reference-sheet.png",
                    [f"Reference {index + 1:02d}" for index in range(len(selected))],
                )
            )
        reference_guide = "\n".join(
            f"Reference {index + 1:02d} 对应 {item.get('role_name', '角色')}。"
            for index, item in enumerate(selected)
        )
        generate_image(
            self._settings(),
            f"{frame_prompt}\n角色参考图对应关系：\n{reference_guide}",
            target,
            reference_image=reference_image,
            size=image_size,
        )
        self.store.update_shot(
            project_id,
            shot_id,
            {
                "generated_frame": str(target),
                "generated_frame_size": image_size,
                "video_prompt_approved": False,
                "status": "frame_generated",
            },
        )
        return self._required_project(project_id)

    async def generate_shot_video(
        self, project_id: str, shot_id: str, ratio: str = "adaptive"
    ) -> dict[str, Any]:
        project, shot = self._required_shot(project_id, shot_id)
        if not shot.get("generated_frame"):
            raise ProviderError("请先生成这个镜头的新首帧。")
        prompt = shot.get("video_prompt", "").strip()
        if not prompt:
            raise ProviderError("Wan 视频 Prompt 不能为空。")
        generation_duration = self.initialize_video_generation_duration(shot)
        dialogue_lines = [
            line
            for line in shot.get("dialogue_lines", [])
            if str(line.get("text", "")).strip()
        ]
        if dialogue_lines:
            formatted_lines = []
            for line in dialogue_lines:
                text = str(line.get("text", "")).strip()
                speaker = str(line.get("speaker_label", "")).strip()
                formatted_lines.append(
                    f'{speaker}：“{text}”' if speaker else f'“{text}”'
                )
            prompt += (
                "\n人物对白（每行由指定角色说出，仅使用这些台词，不使用原片对白）：\n"
                + "\n".join(formatted_lines)
            )
        elif shot.get("new_dialogue"):
            prompt += (
                "\n人物对白（仅使用这些新对白，不使用原片对白）：\n"
                + "\n".join(
                    f'“{line.strip()}”'
                    for line in str(shot["new_dialogue"]).splitlines()
                    if line.strip()
                )
            )
        else:
            prompt += "\n无台词、无背景音乐、无特效音效、无字幕、无画面文字。"
        prompt += (
            "\n对白显示规则：人物对白只通过语音呈现；不要在画面中生成对白字幕、"
            "台词文字或任何同步显示的对白文本。"
        )
        self.store.update_shot(
            project_id,
            shot_id,
            {
                "submitted_video_prompt": prompt,
                "video_generation_ratio": ratio,
                "video_generation_duration": generation_duration,
                "video_generation_error": None,
                "status": "video_generating",
            },
        )
        target = Path(
            shot.get("generated_video")
            or (project_dir(project_id) / "videos" / f"{shot_id}.mp4")
        )
        staging_target = target.with_name(
            f"{target.stem}.pending-{uuid4().hex}{target.suffix}"
        )
        try:
            path, task_id = await generate_wan_video(
                self._settings(),
                prompt,
                shot["generated_frame"],
                staging_target,
                generation_duration,
                ratio=ratio,
                on_task_created=lambda task_id: self.store.update_shot(
                    project_id,
                    shot_id,
                    {"video_task_id": task_id, "status": "video_generating"},
                ),
            )
            Path(path).replace(target)
        except Exception as exc:
            staging_target.unlink(missing_ok=True)
            self.store.update_shot(
                project_id,
                shot_id,
                {
                    "status": "video_generation_failed",
                    "video_generation_error": str(exc),
                },
            )
            raise
        self.store.update_shot(
            project_id,
            shot_id,
            {
                "video_task_id": task_id,
                "generated_video": str(target),
                "video_generation_error": None,
                "status": "video_generated",
            },
        )
        return self._required_project(project_id)

    def compose_project(self, project_id: str) -> dict[str, Any]:
        project = self._required_project(project_id)
        paths = [
            shot["generated_video"]
            for shot in project.get("shots", [])
            if shot.get("generated_video")
        ]
        output = project_dir(project_id) / "final" / "final-video.mp4"
        subtitle_path = None
        subtitle_text = str(project.get("subtitle_text", "")).strip()
        if subtitle_text:
            subtitle_path = project_dir(project_id) / "final" / "captions.srt"
            subtitle_path.parent.mkdir(parents=True, exist_ok=True)
            subtitle_path.write_text(subtitle_text, encoding="utf-8")
        result = compose_videos(
            paths,
            output,
            float(project.get("aspect_ratio") or 9 / 16),
            ffmpeg=self._settings()["ffmpeg_path"],
            ffprobe=self._settings()["ffprobe_path"],
            bgm_path=project.get("bgm_path"),
            sfx_path=project.get("sfx_path"),
            subtitle_path=subtitle_path,
        )
        project["output_video"] = str(result)
        project["composition_settings"] = {
            "aspect_ratio": float(project.get("aspect_ratio") or 9 / 16),
            "bgm_path": project.get("bgm_path"),
            "sfx_path": project.get("sfx_path"),
            "subtitle_path": str(subtitle_path) if subtitle_path else None,
        }
        project["status"] = "composed"
        return self.store.save_project(project)

    def _required_project(self, project_id: str) -> dict[str, Any]:
        project = self.store.get_project(project_id)
        if project is None:
            raise ProviderError("找不到这个项目。")
        return project

    def _required_shot(
        self, project_id: str, shot_id: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        project = self._required_project(project_id)
        shot = next(
            (s for s in project.get("shots", []) if s.get("id") == shot_id),
            None,
        )
        if shot is None:
            raise ProviderError("找不到这个镜头。")
        return project, shot

    @staticmethod
    def _normalize_segments(raw: dict[str, Any]) -> list[dict[str, Any]]:
        value: Any = raw
        if isinstance(raw.get("data"), dict):
            value = raw["data"]
        elif isinstance(raw.get("output"), dict):
            value = raw["output"]
        if isinstance(value, dict) and value.get("segments"):
            segments = value["segments"]
        else:
            raw_text = value.get("raw_text") if isinstance(value, dict) else None
            if raw_text:
                try:
                    parsed = json.loads(raw_text)
                    segments = parsed if isinstance(parsed, list) else []
                except json.JSONDecodeError:
                    segments = []
            else:
                segments = []
        normalized = []
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            start_value = segment.get("start", segment.get("Start"))
            end_value = segment.get("end", segment.get("End"))
            normalized.append(
                {
                    "start": float(start_value or 0),
                    "end": float(end_value or 0),
                    "has_timestamps": start_value is not None and end_value is not None,
                    "speaker": str(
                        segment.get("speaker_id", segment.get("Speaker", ""))
                    ),
                    "text": str(segment.get("text", segment.get("Content", ""))).strip(),
                }
            )
        if not normalized and isinstance(value, dict) and value.get("text"):
            normalized.append(
                {
                    "start": 0.0,
                    "end": 0.0,
                    "has_timestamps": False,
                    "speaker": "",
                    "text": str(value["text"]).strip(),
                }
            )
        return normalized

    @staticmethod
    def _apply_transcript_to_shots(project: dict[str, Any]) -> None:
        segments = project.get("transcript_segments", [])
        refinements = project.get("transcript_refinements", {})
        shots = project.get("shots", [])
        for shot in project.get("shots", []):
            start = float(shot.get("start", 0))
            end = float(shot.get("end", 0))
            matched = []
            alignment_warning = False
            shot_id = str(shot.get("id", ""))
            scoped_segments = [
                segment for segment in segments if segment.get("shot_id") == shot_id
            ]
            has_refinement = shot_id in refinements or bool(scoped_segments)
            source_segments = (
                refinements.get(shot_id, scoped_segments)
                if has_refinement
                else segments
            )
            for segment in source_segments:
                seg_start = float(segment.get("start", 0))
                seg_end = float(segment.get("end", 0))
                scoped_to_shot = segment.get("shot_id") == shot_id
                has_timestamps = segment.get("has_timestamps", True)
                overlaps = seg_start < end and seg_end > start
                if scoped_to_shot or overlaps or not has_timestamps:
                    text = segment.get("text", "")
                    if text:
                        if not has_refinement and (
                            (not has_timestamps and len(shots) > 1)
                            or (
                                has_timestamps
                                and (seg_start < start - 0.05 or seg_end > end + 0.05)
                            )
                        ):
                            # Do not copy a sentence spanning scene cuts into
                            # each overlapping shot; its words cannot be timed
                            # from one broad ASR segment.
                            alignment_warning = True
                            continue
                        if has_timestamps and seg_end > seg_start:
                            matched.append(
                                f"[{seg_start:.2f}–{seg_end:.2f}s] {text}"
                            )
                        else:
                            matched.append(text)
            transcript = "\n".join(matched)
            if transcript != shot.get("original_dialogue", ""):
                shot["video_prompt_approved"] = False
            shot["original_dialogue"] = transcript
            if not shot.get("dialogue_lines_initialized"):
                Workflow.initialize_shot_dialogue_lines(shot)
            shot["dialogue_alignment_warning"] = alignment_warning
            shot["dialogue_refined"] = has_refinement and bool(transcript)
            if has_refinement:
                shot["dialogue_refinement_error"] = None
