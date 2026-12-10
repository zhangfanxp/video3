from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DATA_ROOT


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class ProjectStore:
    def __init__(self, data_root: Path = DATA_ROOT) -> None:
        self.data_root = data_root
        self.data_root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_root / "workspace.sqlite3"
        self._lock = threading.RLock()
        with self._connect() as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def create_project(
        self,
        name: str,
        source_video: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        project_id = uuid.uuid4().hex[:12]
        folder = self.data_root / "projects" / project_id
        folder.mkdir(parents=True, exist_ok=True)
        project: dict[str, Any] = {
            "id": project_id,
            "name": name.strip() or "未命名项目",
            "source_video": source_video,
            "cover_image": None,
            "duration": 0.0,
            "width": 0,
            "height": 0,
            "created_at": _now(),
            "updated_at": _now(),
            "folder": str(folder),
            "shots": [],
            "transcript_segments": [],
            "transcript_text": "",
            "character_prompt": "",
            "character_prompt_approved": False,
            "character_reference": None,
            "character_reference_approved": False,
            "characters": [],
            "character_analysis": None,
            "story_summary": "",
            "output_video": None,
            "status": "uploaded" if source_video else "draft",
        }
        if metadata:
            project.update(metadata)
        self.save_project(project)
        return project

    def save_project(self, project: dict[str, Any]) -> dict[str, Any]:
        project = json.loads(json.dumps(project, ensure_ascii=False))
        project.setdefault("characters", [])
        project.setdefault("character_analysis", None)
        project["updated_at"] = _now()
        with self._lock, self._connect() as db:
            db.execute(
                """
                INSERT INTO projects (id, name, created_at, updated_at, payload)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    updated_at=excluded.updated_at,
                    payload=excluded.payload
                """,
                (
                    project["id"],
                    project["name"],
                    project.get("created_at", _now()),
                    project["updated_at"],
                    json.dumps(project, ensure_ascii=False),
                ),
            )
            self._write_project_files(project)
        return project

    @staticmethod
    def _write_json(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(path.suffix + ".tmp")
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temp_path.replace(path)

    def _write_project_files(self, project: dict[str, Any]) -> None:
        """Mirror editable project state and each workflow stage to local JSON files."""
        folder = Path(
            project.get("folder")
            or self.data_root / "projects" / str(project["id"])
        )
        folder.mkdir(parents=True, exist_ok=True)
        project["folder"] = str(folder)
        self._write_json(folder / "project.json", project)

        shots = project.get("shots", [])
        self._write_json(
            folder / "analysis" / "scenes.json",
            {
                "project_id": project["id"],
                "updated_at": project["updated_at"],
                "scenes": [
                    {
                        key: shot.get(key)
                        for key in (
                            "id",
                            "index",
                            "name",
                            "start",
                            "end",
                            "duration",
                            "source_clip",
                            "source_frame",
                            "selected_character_ids",
                            "status",
                        )
                    }
                    for shot in shots
                ],
            },
        )
        self._write_json(
            folder / "transcript" / "transcript.json",
            {
                "project_id": project["id"],
                "updated_at": project["updated_at"],
                "text": project.get("transcript_text", ""),
                "segments": project.get("transcript_segments", []),
                "raw_response": project.get("transcript_raw"),
            },
        )
        self._write_json(
            folder / "prompts" / "character.json",
            {
                "project_id": project["id"],
                "updated_at": project["updated_at"],
                "story_summary": project.get("story_summary", ""),
                "analysis": project.get("character_analysis"),
                "characters": project.get("characters", []),
                "character_prompt": project.get("character_prompt", ""),
                "character_prompt_approved": project.get(
                    "character_prompt_approved", False
                ),
                "character_reference": project.get("character_reference"),
                "character_reference_approved": project.get(
                    "character_reference_approved", False
                ),
            },
        )

        prompt_dir = folder / "prompts" / "shots"
        for shot in shots:
            shot_id = str(shot.get("id", "shot"))
            safe_id = "".join(
                char for char in shot_id if char.isalnum() or char in "-_"
            ) or "shot"
            self._write_json(
                prompt_dir / f"{safe_id}.json",
                {
                    "project_id": project["id"],
                    "shot_id": shot_id,
                    "updated_at": project["updated_at"],
                    "scene": {
                        "name": shot.get("name", ""),
                        "start": shot.get("start"),
                        "end": shot.get("end"),
                        "duration": shot.get("duration"),
                        "source_clip": shot.get("source_clip"),
                        "source_frame": shot.get("source_frame"),
                    },
                    "image_generation": {
                        "prompt": shot.get("frame_prompt", ""),
                        "size": shot.get("generated_frame_size"),
                        "image_path": shot.get("generated_frame"),
                    },
                    "video_analysis": {
                        "scene_summary": shot.get("scene_summary", ""),
                        "original_dialogue": shot.get("original_dialogue", ""),
                        "dialogue_alignment_warning": shot.get(
                            "dialogue_alignment_warning", False
                        ),
                    },
                    "video_generation": {
                        "new_dialogue": shot.get("new_dialogue", ""),
                        "dialogue_lines": shot.get("dialogue_lines", []),
                        "prompt": shot.get("video_prompt", ""),
                        "submitted_prompt": shot.get(
                            "submitted_video_prompt", ""
                        ),
                        "ratio": shot.get("video_generation_ratio"),
                        "duration": shot.get("video_generation_duration"),
                        "prompt_approved": shot.get(
                            "video_prompt_approved", False
                        ),
                        "task_id": shot.get("video_task_id"),
                        "status": shot.get("status"),
                        "error": shot.get("video_generation_error"),
                        "video_path": shot.get("generated_video"),
                    },
                },
            )

        self._write_json(
            folder / "final" / "composition.json",
            {
                "project_id": project["id"],
                "updated_at": project["updated_at"],
                "shot_videos": [
                    shot.get("generated_video")
                    for shot in shots
                    if shot.get("generated_video")
                ],
                "background_music": project.get("bgm_path"),
                "sound_effects": project.get("sfx_path"),
                "subtitle_text": project.get("subtitle_text", ""),
                "subtitle_file": project.get("composition_settings", {}).get(
                    "subtitle_path"
                ),
                "settings": project.get("composition_settings", {}),
                "output_video": project.get("output_video"),
                "status": project.get("status"),
            },
        )

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as db:
            row = db.execute(
                "SELECT payload FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as db:
            rows = db.execute(
                "SELECT payload FROM projects ORDER BY updated_at DESC"
            ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def update_project(
        self, project_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        project = self.get_project(project_id)
        if project is None:
            return None
        project.update(updates)
        return self.save_project(project)

    def update_shot(
        self, project_id: str, shot_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        project = self.get_project(project_id)
        if project is None:
            return None
        for shot in project.get("shots", []):
            if shot.get("id") == shot_id:
                shot.update(updates)
                self.save_project(project)
                return shot
        return None

    def delete_project(self, project_id: str) -> None:
        projects_root = (self.data_root / "projects").resolve()
        folder = self.data_root / "projects" / str(project_id)
        resolved_folder = folder.resolve()
        if resolved_folder.parent != projects_root:
            raise ValueError("项目路径无效，拒绝删除项目目录。")

        with self._lock:
            if folder.is_symlink():
                folder.unlink()
            elif folder.exists():
                shutil.rmtree(folder)
            with self._connect() as db:
                db.execute("DELETE FROM projects WHERE id = ?", (project_id,))
