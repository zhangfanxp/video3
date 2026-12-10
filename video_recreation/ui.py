from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from nicegui import app, ui
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from .config import (
    DATA_ROOT,
    PROJECT_ROOT,
    authenticate_user,
    create_user,
    delete_user,
    get_user,
    load_users,
    load_settings,
    project_dir,
    save_settings,
    update_user_password,
)
from .providers import ProviderError, test_service_connections
from .store import ProjectStore
from .workflow import Workflow


store = ProjectStore()


def _current_username() -> str:
    return str(app.storage.user.get("username") or "admin")


class _UserWorkflow:
    """Bind each workflow operation to the account that initiated it."""

    def __getattr__(self, name: str) -> Any:
        return getattr(Workflow(store, _current_username()), name)


workflow = _UserWorkflow()


class LoginRequiredMiddleware(BaseHTTPMiddleware):
    """Protect local project media served directly by FastAPI."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        path = request.url.path
        if path == "/login" or path.startswith("/_nicegui"):
            return await call_next(request)

        session_id = request.session.get("id")
        user_storage = app.storage._users.get(session_id) if session_id else None
        if (
            user_storage
            and user_storage.get("authenticated")
            and get_user(str(user_storage.get("username") or ""))
        ):
            return await call_next(request)

        return RedirectResponse("/login", status_code=303)


def _is_authenticated() -> bool:
    username = str(app.storage.user.get("username") or "")
    return bool(app.storage.user.get("authenticated") and get_user(username))


def _is_admin() -> bool:
    user = get_user(_current_username())
    return bool(_is_authenticated() and user and user.get("is_admin"))


def _require_login() -> bool:
    if _is_authenticated():
        return True
    ui.navigate.to("/login")
    return False


def _logout() -> None:
    app.storage.user.clear()
    ui.navigate.to("/login")

STYLE = """
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Noto+Sans+SC:wght@400;500;600;700&display=swap');
:root { --bg: #090b12; --panel: #111520; --panel2: #151b28; --line: rgba(154,168,196,.13); --text: #edf1f8; --muted: #8b95a8; --accent: #a78bfa; --cyan: #67e8f9; }
body, .q-page { background: var(--bg) !important; color: var(--text) !important; font-family: 'DM Sans','Noto Sans SC',sans-serif !important; }
.q-header { background: rgba(9,11,18,.88) !important; border-bottom: 1px solid var(--line); backdrop-filter: blur(18px); }
.q-drawer { background: #0c1019 !important; border-right: 1px solid var(--line) !important; }
.q-card, .surface { background: linear-gradient(150deg, rgba(21,27,40,.98), rgba(15,19,29,.98)) !important; border: 1px solid var(--line) !important; border-radius: 20px !important; box-shadow: 0 18px 45px rgba(0,0,0,.17); }
.hero-surface { background: radial-gradient(ellipse at 83% 18%, rgba(129,88,246,.22), transparent 34%), radial-gradient(ellipse at 12% 82%, rgba(34,211,238,.10), transparent 35%), linear-gradient(145deg,#151b2b,#0f131e) !important; border: 1px solid rgba(167,139,250,.22) !important; border-radius: 26px !important; }
.section-title { font-size: 21px; line-height: 1.25; letter-spacing: -.025em; font-weight: 700; color: #f5f7fb; }
.eyebrow { color: var(--accent); font-size: 11px; text-transform: uppercase; letter-spacing: .18em; font-weight: 700; }
.muted { color: var(--muted) !important; }
.metric { background: rgba(255,255,255,.025); border: 1px solid var(--line); border-radius: 16px; }
.q-btn { border-radius: 12px !important; font-weight: 600 !important; letter-spacing: 0 !important; }
.q-field--outlined .q-field__control:before { border-color: rgba(154,168,196,.19) !important; }
.q-field__native, .q-field__input, .q-field__label { color: var(--text) !important; }
.q-tab { color: #9ca7b9 !important; }
.q-tab--active { color: #c4b5fd !important; }
.q-tabs__indicator { background: #a78bfa !important; }
.q-separator { background: var(--line) !important; }
.q-expansion-item { border-radius: 18px !important; }
.shot-tabs .q-tabs__content { gap: 8px; }
.shot-tabs .q-tab { flex: 0 0 auto; min-width: 132px; max-width: 230px; min-height: 62px; padding: 8px 14px; border: 1px solid var(--line); border-radius: 14px; background: rgba(255,255,255,.035); color: var(--muted) !important; }
.shot-tabs .q-tab--active { border-color: rgba(167,139,250,.58); background: rgba(139,92,246,.16); color: #f5f3ff !important; }
.shot-tabs .q-tabs__indicator { display: none; }
.shot-tabs .q-tab__label { white-space: normal; text-align: left; font-weight: 600; }
.shot-tabs .shot-generated .q-icon { color: #4ade80 !important; }
.shot-tabs .q-tabs__arrow { display: none; }
.shot-nav-button { width: 46px; height: 46px; min-width: 46px !important; background: rgba(255,255,255,.04) !important; border: 1px solid var(--line); }
.media-frame { background: #080a10; border: 1px solid var(--line); border-radius: 14px; overflow: hidden; }
.shot-media-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px; width: 100%; align-items: start; }
.shot-media-item { min-width: 0; }
.project-cover { height: 220px; background: #080a10; }
.project-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 20px; }
.prompt-box textarea { line-height: 1.65 !important; }
.frame-prompt-box .q-field__control { min-height: 12rem !important; }
.frame-prompt-box textarea { min-height: 10rem !important; line-height: 1.65 !important; }
.drop-zone .q-uploader { width: 100% !important; background: transparent !important; border: 1px dashed rgba(167,139,250,.45) !important; border-radius: 16px !important; }
.q-notification { border: 1px solid var(--line); border-radius: 14px; }
a { color: #c4b5fd; }
@media (max-width: 1023px) { .project-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 1023px) { .shot-media-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 639px) { .project-grid, .shot-media-grid { grid-template-columns: minmax(0, 1fr); } }
</style>
"""


def _media_url(path_value: str | None) -> str | None:
    if not path_value:
        return None
    path = Path(path_value).expanduser().resolve()
    roots = [
        ((DATA_ROOT / "projects").resolve(), "/local-media"),
        ((PROJECT_ROOT / "output").resolve(), "/existing-output"),
    ]
    for root, route in roots:
        try:
            relative = path.relative_to(root)
            return f"{route}/{quote(relative.as_posix())}"
        except ValueError:
            continue
    return None


def _shot_video_is_generated(shot: dict[str, Any]) -> bool:
    video_path = shot.get("generated_video")
    return bool(video_path and Path(str(video_path)).is_file())


def _ordered_characters(project: dict[str, Any]) -> list[dict[str, Any]]:
    gender_order = {"male": 0, "female": 1, "unknown": 2}
    return sorted(
        workflow._project_characters(project),
        key=lambda item: (
            int(item.get("role_rank", 1)),
            gender_order.get(str(item.get("gender", "unknown")), 2),
        ),
    )


def _primary_characters(characters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    primary: list[dict[str, Any]] = []
    for character in characters:
        try:
            role_rank = int(character.get("role_rank", 1))
        except (TypeError, ValueError):
            role_rank = 1
        if role_rank == 1:
            primary.append(character)
    return primary or characters[:1]


def _character_has_reference(character: dict[str, Any]) -> bool:
    return any(
        image.get("path") and Path(str(image["path"])).is_file()
        for image in character.get("reference_images", [])
        if isinstance(image, dict)
    )


def _character_has_final_reference(character: dict[str, Any]) -> bool:
    if not character.get("reference_approved"):
        return False
    final_id = str(character.get("final_reference_id") or "")
    if not final_id:
        return False
    final_image = next(
        (
            image
            for image in character.get("reference_images", [])
            if isinstance(image, dict) and str(image.get("id") or "") == final_id
        ),
        None,
    )
    return bool(
        final_image
        and final_image.get("path")
        and Path(str(final_image["path"])).is_file()
    )


def _dialogue_speaker_options(project: dict[str, Any]) -> dict[str, str]:
    characters = _ordered_characters(project)

    def role_rank(character: dict[str, Any]) -> int:
        try:
            return int(character.get("role_rank", 1))
        except (TypeError, ValueError):
            return 1

    male_lead = next(
        (item for item in characters if item.get("gender") == "male" and role_rank(item) == 1),
        None,
    )
    female_lead = next(
        (item for item in characters if item.get("gender") == "female" and role_rank(item) == 1),
        None,
    )
    options: dict[str, str] = {}
    if male_lead:
        options[str(male_lead.get("id"))] = "男主1"
    else:
        options["builtin:male_lead_1"] = "男主1"
    if female_lead:
        options[str(female_lead.get("id"))] = "女主1"
    else:
        options["builtin:female_lead_1"] = "女主1"
    for character in characters:
        character_id = str(character.get("id", ""))
        if character_id and character_id not in options:
            options[character_id] = str(character.get("role_name", "其他角色"))
    return options


def _shell(active: str = "projects") -> None:
    ui.add_head_html(STYLE)
    with ui.header().classes("items-center justify-between px-6 h-16"):
        with ui.row().classes("items-center gap-3 cursor-pointer"):
            with ui.element("div").classes(
                "w-9 h-9 rounded-xl flex items-center justify-center"
            ).style(
                "background:linear-gradient(140deg,#a78bfa,#67e8f9);color:#090b12;font-weight:900"
            ):
                ui.label("C")
            with ui.column().classes("gap-0"):
                ui.label("CUTSCENE").classes("text-sm font-bold tracking-[.18em]")
                ui.label("VIDEO WORKBENCH").classes("text-[9px] tracking-[.2em] muted")
        with ui.row().classes("items-center gap-2"):
            ui.button(
                "项目",
                icon="movie",
                on_click=lambda: ui.navigate.to("/"),
            ).props("flat").classes("text-slate-300")
            ui.button(
                "服务设置",
                icon="tune",
                on_click=lambda: ui.navigate.to("/settings"),
            ).props("flat").classes("text-slate-300")
            if _is_admin():
                ui.button(
                    "账号管理",
                    icon="manage_accounts",
                    on_click=lambda: ui.navigate.to("/accounts"),
                ).props("flat").classes("text-slate-300")
            ui.button("退出登录", icon="logout", on_click=_logout).props(
                "flat"
            ).classes("text-slate-300")


def _notify_error(error: Exception) -> None:
    ui.notify(str(error), type="negative", position="top")


def _show_completion_dialog(
    title: str,
    message: str,
    on_acknowledge: Callable[[], None] | None = None,
    acknowledge_label: str = "知道了",
) -> None:
    with ui.dialog().props("persistent") as dialog:
        with ui.card().classes("surface w-full max-w-lg p-6 gap-4").style(
            "width:min(90vw,32rem)"
        ):
            with ui.row().classes("items-center gap-3"):
                has_warning = "未完成" in title
                ui.icon(
                    "warning_amber" if has_warning else "task_alt", size="30px"
                ).classes("text-amber-4" if has_warning else "text-green-4")
                with ui.column().classes("gap-1"):
                    ui.label("处理结果").classes("eyebrow")
                    ui.label(title).classes("section-title")
            ui.label(message).classes("text-sm muted whitespace-pre-line")

            def acknowledge() -> None:
                dialog.close()
                if on_acknowledge:
                    on_acknowledge()

            ui.button(acknowledge_label, icon="check", on_click=acknowledge).props(
                "unelevated color=deep-purple-5"
            ).classes("self-end")
    dialog.open()


async def _run_with_feedback(
    progress_message: str,
    completion_title: str | Callable[[Any], str],
    operation: Callable[[], Awaitable[Any]],
    completion_message: Callable[[Any], str] | str,
    on_acknowledge: Callable[[], None] | None = None,
    acknowledge_label: str = "知道了",
    on_progress_ready: Callable[[Callable[[str], Any]], None] | None = None,
) -> Any | None:
    """Show a blocking progress layer and a detailed completion dialog."""
    with ui.dialog().props(
        "persistent no-esc-dismiss no-backdrop-dismiss"
    ) as progress_dialog:
        with ui.card().classes("surface p-7 items-center gap-4").style(
            "width:min(85vw,22rem)"
        ):
            ui.spinner("dots", size="46px", color="deep-purple-3")
            progress_label = ui.label(progress_message).classes(
                "text-base font-semibold text-center"
            )
            ui.label("请保持页面打开；处理中无法操作其他页面。").classes(
                "text-sm muted text-center"
            )

    progress_dialog.open()
    if on_progress_ready:
        on_progress_ready(progress_label.set_text)
    # Give the browser a chance to paint the overlay before starting CPU or network work.
    await asyncio.sleep(0.12)
    try:
        result = await operation()
    except Exception as exc:
        progress_dialog.close()
        _notify_error(exc)
        return None

    progress_dialog.close()
    message = completion_message(result) if callable(completion_message) else completion_message
    title = completion_title(result) if callable(completion_title) else completion_title
    _show_completion_dialog(title, message, on_acknowledge, acknowledge_label)
    return result


def _reload() -> None:
    ui.navigate.reload()


async def _run_auto_preparation_steps(
    project_id: str, set_progress: Callable[[str], Any]
) -> dict[str, Any]:
    completed: list[str] = []
    issues: list[str] = []
    project = store.get_project(project_id) or {}

    def save_state(status: str, stage: str) -> None:
        store.update_project(
            project_id,
            {
                "auto_preparation": {
                    "status": status,
                    "stage": stage,
                    "completed": list(completed),
                    "issues": list(issues),
                }
            },
        )

    shots = project.get("shots", [])
    if shots:
        completed.append(f"沿用已拆分的 {len(shots)} 个镜头")
    else:
        save_state("running", "scene_detection")
        set_progress("正在拆镜（第 1/4 步）…")
        try:
            project = await asyncio.to_thread(workflow.detect_project_scenes, project_id)
            shots = project.get("shots", [])
            if not shots:
                issues.append("拆镜：没有检测到有效镜头。")
                save_state("failed", "scene_detection")
                return {"project": project, "completed": completed, "issues": issues}
            completed.append(f"拆分 {len(shots)} 个镜头")
        except Exception as exc:
            issues.append(f"拆镜：{exc}")
            save_state("failed", "scene_detection")
            return {
                "project": store.get_project(project_id) or {},
                "completed": completed,
                "issues": issues,
            }

    project = store.get_project(project_id) or project
    shots = project.get("shots", [])
    assets_complete = bool(shots) and all(
        shot.get("source_clip")
        and Path(str(shot["source_clip"])).is_file()
        and shot.get("source_frame")
        and Path(str(shot["source_frame"])).is_file()
        for shot in shots
    )
    if assets_complete:
        completed.append("沿用已提取的镜头片段和候选首帧")
    else:
        save_state("running", "extracting_assets")
        set_progress("正在提取镜头片段和候选首帧（第 2/4 步）…")
        try:
            project = await asyncio.to_thread(workflow.extract_project_assets, project_id)
            shots = project.get("shots", [])
            clips = sum(bool(shot.get("source_clip")) for shot in shots)
            frames = sum(bool(shot.get("source_frame")) for shot in shots)
            completed.append(f"提取 {clips} 段片段和 {frames} 张候选首帧")
        except Exception as exc:
            issues.append(f"素材提取：{exc}")
            project = store.get_project(project_id) or project

    project = store.get_project(project_id) or project
    transcript_raw = project.get("transcript_raw") or {}
    transcript_complete = bool(
        project.get("transcript_text")
        or project.get("transcript_segments")
        or transcript_raw.get("mode") == "per_scene"
    )
    if transcript_complete:
        completed.append("沿用已有的 ASR 转写")
    else:
        save_state("running", "transcribing")
        set_progress("正在逐镜进行 VibeVoice-ASR 转写（第 3/4 步）…")
        try:
            project = await workflow.transcribe_project(
                project_id,
                progress_callback=lambda current, total: set_progress(
                    f"正在逐镜进行 VibeVoice-ASR 转写（第 3/4 步，{current}/{total}）…"
                ),
            )
            completed.append(
                f"ASR 整理出 {len(project.get('transcript_segments', []))} 条对白片段"
            )
        except Exception as exc:
            issues.append(f"ASR 转写：{exc}")
            project = store.get_project(project_id) or project

    project = store.get_project(project_id) or project
    has_characters = bool(project.get("characters"))
    if has_characters:
        completed.append(f"沿用已分析的 {len(project['characters'])} 位角色")
    else:
        has_frames = any(
            shot.get("source_frame") and Path(str(shot["source_frame"])).is_file()
            for shot in project.get("shots", [])
        )
        if has_frames:
            save_state("running", "analyzing_characters")
            set_progress("正在分析主要角色（第 4/4 步）…")
            try:
                analysis = await asyncio.to_thread(
                    workflow.analyze_main_characters, project_id
                )
                completed.append(f"分析出 {analysis.get('count', 0)} 位主要角色")
            except Exception as exc:
                issues.append(f"角色分析：{exc}")
        else:
            issues.append("角色分析：没有可用的候选首帧，请先完成素材提取。")

    save_state("partial" if issues else "completed", "complete")

    return {
        "project": store.get_project(project_id) or project,
        "completed": completed,
        "issues": issues,
    }


_ACTIVE_AUTO_PREPARATIONS: set[str] = set()


async def _auto_prepare_uploaded_project(
    project_id: str, set_progress: Callable[[str], Any]
) -> dict[str, Any]:
    if project_id in _ACTIVE_AUTO_PREPARATIONS:
        return {
            "project": store.get_project(project_id) or {},
            "completed": [],
            "issues": ["这个项目的自动前处理已在另一个页面执行中。"],
        }
    _ACTIVE_AUTO_PREPARATIONS.add(project_id)
    try:
        return await _run_auto_preparation_steps(project_id, set_progress)
    finally:
        _ACTIVE_AUTO_PREPARATIONS.discard(project_id)


def _auto_preparation_summary(result: dict[str, Any]) -> str:
    completed = result.get("completed", [])
    issues = result.get("issues", [])
    lines = []
    if completed:
        lines.append(f"已完成：{'；'.join(completed)}。")
    if issues:
        lines.append(
            "待处理："
            + "；".join(str(issue)[:220] for issue in issues)
            + "。可再次运行自动前处理，系统会沿用已完成步骤。"
        )
    elif not completed:
        lines.append("前处理已完成，没有需要重跑的步骤。")
    else:
        lines.append("前处理已完成，可以检查镜头、转写和角色分析结果。")
    return "\n".join(lines)


def _status_label(status: str) -> tuple[str, str]:
    labels = {
        "draft": ("草稿", "grey-7"),
        "uploaded": ("已上传", "blue-5"),
        "scenes_detected": ("已拆镜", "cyan-5"),
        "assets_ready": ("素材就绪", "teal-5"),
        "transcribed": ("已转写", "purple-4"),
        "composed": ("已合成", "green-5"),
    }
    return labels.get(status, (status or "进行中", "deep-purple-4"))


def _status_pill(status: str) -> None:
    label, color = _status_label(status)
    ui.badge(label, color=color, text_color="white").classes("rounded-full px-3 py-1")


def _confirm_delete_project(project_id: str, project_name: str) -> None:
    with ui.dialog().props("persistent") as dialog:
        with ui.card().classes("surface w-full max-w-lg p-6 gap-4").style(
            "width:min(90vw,34rem)"
        ):
            with ui.row().classes("items-center gap-3"):
                ui.icon("warning_amber", size="30px").classes("text-red-4")
                with ui.column().classes("gap-1"):
                    ui.label("永久删除项目").classes("eyebrow")
                    ui.label(f"确定删除「{project_name}」吗？").classes("section-title")
            ui.label(
                "删除后，项目记录和项目文件夹中的原视频、首帧图片、生成素材及其他文件都会从本机移除。此操作不可撤销，删除后无法恢复。"
            ).classes("text-sm muted whitespace-pre-line")

            async def delete_project() -> None:
                confirm_button.disable()
                cancel_button.disable()
                confirm_button.props("loading")
                await asyncio.sleep(0.1)
                try:
                    await asyncio.to_thread(store.delete_project, project_id)
                except Exception as exc:
                    dialog.close()
                    _notify_error(exc)
                    return
                dialog.close()
                ui.notify("项目及相关文件已永久删除", type="positive", position="top")
                ui.navigate.reload()

            with ui.row().classes("w-full justify-end gap-2"):
                cancel_button = ui.button("取消", on_click=dialog.close).props(
                    "flat color=grey-5"
                )
                confirm_button = ui.button(
                    "永久删除项目", icon="delete_forever", on_click=delete_project
                ).props("unelevated color=red-7")
    dialog.open()


def _project_card(project: dict[str, Any]) -> None:
    with ui.card().classes("project-card surface w-full p-0 overflow-hidden hover:brightness-110 transition"):
        cover_url = _media_url(project.get("cover_image"))
        with ui.element("div").classes("project-cover relative w-full"):
            if cover_url:
                ui.image(cover_url).classes("w-full h-full").style(
                    "object-fit:contain;background:#080a10"
                )
            else:
                with ui.element("div").classes(
                    "w-full h-full flex items-center justify-center"
                ).style(
                    "background:radial-gradient(ellipse at 70% 20%,rgba(167,139,250,.22),transparent 42%),linear-gradient(145deg,#171d2d,#090b12)"
                ):
                    ui.icon("movie", size="54px").style("color:#b6a2f5")
            with ui.row().classes("absolute top-3 right-3 items-center gap-2"):
                _status_pill(project.get("status", "draft"))
                ui.button(
                    icon="delete_outline",
                    on_click=lambda pid=project["id"], name=project["name"]: _confirm_delete_project(pid, name),
                ).props('flat round dense color=red-3 title="删除项目"')
        with ui.column().classes("w-full p-4 gap-3"):
            with ui.row().classes("items-start justify-between w-full"):
                with ui.column().classes("gap-1 min-w-0"):
                    ui.label(project["name"]).classes("text-lg font-semibold truncate")
                    ui.label(
                        f"{len(project.get('shots', []))} 个镜头  ·  "
                        f"{project.get('duration', 0):.1f} 秒"
                    ).classes("text-sm muted")
            with ui.row().classes("items-center justify-between w-full"):
                ui.label(project.get("updated_at", "")[:16].replace("T", " ")).classes(
                    "text-xs muted"
                )
                ui.button(
                    "打开项目",
                    icon="arrow_forward",
                    on_click=lambda pid=project["id"]: ui.navigate.to(f"/project/{pid}"),
                ).props("unelevated color=deep-purple-5").classes("rounded-xl")


@ui.page("/login")
def login_page() -> None:
    if _is_authenticated():
        ui.navigate.to("/")
        return

    ui.add_head_html(STYLE)
    with ui.column().classes(
        "min-h-screen w-full items-center justify-center px-5 py-10"
    ):
        with ui.card().classes("surface w-full max-w-md p-7 md:p-9 gap-6"):
            with ui.column().classes("gap-1"):
                ui.label("CUTSCENE").classes(
                    "text-sm font-bold tracking-[.18em] text-purple-3"
                )
                ui.label("登录工作台").classes("section-title text-2xl mt-2")
                ui.label("登录后管理本机视频项目和生成素材。 ").classes(
                    "text-sm muted"
                )

            username = ui.input("账号", value="admin").classes("w-full")
            password = ui.input(
                "密码", password=True, password_toggle_button=True
            ).classes("w-full")
            error_label = ui.label("").classes("text-sm text-red-3")

            def authenticate() -> None:
                submitted_username = str(username.value or "").strip()
                submitted_password = str(password.value or "")
                user = authenticate_user(submitted_username, submitted_password)
                if user:
                    app.storage.user["authenticated"] = True
                    app.storage.user["username"] = user["username"]
                    app.storage.user["is_admin"] = bool(user.get("is_admin"))
                    ui.navigate.to("/")
                    return
                error_label.set_text("账号或密码不正确")

            password.on("keydown.enter", authenticate)
            ui.button("登录", icon="login", on_click=authenticate).props(
                "unelevated color=deep-purple-5"
            ).classes("w-full")


@ui.page("/")
def home_page() -> None:
    if not _require_login():
        return
    _shell()
    projects = [workflow.ensure_project_cover(p["id"]) for p in store.list_projects()]
    with ui.column().classes("max-w-7xl mx-auto w-full px-5 md:px-8 py-8 gap-7"):
        with ui.card().classes("hero-surface w-full p-6 md:p-8"):
            with ui.column().classes("w-full max-w-4xl gap-4"):
                with ui.row().classes("w-full items-center justify-between"):
                    with ui.column().classes("gap-1"):
                        ui.label("创建新项目").classes("eyebrow")
                        ui.label("上传爆款视频，开始复刻").classes(
                            "text-2xl md:text-3xl font-bold"
                        )
                ui.label(
                    "上传后自动拆镜、提取首帧、转写并分析角色；检查结果后再生成和合成新版本。"
                ).classes("muted")
                name_input = ui.input(
                    "项目名称",
                    placeholder="例如：街头小吃反转短片",
                ).classes("w-full max-w-xl")

                async def upload_video(event: Any) -> None:
                    created_project: dict[str, Any] = {}
                    progress: dict[str, Callable[[str], Any]] = {
                        "set": lambda _message: None
                    }

                    def bind_progress(set_text: Callable[[str], Any]) -> None:
                        progress["set"] = set_text

                    async def create_and_prepare() -> dict[str, Any]:
                        project = await workflow.create_from_video_upload(
                            name_input.value or Path(event.file.name).stem,
                            event.file.name,
                            event.file,
                        )
                        created_project["id"] = project["id"]
                        return await _auto_prepare_uploaded_project(
                            project["id"], progress["set"]
                        )

                    def completion(result: dict[str, Any]) -> str:
                        project = result.get("project", {})
                        completed = result.get("completed", [])
                        issues = result.get("issues", [])
                        lines = [
                            f"已创建项目「{project.get('name', '新项目')}」，并保存视频「{Path(project.get('source_video', event.file.name)).name}」。",
                            f"视频时长 {project.get('duration', 0):.1f} 秒，画面尺寸 {project.get('width', 0)} × {project.get('height', 0)}。",
                        ]
                        if completed:
                            lines.append(f"自动完成：{'；'.join(completed)}。")
                        if issues:
                            lines.append(
                                "待处理："
                                + "；".join(str(issue)[:220] for issue in issues)
                                + "。打开项目后可用对应按钮重试。"
                            )
                        else:
                            lines.append("前处理已完成，可以检查镜头、转写和角色分析结果。")
                        return "\n".join(lines)

                    def completion_title(result: dict[str, Any]) -> str:
                        if result.get("issues"):
                            return "项目已创建，部分前处理未完成"
                        return "项目已创建并完成自动前处理"

                    await _run_with_feedback(
                        "正在保存视频并启动自动前处理…",
                        completion_title,
                        create_and_prepare,
                        completion,
                        on_acknowledge=lambda: ui.navigate.to(
                            f"/project/{created_project['id']}"
                        ),
                        acknowledge_label="打开项目",
                        on_progress_ready=bind_progress,
                    )

                with ui.row().classes("w-full max-w-2xl items-center gap-3"):
                    ui.upload(
                        on_upload=upload_video,
                        auto_upload=True,
                        max_file_size=1024 * 1024 * 1024,
                    ).props(
                        "accept=video/* label=上传爆款视频，创建新项目"
                    ).classes("drop-zone flex-1")

        with ui.row().classes("w-full gap-3"):
            _metric("本机项目", str(len(projects)), "movie")
            _metric(
                "已拆镜头",
                str(sum(len(p.get("shots", [])) for p in projects)),
                "view_timeline",
            )
            _metric(
                "已完成合成",
                str(sum(1 for p in projects if p.get("output_video"))),
                "auto_awesome_motion",
            )

        with ui.row().classes("w-full items-center justify-between mt-2"):
            with ui.column().classes("gap-1"):
                ui.label("最近项目").classes("section-title")
                ui.label("项目文件、镜头 Prompt 和生成素材保存在本机 data 目录。").classes(
                    "text-sm muted"
                )
            if projects:
                ui.label(f"{len(projects)} 项").classes("text-sm muted")

        if projects:
            with ui.element("div").classes("project-grid w-full"):
                for project in projects:
                    _project_card(project)
        else:
            with ui.card().classes("surface w-full p-10 items-center text-center"):
                ui.icon("movie_edit", size="44px").classes("text-deep-purple-3")
                ui.label("还没有项目").classes("text-xl font-semibold mt-3")
                ui.label("上传视频即可创建项目并开始处理。").classes(
                    "muted mt-1"
                )


def _metric(label: str, value: str, icon: str) -> None:
    with ui.card().classes("metric flex-1 p-4 min-w-[150px]"):
        with ui.row().classes("items-center justify-between w-full"):
            with ui.column().classes("gap-1"):
                ui.label(label).classes("text-xs muted")
                ui.label(value).classes("text-2xl font-bold")
            ui.icon(icon, size="24px").classes("text-purple-3")


def _shot_field_handler(
    project_id: str,
    shot_id: str,
    field: str,
    invalidate: str | None = None,
) -> Callable[[Any], None]:
    def save(event: Any) -> None:
        updates = {field: event.value}
        if invalidate:
            updates[invalidate] = False
        project = store.get_project(project_id) or {}
        shot = next(
            (item for item in project.get("shots", []) if item.get("id") == shot_id),
            {},
        )
        if field in {"start", "end"}:
            start = float(event.value or 0) if field == "start" else float(shot.get("start", 0))
            end = float(event.value or 0) if field == "end" else float(shot.get("end", 0))
            duration = max(0.0, end - start)
            updates.update(
                {
                    "duration": duration,
                    "source_clip": None,
                    "source_frame": None,
                    "generated_frame": None,
                    "video_prompt_approved": False,
                    "status": "needs_reextract",
                }
            )
            if not shot.get("video_generation_duration_customized"):
                updates["video_generation_duration"] = (
                    workflow.normalize_video_generation_duration(None, duration)
                )
        elif field == "frame_prompt":
            updates.update(
                {
                    "generated_frame": None,
                    "video_prompt_approved": False,
                }
            )
        elif field == "selected_character_ids":
            updates.update(
                {
                    "generated_frame": None,
                    "video_prompt_approved": False,
                }
            )
        store.update_shot(project_id, shot_id, updates)

    return save


def _project_field_handler(
    project_id: str, field: str, invalidate: str | None = None
) -> Callable[[Any], None]:
    def save(event: Any) -> None:
        updates = {field: event.value}
        if invalidate:
            updates[invalidate] = False
        if field == "character_prompt":
            project = store.get_project(project_id) or {}
            project.update(
                {
                    **updates,
                    "character_reference": None,
                    "character_reference_approved": False,
                }
            )
            for shot in project.get("shots", []):
                shot.update(
                    {
                        "generated_frame": None,
                        "video_prompt_approved": False,
                    }
                )
            store.save_project(project)
        else:
            store.update_project(project_id, updates)

    return save


def _character_field_handler(
    project_id: str, character_id: str, field: str
) -> Callable[[Any], None]:
    def save(event: Any) -> None:
        try:
            workflow.update_character(project_id, character_id, field, event.value)
            if field == "gender":
                _reload()
        except Exception as exc:
            _notify_error(exc)

    return save


async def _action_analyze_characters(project_id: str) -> None:
    await _run_with_feedback(
        "正在分析主要角色并整理角色设定…",
        "主要角色分析完成",
        lambda: asyncio.to_thread(workflow.analyze_main_characters, project_id),
        lambda result: (
            f"已分析出 {result['count']} 位主要角色，并生成角色描述与参考图 Prompt。\n"
            "请在「新角色与脚本」中检查角色设定。"
        ),
        on_acknowledge=_reload,
    )


async def _action_approve_character_prompt(project_id: str, character_id: str) -> None:
    try:
        await asyncio.to_thread(
            workflow.approve_character_prompt, project_id, character_id
        )
        ui.notify("该角色 Prompt 已确认。", type="positive")
        _reload()
    except Exception as exc:
        _notify_error(exc)


async def _action_generate_character(project_id: str, character_id: str) -> None:
    def completion(project: dict[str, Any]) -> str:
        character = next(
            (item for item in _ordered_characters(project) if item.get("id") == character_id),
            {},
        )
        history = character.get("reference_images") or []
        image_path = history[-1].get("path") if history else character.get("reference_image")
        filename = Path(image_path).name if image_path else "角色参考图"
        return (
            f"已为「{character.get('role_name', '角色')}」生成并保存参考图：{filename}。\n"
            "这张新图已自动设为最终定妆照；如需改用旧图，可在「历史图片」中重新选择。"
        )

    await _run_with_feedback(
        "正在生成角色参考图…",
        "角色参考图已生成",
        lambda: asyncio.to_thread(
            workflow.generate_character_reference, project_id, character_id
        ),
        completion,
        on_acknowledge=_reload,
    )


async def _action_upload_character_reference(
    project_id: str, character_id: str, event: Any
) -> None:
    async def upload() -> dict[str, Any]:
        image_bytes = await event.file.read()
        return await asyncio.to_thread(
            workflow.upload_character_reference,
            project_id,
            character_id,
            image_bytes,
        )

    await _run_with_feedback(
        "正在保存上传的角色参考图…",
        "角色参考图已上传",
        upload,
        "这张新图已自动设为最终定妆照；如需改用旧图，可在「历史图片」中重新选择。",
        on_acknowledge=_reload,
    )


async def _action_select_character_reference(
    project_id: str, character_id: str, image_id: str
) -> None:
    try:
        await asyncio.to_thread(
            workflow.select_character_reference,
            project_id,
            character_id,
            image_id,
        )
        ui.notify("已设为最终定妆照；后续分镜首帧将使用这张图。", type="positive")
        _reload()
    except Exception as exc:
        _notify_error(exc)


def _show_character_reference_history(project_id: str, character_id: str) -> None:
    project = store.get_project(project_id)
    if project is None:
        _notify_error(ProviderError("找不到这个项目。"))
        return
    character = next(
        (
            item
            for item in _ordered_characters(project)
            if item.get("id") == character_id
        ),
        None,
    )
    if character is None:
        _notify_error(ProviderError("找不到这个角色。"))
        return
    history = list(character.get("reference_images") or [])
    final_id = character.get("final_reference_id")
    role_name = character.get("role_name", "角色")

    with ui.dialog() as dialog:
        with ui.card().classes("surface w-full max-w-5xl p-6 gap-4").style(
            "max-height:90vh;overflow-y:auto"
        ):
            with ui.row().classes("w-full items-center justify-between"):
                with ui.column().classes("gap-1"):
                    ui.label(role_name).classes("section-title")
                    ui.label("历史参考图；选择一张作为后续分镜使用的最终定妆照。").classes(
                        "text-sm muted"
                    )
                ui.button("关闭", icon="close", on_click=dialog.close).props("flat")
            if not history:
                ui.label("这个角色还没有生成或上传过参考图。").classes("muted")
            else:
                async def choose(image_id: str) -> None:
                    dialog.close()
                    await _action_select_character_reference(
                        project_id, character_id, image_id
                    )

                with ui.grid(columns=1).classes("w-full md:grid-cols-2 gap-4"):
                    for image in reversed(history):
                        image_id = str(image.get("id", ""))
                        with ui.card().classes("surface p-4 gap-3"):
                            image_url = _media_url(image.get("path"))
                            if image_url:
                                ui.image(image_url).classes(
                                    "w-full max-h-96 rounded-xl"
                                )
                            source = {
                                "generated": "AI 生成",
                                "uploaded": "用户上传",
                                "legacy": "旧版参考图",
                            }.get(str(image.get("source")), "参考图")
                            created_at = str(image.get("created_at") or "")
                            ui.label(
                                f"{source}{' · ' + created_at if created_at else ''}"
                            ).classes("text-sm muted")
                            if image_id == final_id:
                                ui.badge("最终定妆照", color="green-7")
                            else:
                                ui.button(
                                    "设为最终定妆照",
                                    icon="check",
                                    on_click=lambda iid=image_id: choose(iid),
                                ).props("unelevated color=deep-purple-5")
    dialog.open()


async def _action_draft_frame_prompt(project_id: str, shot_id: str) -> None:
    async def draft() -> str:
        prompt = await asyncio.to_thread(workflow.draft_frame_prompt, project_id, shot_id)
        store.update_shot(
            project_id,
            shot_id,
            {
                "frame_prompt": prompt,
            },
        )
        return prompt

    await _run_with_feedback(
        "正在分析镜头并起草首帧 Prompt…",
        "首帧 Prompt 草稿已生成",
        draft,
        "已生成新的场景首帧 Prompt，并填入当前镜头。",
        on_acknowledge=_reload,
    )


async def _action_generate_frame(project_id: str, shot_id: str) -> None:
    def completion(project: dict[str, Any]) -> str:
        shot = next((item for item in project.get("shots", []) if item.get("id") == shot_id), {})
        image_path = shot.get("generated_frame")
        filename = Path(image_path).name if image_path else "新场景首帧 PNG"
        return f"已为「{shot.get('name', shot_id)}」生成新场景首帧：{filename}。\n可在当前镜头的首帧预览中查看。"

    await _run_with_feedback(
        "正在生成新场景首帧…",
        "新场景首帧已生成",
        lambda: asyncio.to_thread(workflow.generate_shot_frame, project_id, shot_id),
        completion,
        on_acknowledge=_reload,
    )


async def _action_draft_video_prompt(project_id: str, shot_id: str) -> None:
    async def draft() -> dict[str, str]:
        result = await asyncio.to_thread(
            workflow.draft_video_prompt, project_id, shot_id
        )
        store.update_shot(
            project_id,
            shot_id,
            {
                "scene_summary": result["scene_summary"],
                "video_prompt": result["wan_prompt"],
                "video_prompt_approved": False,
                "prompt_tab": "dialogue",
            },
        )
        return result

    shot = next(
        (
            item
            for item in (store.get_project(project_id) or {}).get("shots", [])
            if item.get("id") == shot_id
        ),
        {},
    )
    await _run_with_feedback(
        "正在分析镜头画面、剧情和对白…",
        "镜头分析已完成",
        draft,
        lambda result: (
            f"已为「{shot.get('name', shot_id)}」生成剧情摘要和 Wan 视频 Prompt。\n"
            "逐行对白及说话人设置已保留；填写好 Prompt 后可直接生成视频。"
        ),
        on_acknowledge=_reload,
    )


async def _action_generate_video(project_id: str, shot_id: str) -> None:
    def completion(project: dict[str, Any]) -> str:
        shot = next((item for item in project.get("shots", []) if item.get("id") == shot_id), {})
        video_path = shot.get("generated_video")
        filename = Path(video_path).name if video_path else "新生成的 480P 视频"
        return f"已为「{shot.get('name', shot_id)}」生成并保存视频：{filename}。\n可在当前镜头的视频预览中查看。"

    async def generate_video() -> None:
        await _run_with_feedback(
            "Wan 正在生成视频，任务可能需要几分钟…",
            "镜头视频已生成",
            lambda: workflow.generate_shot_video(project_id, shot_id),
            completion,
            on_acknowledge=_reload,
        )

    project = store.get_project(project_id) or {}
    shot = next(
        (item for item in project.get("shots", []) if item.get("id") == shot_id),
        {},
    )
    if not _shot_video_is_generated(shot):
        await generate_video()
        return

    shot_name = str(shot.get("name", shot_id))
    with ui.dialog().props("persistent") as confirm_dialog:
        with ui.card().classes("surface w-full max-w-lg p-6 gap-4").style(
            "width:min(90vw,32rem)"
        ):
            with ui.row().classes("items-center gap-3"):
                ui.icon("warning_amber", size="30px").classes("text-amber-4")
                with ui.column().classes("gap-1"):
                    ui.label("重新生成镜头视频").classes("section-title")
                    ui.label(shot_name).classes("text-sm muted")
            ui.label(
                "当前镜头已经生成了视频。重新生成会产生新的 Wan 生成费用；"
                "只有新视频成功后，才会替换当前版本。是否继续？"
            ).classes("text-sm muted whitespace-pre-line")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("取消", on_click=confirm_dialog.close).props(
                    "flat color=grey-5"
                )

                async def confirm_regeneration() -> None:
                    confirm_dialog.close()
                    await generate_video()

                ui.button(
                    "继续生成并替换",
                    icon="autorenew",
                    on_click=confirm_regeneration,
                ).props("unelevated color=deep-purple-5")
    confirm_dialog.open()


def _render_shot(project: dict[str, Any], shot: dict[str, Any]) -> None:
    if not shot.get("dialogue_lines_initialized"):
        dialogue_lines = workflow.initialize_shot_dialogue_lines(shot)
        store.update_shot(
            project["id"],
            shot["id"],
            {
                "dialogue_lines": dialogue_lines,
                "new_dialogue": workflow.dialogue_text_from_lines(dialogue_lines),
                "dialogue_lines_initialized": bool(shot.get("dialogue_lines_initialized")),
            },
        )
    stored_generation_duration = shot.get("video_generation_duration")
    stored_duration_customized = shot.get("video_generation_duration_customized")
    video_generation_duration = workflow.initialize_video_generation_duration(shot)
    if (
        not isinstance(stored_generation_duration, int)
        or stored_generation_duration != video_generation_duration
        or not isinstance(stored_duration_customized, bool)
    ):
        store.update_shot(
            project["id"],
            shot["id"],
            {
                "video_generation_duration": video_generation_duration,
                "video_generation_duration_customized": bool(
                    shot.get("video_generation_duration_customized")
                ),
            },
        )
    project_id = project["id"]
    shot_id = shot["id"]
    characters = _ordered_characters(project)
    character_options = {
        str(character.get("id")): str(character.get("role_name", "角色"))
        for character in characters
    }
    dialogue_speaker_options = _dialogue_speaker_options(project)
    dialogue_speaker_select_options = {
        "": "请选择说话人",
        **dialogue_speaker_options,
    }
    selected_character_ids = shot.get("selected_character_ids") or []
    if not selected_character_ids and len(characters) == 1:
        selected_character_ids = [str(characters[0].get("id"))]
    start = float(shot.get("start", 0))
    end = float(shot.get("end", 0))
    title = f"{int(shot.get('index', 0)):02d}  {shot.get('name', '未命名镜头')}"
    subtitle = f"{start:05.2f}s – {end:05.2f}s  ·  {shot.get('duration', 0):.2f}s"
    generation_duration_input: dict[str, Any] = {"element": None}

    def save_shot_boundary(field: str, event: Any) -> None:
        _shot_field_handler(project_id, shot_id, field)(event)
        current_project = store.get_project(project_id) or {}
        current_shot = next(
            (item for item in current_project.get("shots", []) if item.get("id") == shot_id),
            {},
        )
        if current_shot.get("video_generation_duration_customized"):
            return
        duration = workflow.initialize_video_generation_duration(current_shot)
        store.update_shot(
            project_id,
            shot_id,
            {
                "video_generation_duration": duration,
                "video_generation_duration_customized": False,
            },
        )
        duration_input = generation_duration_input["element"]
        if duration_input is not None:
            duration_input.set_value(duration)

    def save_video_generation_duration(event: Any) -> None:
        current_project = store.get_project(project_id) or {}
        current_shot = next(
            (item for item in current_project.get("shots", []) if item.get("id") == shot_id),
            {},
        )
        duration = workflow.normalize_video_generation_duration(
            event.value, current_shot.get("duration", 0)
        )
        store.update_shot(
            project_id,
            shot_id,
            {
                "video_generation_duration": duration,
                "video_generation_duration_customized": True,
            },
        )
        event.sender.set_value(duration)

    with ui.card().classes("surface w-full p-0 overflow-hidden"):
        with ui.row().classes("w-full items-center justify-between px-4 pt-4"):
            with ui.column().classes("gap-1"):
                ui.label(title).classes("text-lg font-semibold")
                ui.label(subtitle).classes("text-xs muted")
            ui.badge(
                "视频已生成" if shot.get("generated_video") else "待生成",
                color="green-7" if shot.get("generated_video") else "grey-7",
            ).classes("rounded-full px-3 py-1")
        with ui.column().classes("w-full p-4 gap-4"):
            with ui.element("div").classes("shot-media-grid"):
                source_url = _media_url(shot.get("source_clip"))
                source_frame_url = _media_url(shot.get("source_frame"))
                generated_frame_url = _media_url(shot.get("generated_frame"))
                generated_video_url = _media_url(shot.get("generated_video"))
                with ui.column().classes("shot-media-item gap-2"):
                    ui.label("原镜头").classes("eyebrow")
                    if source_url:
                        ui.video(source_url).classes("w-full media-frame")
                    elif source_frame_url:
                        ui.image(source_frame_url).classes("w-full media-frame")
                    else:
                        _empty_media("等待拆镜与提帧")
                with ui.column().classes("shot-media-item gap-2"):
                    ui.label("原片首帧").classes("eyebrow")
                    if source_frame_url:
                        ui.image(source_frame_url).classes("w-full media-frame")
                    else:
                        _empty_media("等待提取原片首帧")
                with ui.column().classes("shot-media-item gap-2"):
                    ui.label("新场景首帧").classes("eyebrow")
                    if generated_frame_url:
                        ui.image(generated_frame_url).classes("w-full media-frame")
                    else:
                        _empty_media("填写首帧 Prompt 后生成")
                with ui.column().classes("shot-media-item gap-2"):
                    ui.label("生成视频").classes("eyebrow")
                    if generated_video_url:
                        ui.video(generated_video_url).classes("w-full media-frame")
                    else:
                        _empty_media("填写 Wan Prompt 并生成视频")

            with ui.row().classes("w-full gap-3"):
                ui.number(
                    "起始秒",
                    value=start,
                    min=0,
                    step=0.01,
                    on_change=lambda event: save_shot_boundary("start", event),
                ).classes("w-32")
                ui.number(
                    "结束秒",
                    value=end,
                    min=0,
                    step=0.01,
                    on_change=lambda event: save_shot_boundary("end", event),
                ).classes("w-32")
                ui.input(
                    "镜头名称",
                    value=shot.get("name", ""),
                    on_change=_shot_field_handler(project_id, shot_id, "name"),
                ).classes("flex-1")

            if character_options:
                ui.select(
                    character_options,
                    label="本镜头角色",
                    value=selected_character_ids,
                    multiple=True,
                    on_change=_shot_field_handler(
                        project_id, shot_id, "selected_character_ids"
                    ),
                ).classes("w-full")
                ui.label(
                    "首帧将参考所选角色的设定图；选择多位角色时会合并参考图。"
                ).classes("text-xs muted")
            else:
                ui.label("先在「新角色与脚本」分析主要角色并生成角色参考图。").classes(
                    "text-xs text-amber-3"
                )

            prompt_tab = str(shot.get("prompt_tab", "frame"))
            if prompt_tab not in {"frame", "dialogue"}:
                prompt_tab = "frame"

            def save_prompt_tab(event: Any) -> None:
                value = event.value
                if not isinstance(value, str):
                    value = str(getattr(event.value, "props", {}).get("name", ""))
                if value in {"frame", "dialogue"}:
                    store.update_shot(project_id, shot_id, {"prompt_tab": value})

            with ui.tabs(value=prompt_tab, on_change=save_prompt_tab).classes(
                "w-full"
            ) as tabs:
                tab_frame = ui.tab("frame", label="首帧 Prompt")
                tab_script = ui.tab("dialogue", label="对白与视频 Prompt")
            with ui.tab_panels(tabs, value=prompt_tab).classes(
                "w-full bg-transparent"
            ):
                with ui.tab_panel(tab_frame).classes("px-0"):
                    ui.label(
                        "原首帧只用于描述场景和构图；生成图使用本镜头所选的新角色参考图。"
                    ).classes("text-xs muted mb-2")
                    generate_frame_button = None
                    frame_prompt_text = str(shot.get("frame_prompt", ""))
                    frame_prompt_ready = bool(frame_prompt_text.strip())

                    def set_frame_action_enabled(button: Any, enabled: bool) -> None:
                        if enabled:
                            button.enable()
                            button.style(remove="background-color:; color:; opacity:;")
                        else:
                            button.disable()
                            button.style(
                                replace=(
                                    "background-color: #343a46 !important; "
                                    "color: #8f98a6 !important; opacity: 1 !important;"
                                )
                            )

                    def save_frame_prompt(event: Any) -> None:
                        _shot_field_handler(
                            project_id,
                            shot_id,
                            "frame_prompt",
                        )(event)
                        has_prompt = bool((event.value or "").strip())
                        if generate_frame_button is not None:
                            set_frame_action_enabled(generate_frame_button, has_prompt)

                    ui.textarea(
                        "新场景首帧 Prompt",
                        value=frame_prompt_text,
                        placeholder="可先生成 Prompt，也可以直接填写。",
                        on_change=save_frame_prompt,
                    ).props("autogrow").classes("w-full prompt-box frame-prompt-box")
                    ui.label("生成或填写首帧 Prompt 后，即可生成首帧图片。").classes(
                        "text-xs muted mt-3"
                    )
                    with ui.row().classes(
                        "items-center gap-2 mt-2"
                    ):
                        ui.button(
                            "生成首帧Prompt",
                            icon="auto_awesome",
                            on_click=lambda sid=shot_id: _action_draft_frame_prompt(
                                project_id, sid
                            ),
                        ).props("outline color=cyan-4")
                        generate_frame_button = ui.button(
                            "生成首帧图片",
                            icon="image",
                            on_click=lambda sid=shot_id: _action_generate_frame(
                                project_id, sid
                            ),
                        ).props("unelevated color=deep-purple-5")
                        if not frame_prompt_ready:
                            set_frame_action_enabled(generate_frame_button, False)
                with ui.tab_panel(tab_script).classes("px-0"):
                    ui.label("新对白逐句从 ASR 原对白复制；可编辑每句内容和说话人。生成视频时会按行带入角色信息。Qwen 分析不会覆盖这里的修改。 ").classes(
                        "text-xs muted mb-2"
                    )
                    ui.textarea(
                        "ASR 原对白（剧情参考）",
                        value=shot.get("original_dialogue", ""),
                        placeholder="从 ASR 时间戳自动匹配到当前镜头。",
                        on_change=_shot_field_handler(
                            project_id, shot_id, "original_dialogue", "video_prompt_approved"
                        ),
                    ).props("autogrow").classes("w-full prompt-box")
                    if shot.get("dialogue_alignment_warning"):
                        ui.label(
                            "旧 ASR 片段跨过多个镜头，无法准确拆分；请点击「VibeVoice-ASR 转写」按镜头重新识别。"
                        ).classes("text-xs text-amber-3")
                    elif shot.get("dialogue_refined"):
                        ui.label("对白由当前镜头范围内的音频单独识别。").classes(
                            "text-xs muted"
                        )
                    def save_dialogue_line(index: int, field: str, event: Any) -> None:
                        current_project = store.get_project(project_id) or {}
                        current_shot = next(
                            (item for item in current_project.get("shots", []) if item.get("id") == shot_id),
                            {},
                        )
                        lines = [
                            dict(line)
                            for line in current_shot.get("dialogue_lines", [])
                            if isinstance(line, dict)
                        ]
                        if index >= len(lines):
                            return
                        value = str(event.value or "")
                        if field == "speaker_id":
                            lines[index]["speaker_id"] = value
                            lines[index]["speaker_label"] = dialogue_speaker_options.get(value, "")
                        else:
                            lines[index]["text"] = value
                        store.update_shot(
                            project_id,
                            shot_id,
                            {
                                "dialogue_lines": lines,
                                "new_dialogue": workflow.dialogue_text_from_lines(lines),
                                "video_prompt_approved": False,
                            },
                        )

                    def add_dialogue_line() -> None:
                        current_project = store.get_project(project_id) or {}
                        current_shot = next(
                            (item for item in current_project.get("shots", []) if item.get("id") == shot_id),
                            {},
                        )
                        lines = [
                            dict(line)
                            for line in current_shot.get("dialogue_lines", [])
                            if isinstance(line, dict)
                        ]
                        lines.append({"text": "", "speaker_id": "", "speaker_label": ""})
                        store.update_shot(
                            project_id,
                            shot_id,
                            {
                                "dialogue_lines": lines,
                                "new_dialogue": workflow.dialogue_text_from_lines(lines),
                                "dialogue_lines_initialized": True,
                                "video_prompt_approved": False,
                            },
                        )
                        _reload()

                    def remove_dialogue_line(index: int) -> None:
                        current_project = store.get_project(project_id) or {}
                        current_shot = next(
                            (item for item in current_project.get("shots", []) if item.get("id") == shot_id),
                            {},
                        )
                        lines = [
                            dict(line)
                            for line in current_shot.get("dialogue_lines", [])
                            if isinstance(line, dict)
                        ]
                        if index < len(lines):
                            lines.pop(index)
                        store.update_shot(
                            project_id,
                            shot_id,
                            {
                                "dialogue_lines": lines,
                                "new_dialogue": workflow.dialogue_text_from_lines(lines),
                                "dialogue_lines_initialized": True,
                                "video_prompt_approved": False,
                            },
                        )
                        _reload()

                    def copy_asr_dialogue() -> None:
                        current_project = store.get_project(project_id) or {}
                        current_shot = next(
                            (item for item in current_project.get("shots", []) if item.get("id") == shot_id),
                            {},
                        )
                        copied = workflow.initialize_shot_dialogue_lines(current_shot, force=True)
                        store.update_shot(
                            project_id,
                            shot_id,
                            {
                                "dialogue_lines": copied,
                                "new_dialogue": workflow.dialogue_text_from_lines(copied),
                                "dialogue_lines_initialized": True,
                                "video_prompt_approved": False,
                            },
                        )
                        _reload()

                    ui.label("改写后的新对白").classes("text-sm font-semibold mt-2")
                    with ui.column().classes("w-full gap-2"):
                        for line_index, line in enumerate(shot.get("dialogue_lines", [])):
                            with ui.row().classes("w-full items-center gap-2 flex-nowrap"):
                                ui.label(f"{line_index + 1:02d}").classes("text-xs muted w-8")
                                ui.input(
                                    "一句对白",
                                    value=str(line.get("text", "")),
                                    placeholder="输入这一句台词",
                                    on_change=lambda event, index=line_index: save_dialogue_line(index, "text", event),
                                ).classes("flex-1 min-w-0")
                                ui.select(
                                    dialogue_speaker_select_options,
                                    label="说话人",
                                    value=str(line.get("speaker_id", "")),
                                    on_change=lambda event, index=line_index: save_dialogue_line(index, "speaker_id", event),
                                ).classes("w-40 shrink-0")
                                ui.button(
                                    icon="delete_outline",
                                    on_click=lambda index=line_index: remove_dialogue_line(index),
                                ).props("flat round color=red-3")
                    if not shot.get("dialogue_lines"):
                        ui.label("当前没有识别到对白；可以手动添加。 ").classes("text-xs muted")
                    with ui.row().classes("items-center gap-2"):
                        ui.button(
                            "添加一句",
                            icon="add",
                            on_click=add_dialogue_line,
                        ).props("outline color=deep-purple-3")
                        ui.button(
                            "从 ASR 重新复制",
                            icon="content_copy",
                            on_click=copy_asr_dialogue,
                        ).props("flat color=cyan-4")
                    ui.label(
                        "默认按当前镜头时长取整，支持 3–15 秒，可自行调整。"
                    ).classes("text-xs muted")
                    generation_duration_input["element"] = ui.number(
                        "视频生成时长（秒）",
                        value=video_generation_duration,
                        min=3,
                        max=15,
                        step=1,
                        on_change=save_video_generation_duration,
                    ).classes("w-52")
                    ui.textarea(
                        "Wan3.0 视频 Prompt",
                        value=shot.get("video_prompt", ""),
                        placeholder="可由 Qwen 起草或手动填写；填写后即可直接生成视频。",
                        on_change=_shot_field_handler(
                            project_id, shot_id, "video_prompt", "video_prompt_approved"
                        ),
                    ).props("autogrow").classes("w-full prompt-box")
                    if shot.get("scene_summary"):
                        with ui.card().classes("metric w-full p-3"):
                            ui.label("镜头剧情摘要").classes("text-xs eyebrow")
                            ui.label(shot["scene_summary"]).classes("text-sm")
                    with ui.row().classes("items-center gap-2 mt-2"):
                        ui.button(
                            "QWEN分析剧情与画面",
                            icon="movie_filter",
                            on_click=lambda sid=shot_id: _action_draft_video_prompt(
                                project_id, sid
                            ),
                        ).props("outline color=cyan-4")
                        ui.button(
                            "WAN3.0生成480P",
                            icon="play_circle",
                            on_click=lambda sid=shot_id: _action_generate_video(
                                project_id, sid
                            ),
                        ).props("unelevated color=deep-purple-5")


def _empty_media(text: str) -> None:
    with ui.element("div").classes(
        "media-frame w-full min-h-36 flex flex-col items-center justify-center gap-2"
    ):
        ui.icon("image", size="30px").classes("text-slate-600")
        ui.label(text).classes("text-xs muted")


@ui.page("/project/{project_id}")
def project_page(project_id: str) -> None:
    if not _require_login():
        return
    _shell()
    project = store.get_project(project_id)
    if not project:
        with ui.column().classes("max-w-5xl mx-auto p-10"):
            ui.label("找不到这个项目").classes("text-2xl font-bold")
            ui.button("返回项目列表", on_click=lambda: ui.navigate.to("/"))
        return

    async def retry_auto_preparation() -> None:
        if project_id in _ACTIVE_AUTO_PREPARATIONS:
            return
        progress: dict[str, Callable[[str], Any]] = {
            "set": lambda _message: None
        }

        def bind_progress(set_text: Callable[[str], Any]) -> None:
            progress["set"] = set_text

        await _run_with_feedback(
            "正在自动补全项目的前处理步骤…",
            lambda result: (
                "自动前处理完成"
                if not result.get("issues")
                else "自动前处理未全部完成"
            ),
            lambda: _auto_prepare_uploaded_project(project_id, progress["set"]),
            _auto_preparation_summary,
            on_acknowledge=_reload,
            acknowledge_label="返回项目",
            on_progress_ready=bind_progress,
        )

    with ui.column().classes("max-w-7xl mx-auto w-full px-5 md:px-8 py-7 gap-6"):
        with ui.row().classes("w-full items-start justify-between"):
            with ui.column().classes("gap-1"):
                with ui.row().classes("items-center gap-3"):
                    ui.button(
                        icon="arrow_back",
                        on_click=lambda: ui.navigate.to("/"),
                    ).props("flat round")
                    ui.label(project["name"]).classes(
                        "text-2xl md:text-3xl font-bold tracking-tight"
                    )
                    _status_pill(project.get("status", "draft"))
                source_name = (
                    Path(project["source_video"]).name
                    if project.get("source_video")
                    else "已导入场景素材"
                )
                ui.label(
                    f"{source_name}  ·  {project.get('duration', 0):.2f}s  ·  "
                    f"{project.get('width', 0)} × {project.get('height', 0)}"
                ).classes("text-sm muted ml-12")
            with ui.row().classes("items-center gap-2"):
                ui.button(
                    "合成已生成片段",
                    icon="movie_creation",
                    on_click=lambda: compose_project(project_id),
                ).props("unelevated color=deep-purple-5")

        source_url = _media_url(project.get("source_video"))
        if source_url:
            with ui.expansion("原视频预览", icon="video_library").classes("surface w-full"):
                ui.video(source_url).classes("w-full max-w-3xl media-frame")

        preparation = project.get("auto_preparation") or {}
        preparation_status = preparation.get("status")
        if preparation_status in {"running", "partial", "failed"}:
            stage_labels = {
                "scene_detection": "拆镜",
                "extracting_assets": "提取镜头素材",
                "transcribing": "ASR 转写",
                "analyzing_characters": "角色分析",
                "complete": "完成",
            }
            title = (
                "上次前处理可能中断"
                if preparation_status == "running"
                else "自动前处理未全部完成"
            )
            with ui.card().classes("surface w-full p-4 gap-2"):
                ui.label(title).classes("section-title")
                stage = stage_labels.get(str(preparation.get("stage", "")), "")
                if stage:
                    ui.label(f"最后记录步骤：{stage}").classes("text-sm muted")
                if preparation.get("issues"):
                    ui.label("\n".join(preparation["issues"])).classes(
                        "text-sm text-amber-3 whitespace-pre-line"
                    )
                ui.label("可一键补全缺失步骤；已完成的镜头、素材和转写会保留。").classes(
                    "text-xs muted"
                )
                ui.button(
                    "自动补全前处理",
                    icon="auto_awesome",
                    on_click=retry_auto_preparation,
                ).props("unelevated color=deep-purple-5").classes("self-start")

        project_shots = project.get("shots", [])
        has_extracted_assets = any(
            shot.get("source_clip") or shot.get("source_frame")
            for shot in project_shots
        )
        has_transcript = bool(
            project.get("transcript_text") or project.get("transcript_segments")
        ) or (project.get("transcript_raw") or {}).get("mode") == "per_scene"
        has_characters = bool(project.get("characters"))
        has_all_assets = bool(project_shots) and all(
            shot.get("source_clip")
            and Path(str(shot["source_clip"])).is_file()
            and shot.get("source_frame")
            and Path(str(shot["source_frame"])).is_file()
            for shot in project_shots
        )
        preprocessing_complete = bool(
            project_shots and has_all_assets and has_transcript and has_characters
        )
        if preprocessing_complete:
            ui.label("上传后的自动前处理已完成。").classes("text-xs muted")
        elif preparation_status not in {"running", "partial", "failed"}:
            ui.button(
                "重试自动前处理" if preparation.get("issues") else "自动完成前处理",
                icon="auto_awesome",
                on_click=retry_auto_preparation,
            ).props("unelevated color=deep-purple-5")

        with ui.expansion("单独重跑某一步").classes("surface w-full"):
            ui.label("这些操作仅在需要重新检测、修正素材或单独重试时使用。 ").classes(
                "text-xs muted mb-3"
            )
            with ui.row().classes("w-full gap-3"):
                ui.button(
                    "重新拆镜" if project_shots else "重试拆镜",
                    icon="content_cut",
                    on_click=lambda: detect_scenes_action(project_id),
                ).props("outline color=cyan-4")
                ui.button(
                    "重新提取素材" if has_extracted_assets else "重试提取素材",
                    icon="photo_library",
                    on_click=lambda: extract_assets(project_id),
                ).props("outline color=cyan-4")
                ui.button(
                    "重新转写" if has_transcript else "重试 ASR",
                    icon="graphic_eq",
                    on_click=lambda: transcribe(project_id),
                ).props("outline color=cyan-4")
                ui.button(
                    "重新分析角色" if has_characters else "重试角色分析",
                    icon="face_retouching_natural",
                    on_click=lambda: _action_analyze_characters(project_id),
                ).props("outline color=deep-purple-3")

        page_characters = _ordered_characters(project)
        primary_characters = _primary_characters(page_characters)
        missing_primary_photos = [
            str(character.get("role_name", "角色"))
            for character in primary_characters
            if not _character_has_reference(character)
        ]
        missing_primary_finals = [
            str(character.get("role_name", "角色"))
            for character in primary_characters
            if not _character_has_final_reference(character)
        ]
        main_characters_ready = bool(primary_characters) and not missing_primary_finals

        requested_tab = str(
            ui.context.client.request.query_params.get("tab", "characters")
        )
        if requested_tab not in {"scenes", "characters", "final"}:
            requested_tab = "characters"
        if requested_tab in {"scenes", "final"} and not main_characters_ready:
            requested_tab = "characters"
            ui.run_javascript(
                "const url = new URL(window.location.href); "
                "url.searchParams.set('tab', 'characters'); "
                "window.history.replaceState({}, '', url.toString());"
            )

        def remember_page_tab(event: Any) -> None:
            value = event.value
            if not isinstance(value, str):
                value = str(getattr(value, "name", ""))
            if value not in {"scenes", "characters", "final"}:
                return
            ui.run_javascript(
                "const url = new URL(window.location.href); "
                f"url.searchParams.set('tab', '{value}'); "
                "window.history.replaceState({}, '', url.toString());"
            )

        with ui.tabs(on_change=remember_page_tab).classes("w-full") as page_tabs:
            tab_character = ui.tab("characters", label="新角色与脚本")
            tab_scenes = ui.tab("scenes", label="镜头工作区")
            tab_final = ui.tab("final", label="终版合成")
            if not main_characters_ready:
                tab_scenes.props("disable")
                tab_final.props("disable")
        selected_page_tab = {
            "scenes": tab_scenes,
            "characters": tab_character,
            "final": tab_final,
        }[requested_tab]
        page_tabs.set_value(selected_page_tab)
        with ui.tab_panels(page_tabs, value=selected_page_tab).classes(
            "w-full bg-transparent"
        ):
            with ui.tab_panel(tab_scenes).classes("px-0"):
                shots = project.get("shots", [])
                if shots:
                    shot_ids = [str(shot["id"]) for shot in shots]
                    requested_shot_id = str(
                        ui.context.client.request.query_params.get("shot", "")
                    )
                    selected_shot_id = (
                        requested_shot_id
                        if requested_shot_id in shot_ids
                        else shot_ids[0]
                    )
                    selected_index = {"value": shot_ids.index(selected_shot_id)}

                    def move_shot(offset: int) -> None:
                        index = max(
                            0,
                            min(len(shot_ids) - 1, selected_index["value"] + offset),
                        )
                        shot_tabs.set_value(shot_ids[index])

                    def update_shot_navigation(event: Any) -> None:
                        selected_id = event.value
                        if not isinstance(selected_id, str):
                            selected_id = str(
                                getattr(event.value, "props", {}).get("name", "")
                            )
                        if selected_id not in shot_ids:
                            return
                        selected_index["value"] = shot_ids.index(selected_id)
                        if selected_index["value"] == 0:
                            prev_button.disable()
                        else:
                            prev_button.enable()
                        if selected_index["value"] == len(shot_ids) - 1:
                            next_button.disable()
                        else:
                            next_button.enable()
                        ui.run_javascript(
                            "const url = new URL(window.location.href); "
                            f"url.searchParams.set('shot', {json.dumps(selected_id)}); "
                            "window.history.replaceState({}, '', url.toString());"
                        )

                    with ui.row().classes("w-full items-stretch gap-3"):
                        prev_button = ui.button(
                            icon="chevron_left",
                            on_click=lambda: move_shot(-1),
                        ).props("flat round aria-label=上一个镜头").classes(
                            "shot-nav-button self-center shrink-0"
                        )
                        with ui.column().classes("flex-1 min-w-0 gap-4"):
                            with ui.tabs(
                                value=selected_shot_id,
                                on_change=update_shot_navigation,
                            ).props("align=left no-caps").classes(
                                "shot-tabs w-full"
                            ) as shot_tabs:
                                for shot_id, shot in zip(shot_ids, shots):
                                    index = int(shot.get("index", 0))
                                    label = str(shot.get("name", "未命名镜头")).strip()
                                    video_is_generated = _shot_video_is_generated(shot)
                                    shot_tab = ui.tab(
                                        shot_id,
                                        label=f"{index:02d}  {label or '未命名镜头'}",
                                        icon="check_circle" if video_is_generated else "movie",
                                    )
                                    if video_is_generated:
                                        shot_tab.classes("shot-generated")
                            with ui.tab_panels(shot_tabs, value=selected_shot_id).classes(
                                "w-full bg-transparent"
                            ):
                                for shot_id, shot in zip(shot_ids, shots):
                                    with ui.tab_panel(shot_id).classes("px-0"):
                                        _render_shot(project, shot)
                        next_button = ui.button(
                            icon="chevron_right",
                            on_click=lambda: move_shot(1),
                        ).props("flat round aria-label=下一个镜头").classes(
                            "shot-nav-button self-center shrink-0"
                        )
                    prev_button.disable()
                    if len(shot_ids) == 1:
                        next_button.disable()
                else:
                    with ui.card().classes("surface p-8 items-center"):
                        ui.icon("view_timeline", size="40px").classes("text-deep-purple-3")
                        ui.label("先拆分镜头").classes("text-xl font-semibold mt-2")
                        ui.label("PySceneDetect 会定位镜头切点；然后提取片段和清晰候选首帧。").classes(
                            "muted text-center"
                        )
            with ui.tab_panel(tab_character).classes("px-0"):
                analysis = project.get("character_analysis") or {}
                characters = page_characters
                photos_ready = bool(primary_characters) and not missing_primary_photos
                finals_ready = main_characters_ready
                with ui.card().classes("hero-surface w-full p-5 md:p-6 mb-4 gap-3"):
                    ui.label("角色参考图与定妆照任务").classes("eyebrow")
                    ui.label(
                        "完成主角照片和最终定妆照后，即可进入镜头工作区与终版合成。"
                        if not finals_ready
                        else "主角定妆照已确认，镜头工作区与终版合成已解锁。"
                    ).classes("text-xl font-bold")
                    with ui.grid(columns=1).classes("w-full md:grid-cols-2 gap-3"):
                        with ui.card().classes("surface p-4 gap-2"):
                            ui.icon(
                                "check_circle" if photos_ready else "radio_button_unchecked",
                                size="24px",
                            ).classes(
                                "text-green-4" if photos_ready else "text-amber-3"
                            )
                            ui.label("1. 生成或上传主角照片").classes("font-semibold")
                            if not primary_characters:
                                photo_status = "先分析视频角色，识别主角。"
                            elif photos_ready:
                                photo_status = "主角参考图已准备完成。"
                            else:
                                photo_status = "待处理：" + "、".join(missing_primary_photos)
                            ui.label(photo_status).classes("text-sm muted")
                        with ui.card().classes("surface p-4 gap-2"):
                            ui.icon(
                                "check_circle" if finals_ready else "radio_button_unchecked",
                                size="24px",
                            ).classes(
                                "text-green-4" if finals_ready else "text-amber-3"
                            )
                            ui.label("2. 选择并确认最终定妆照").classes("font-semibold")
                            if not primary_characters:
                                final_status = "识别主角并准备照片后，在历史图片中选定。"
                            elif finals_ready:
                                final_status = "所有主角的最终定妆照均已确认。"
                            else:
                                final_status = "待确认：" + "、".join(missing_primary_finals)
                            ui.label(final_status).classes("text-sm muted")
                    ui.label(
                        "在下方角色卡片生成或上传照片；新图会自动设为最终定妆照，也可在「历史图片」中改选。"
                    ).classes("text-sm muted")
                with ui.card().classes("surface w-full p-5 mb-4"):
                    with ui.row().classes("w-full items-center justify-between gap-3"):
                        with ui.column().classes("gap-1"):
                            ui.label("主要角色分析").classes("section-title")
                            ui.label(
                                "从代表性镜头判断主角人数与画面呈现性别，并为每位角色生成独立设定。"
                            ).classes("text-sm muted")
                        ui.button(
                            "分析视频角色" if not characters else "重新分析角色",
                            icon="manage_search",
                            on_click=lambda: _action_analyze_characters(project_id),
                        ).props("unelevated color=deep-purple-5")
                    if analysis:
                        with ui.row().classes("gap-2 mt-3"):
                            ui.badge(f"共 {analysis.get('count', len(characters))} 位主角", color="deep-purple-5")
                            ui.badge(f"男性 {analysis.get('male_count', 0)} 位", color="blue-7")
                            ui.badge(f"女性 {analysis.get('female_count', 0)} 位", color="pink-7")
                            if analysis.get("unknown_count"):
                                ui.badge(f"待确认 {analysis['unknown_count']} 位", color="grey-7")
                        if analysis.get("summary"):
                            ui.label(analysis["summary"]).classes("text-sm mt-2")
                    elif not characters:
                        ui.label("先拆镜并提取镜头首帧，再运行角色分析。").classes(
                            "text-sm text-amber-3 mt-3"
                        )

                if characters:
                    with ui.grid(columns=1).classes("w-full lg:grid-cols-2 gap-4"):
                        for character in characters:
                            character_id = str(character.get("id", ""))
                            reference_history = character.get("reference_images") or []
                            final_reference_id = character.get("final_reference_id")
                            final_reference = next(
                                (
                                    image
                                    for image in reference_history
                                    if image.get("id") == final_reference_id
                                ),
                                None,
                            )
                            preview_reference = final_reference or (
                                reference_history[-1] if reference_history else None
                            )
                            with ui.card().classes("surface p-5 gap-3"):
                                with ui.row().classes("w-full items-center justify-between"):
                                    ui.label(character.get("role_name", "角色")).classes("section-title")
                                    ui.select(
                                        {"male": "男性", "female": "女性", "unknown": "待确认"},
                                        label="画面呈现性别",
                                        value=character.get("gender", "unknown"),
                                        on_change=_character_field_handler(
                                            project_id, character_id, "gender"
                                        ),
                                    ).classes("w-36")
                                if character.get("description"):
                                    ui.label(character["description"]).classes("text-sm muted")
                                ui.textarea(
                                    "角色参考图 Prompt",
                                    value=character.get("prompt", ""),
                                    placeholder="年龄、脸型、发型、服装、气质、画风与单人设定图构图。",
                                    on_change=_character_field_handler(
                                        project_id, character_id, "prompt"
                                    ),
                                ).props("autogrow").classes("w-full prompt-box")
                                with ui.row().classes("gap-2"):
                                    ui.button(
                                        "已确认 Prompt" if character.get("prompt_approved") else "确认角色 Prompt",
                                        icon="verified",
                                        on_click=lambda cid=character_id: _action_approve_character_prompt(
                                            project_id, cid
                                        ),
                                    ).props(
                                        "unelevated color=green-7"
                                        if character.get("prompt_approved")
                                        else "outline color=green-5"
                                    )
                                    ui.button(
                                        "再生成一张参考图" if reference_history else "生成角色参考图",
                                        icon="person",
                                        on_click=lambda cid=character_id: _action_generate_character(
                                            project_id, cid
                                        ),
                                    ).props("unelevated color=deep-purple-5")
                                    ui.button(
                                        f"历史图片（{len(reference_history)}）",
                                        icon="photo_library",
                                        on_click=lambda cid=character_id: _show_character_reference_history(
                                            project_id, cid
                                        ),
                                    ).props("outline color=cyan-4")
                                ui.upload(
                                    on_upload=lambda event, cid=character_id: _action_upload_character_reference(
                                        project_id, cid, event
                                    ),
                                    auto_upload=True,
                                    max_file_size=20 * 1024 * 1024,
                                ).props(
                                    "accept=image/* label=上传角色参考图"
                                ).classes("drop-zone w-full")
                                reference_url = _media_url(
                                    preview_reference.get("path")
                                    if preview_reference
                                    else character.get("reference_image")
                                )
                                if reference_url:
                                    ui.image(reference_url).classes(
                                        "w-full max-w-sm rounded-xl"
                                    )
                                    if final_reference:
                                        ui.badge("最终定妆照", color="green-7")
                                        ui.label(
                                            "上传或生成的新图会自动设为定妆照；可在历史图片中切换。"
                                        ).classes("text-sm muted")
                                    elif preview_reference:
                                        ui.label("候选参考图；选择后才会用于分镜生成。").classes(
                                            "text-sm muted"
                                        )
                                        ui.button(
                                            "设为最终定妆照",
                                            icon="check",
                                            on_click=lambda iid=str(
                                                preview_reference.get("id", "")
                                            ), cid=character_id: _action_select_character_reference(
                                                project_id, cid, iid
                                            ),
                                        ).props("unelevated color=deep-purple-5")
                    archived_history = project.get("character_reference_history_archive") or {}
                    if archived_history:
                        with ui.expansion("本次分析未识别角色的历史图片").classes(
                            "w-full mt-3"
                        ):
                            for role_name, archived in archived_history.items():
                                with ui.card().classes("surface p-4 gap-3 mb-3"):
                                    ui.label(role_name).classes("section-title")
                                    images = archived.get("reference_images", [])
                                    with ui.grid(columns=1).classes(
                                        "w-full md:grid-cols-3 gap-3"
                                    ):
                                        for image in reversed(images):
                                            image_url = _media_url(image.get("path"))
                                            if image_url:
                                                ui.image(image_url).classes(
                                                    "w-full rounded-xl"
                                                )
                    with ui.card().classes("surface p-5 gap-3"):
                        ui.label("剧情摘要").classes("section-title")
                        ui.label(
                            "结合镜头画面和原对白整理剧情主线；原台词不会直接送入新视频。"
                        ).classes("text-sm muted")
                        ui.textarea(
                            "剧情 / 改编方向",
                            value=project.get("story_summary", ""),
                            placeholder="写下希望保留的冲突、反转、情绪和结尾。",
                            on_change=_project_field_handler(project_id, "story_summary"),
                        ).props("autogrow").classes("w-full prompt-box")
                        ui.label("ASR 原始转写").classes("eyebrow mt-2")
                        ui.textarea(
                            "原对白（只作剧情参考）",
                            value=project.get("transcript_text", ""),
                            placeholder="运行 VibeVoice-ASR 后在此查看完整转写。",
                            on_change=_project_field_handler(project_id, "transcript_text"),
                        ).props("autogrow").classes("w-full prompt-box")
                with ui.card().classes("surface w-full p-5 mt-4"):
                    ui.label("逐镜确认新对白").classes("section-title")
                    ui.label(
                        "在镜头工作区打开「对白与视频 Prompt」标签，可编辑 ASR 对白、改写对白和 Wan Prompt。"
                    ).classes("text-sm muted mt-2")
                    ui.button(
                        "回到镜头工作区",
                        icon="view_timeline",
                        on_click=lambda: ui.navigate.to(f"/project/{project_id}"),
                    ).props("outline color=deep-purple-3").classes("mt-4")
            with ui.tab_panel(tab_final).classes("px-0"):
                with ui.card().classes("surface w-full p-6"):
                    ui.label("终版视频").classes("section-title")
                    ui.label(
                        "只合成已有的新场景片段。每段先统一画幅、帧率与音频格式，再输出 MP4。"
                    ).classes("text-sm muted mt-1")
                    output_url = _media_url(project.get("output_video"))
                    if output_url:
                        ui.video(output_url).classes("w-full max-w-4xl mt-4 media-frame")
                        ui.button(
                            "打开终版文件",
                            icon="download",
                            on_click=lambda p=project.get("output_video"): ui.download.file(p),
                        ).props("unelevated color=deep-purple-5").classes("mt-3")
                    else:
                        ui.label("尚未合成终版。").classes("muted mt-5")
                    generated = sum(
                        1 for shot in project.get("shots", []) if shot.get("generated_video")
                    )
                    ui.label(
                        f"已有 {generated} / {len(project.get('shots', []))} 段生成视频"
                    ).classes("text-sm muted mt-4")
                with ui.card().classes("surface w-full p-6 mt-4 gap-4"):
                    ui.label("后期音乐与文字").classes("section-title")
                    ui.label(
                        "可选上传背景音乐和音效轨；SRT 字幕会在 FFmpeg 合成时烧录进画面。"
                    ).classes("text-sm muted")
                    with ui.grid(columns=1).classes("w-full md:grid-cols-2 gap-4"):
                        with ui.column().classes("gap-2"):
                            ui.label("背景音乐").classes("eyebrow")
                            if project.get("bgm_path"):
                                ui.label(Path(project["bgm_path"]).name).classes("text-sm")
                            ui.upload(
                                on_upload=lambda event: upload_post_asset(event, "bgm_path"),
                                auto_upload=True,
                                max_file_size=100 * 1024 * 1024,
                            ).props("accept=audio/* label=上传背景音乐").classes("drop-zone w-full")
                        with ui.column().classes("gap-2"):
                            ui.label("音效轨").classes("eyebrow")
                            if project.get("sfx_path"):
                                ui.label(Path(project["sfx_path"]).name).classes("text-sm")
                            ui.upload(
                                on_upload=lambda event: upload_post_asset(event, "sfx_path"),
                                auto_upload=True,
                                max_file_size=100 * 1024 * 1024,
                            ).props("accept=audio/* label=上传音效轨").classes("drop-zone w-full")
                    ui.textarea(
                        "SRT 字幕（可选）",
                        value=project.get("subtitle_text", ""),
                        placeholder="1\n00:00:00,000 --> 00:00:02,000\n在这里输入字幕",
                        on_change=_project_field_handler(project_id, "subtitle_text"),
                    ).props("autogrow").classes("w-full prompt-box")
                    ui.label(
                        "音效轨建议预先按终版时长排好时间；生成片段的对白音轨会保留，背景音乐会以较低音量混入。"
                    ).classes("text-xs muted")

    async def detect_scenes_action(pid: str) -> None:
        await _run_with_feedback(
            "正在分析视频并定位镜头切点…",
            "视频拆镜完成",
            lambda: asyncio.to_thread(workflow.detect_project_scenes, pid),
            lambda result: (
                f"已识别并保存 {len(result.get('shots', []))} 个镜头。\n"
                "下一步可提取镜头片段和候选首帧。"
            ),
            on_acknowledge=_reload,
        )

    async def extract_assets(pid: str) -> None:
        def completion(result: dict[str, Any]) -> str:
            shots = result.get("shots", [])
            clips = sum(bool(shot.get("source_clip")) for shot in shots)
            frames = sum(bool(shot.get("source_frame")) for shot in shots)
            return f"已提取 {clips} 段镜头片段和 {frames} 张候选首帧。\n现在可以运行角色分析，或逐镜检查素材。"

        await _run_with_feedback(
            "正在提取各镜头片段和候选首帧…",
            "镜头素材提取完成",
            lambda: asyncio.to_thread(workflow.extract_project_assets, pid),
            completion,
            on_acknowledge=_reload,
        )

    async def transcribe(pid: str) -> None:
        def completion(result: dict[str, Any]) -> str:
            segments = result.get("transcript_segments", [])
            text = str(result.get("transcript_text", "")).strip()
            excerpt = text[:180] + ("…" if len(text) > 180 else "")
            message = f"已按镜头范围完成 ASR 转写，整理出 {len(segments)} 条对白片段。"
            return f"{message}\n\n转写内容：\n{excerpt or '当前视频未识别到对白。'}"

        await _run_with_feedback(
            "正在逐镜识别对白并整理时间戳…",
            "ASR 转写完成",
            lambda: workflow.transcribe_project(pid),
            completion,
            on_acknowledge=_reload,
        )

    async def compose_project(pid: str) -> None:
        def completion(result: dict[str, Any]) -> str:
            video_path = result.get("output_video")
            filename = Path(video_path).name if video_path else "final-video.mp4"
            count = sum(bool(shot.get("generated_video")) for shot in result.get("shots", []))
            return f"已将 {count} 段生成视频合成为终版：{filename}。\n可在「终版合成」中预览视频或打开文件。"

        await _run_with_feedback(
            "正在统一视频规格并合成终版…",
            "终版视频合成完成",
            lambda: asyncio.to_thread(workflow.compose_project, pid),
            completion,
            on_acknowledge=_reload,
        )

    async def upload_post_asset(event: Any, field: str) -> None:
        async def save_asset() -> str:
            content = await event.file.read()
            target_dir = project_dir(project_id) / "post"
            target_dir.mkdir(parents=True, exist_ok=True)
            extension = Path(event.file.name).suffix.lower() or ".audio"
            target = target_dir / f"{field.removesuffix('_path')}{extension}"
            target.write_bytes(content)
            store.update_project(project_id, {field: str(target)})
            return str(target)

        asset_name = "背景音乐" if field == "bgm_path" else "音效轨"
        await _run_with_feedback(
            f"正在保存{asset_name}…",
            f"{asset_name}已保存",
            save_asset,
            lambda path: f"已保存{asset_name}文件：{Path(path).name}。\n合成终版时会使用这条音轨。",
            on_acknowledge=_reload,
        )

    preparation = project.get("auto_preparation") or {}
    if (
        preparation.get("status") == "running"
        or (project.get("status") == "uploaded" and not preparation)
    ):
        ui.timer(0.1, retry_auto_preparation, once=True)


@ui.page("/settings")
def settings_page() -> None:
    if not _require_login():
        return
    _shell("settings")
    username = _current_username()
    settings = load_settings(username)
    with ui.column().classes("max-w-5xl mx-auto w-full px-5 md:px-8 py-8 gap-6"):
        ui.label("模型与服务连接").classes("eyebrow")
        ui.label("把本机服务和百炼模型接入工作台").classes(
            "text-3xl font-bold tracking-tight"
        )
        ui.label(
            f"当前账号：{username}。API 地址、模型名和百炼密钥会单独保存在项目根目录 .env 中；该文件已加入 Git 忽略。"
        ).classes("muted")

        with ui.card().classes("surface w-full p-6 gap-4"):
            ui.label("本地服务").classes("section-title")
            scene_api_url = ui.input(
                "PySceneDetect API（可选；留空则直接调用本地 Python 库）",
                value=settings.get("scene_api_url", ""),
                placeholder="POST multipart；支持直接返回 scenes 或 202 + task_id",
            ).classes("w-full")
            asr_url = ui.input(
                "VibeVoice-ASR 地址",
                value=settings["asr_url"],
                placeholder="http://127.0.0.1:7862/api/asr",
            ).classes("w-full")
            with ui.row().classes("items-center gap-3"):
                ui.label(f"FFmpeg：{settings['ffmpeg_path']}").classes("text-sm muted")

        with ui.card().classes("surface w-full p-6 gap-4"):
            ui.label("阿里云百炼").classes("section-title")
            qwen_base = ui.input(
                "Qwen OpenAI 兼容 Base URL",
                value=settings["qwen_base_url"],
            ).classes("w-full")
            api_key = ui.input(
                "百炼 API Key",
                value=settings["dashscope_api_key"],
                password=True,
                password_toggle_button=True,
            ).classes("w-full")
            with ui.grid(columns=1).classes("w-full md:grid-cols-2 gap-3"):
                frame_model = ui.input(
                    "首帧分析模型",
                    value=settings["qwen_frame_model"],
                ).classes("w-full")
                video_model = ui.input(
                    "视频片段分析模型",
                    value=settings["qwen_video_model"],
                ).classes("w-full")
            wan_base = ui.input(
                "百炼 Workspace API Base URL（Wan / Qwen Image）",
                value=settings["wan_base_url"],
                placeholder="https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1",
            ).classes("w-full")
            ui.label(
                "角色参考图和镜头首帧直接调用 qwen-image-3.0；共用此 Workspace 地址和百炼 API Key。"
            ).classes("text-xs muted")
            wan_model = ui.input(
                "Wan 视频模型 ID",
                value=settings["wan_model"],
            ).classes("w-full")

        ui.label(
            "接口测试只查询健康状态和模型列表，或检查本机程序；不会上传音视频，也不会调用文本、图片或视频生成。"
            "外部自定义服务可能按请求计费，因此会跳过。"
        ).classes("text-sm muted")

        test_results = ui.column().classes("w-full gap-2")

        async def test_connections() -> None:
            test_button.disable()
            test_results.clear()
            with test_results:
                with ui.row().classes("items-center gap-2"):
                    ui.spinner("dots", size="22px", color="deep-purple-3")
                    ui.label("正在检查接口…").classes("text-sm muted")
            try:
                results = await test_service_connections(
                    {
                        "scene_api_url": scene_api_url.value.strip(),
                        "asr_url": asr_url.value.strip(),
                        "qwen_base_url": qwen_base.value.strip(),
                        "dashscope_api_key": api_key.value.strip(),
                        "wan_base_url": wan_base.value.strip(),
                        "ffmpeg_path": settings["ffmpeg_path"],
                        "ffprobe_path": settings["ffprobe_path"],
                    }
                )
            except Exception as exc:
                test_results.clear()
                with test_results:
                    ui.label(f"接口测试失败：{exc}").classes("text-sm text-red-3")
            else:
                test_results.clear()
                ok_count = sum(result["status"] == "ok" for result in results)
                error_count = sum(result["status"] == "error" for result in results)
                skipped_count = sum(result["status"] == "skipped" for result in results)
                with test_results:
                    with ui.row().classes("items-center gap-3"):
                        ui.label("测试结果").classes("section-title")
                        ui.badge(f"正常 {ok_count}", color="green-7")
                        if error_count:
                            ui.badge(f"异常 {error_count}", color="red-7")
                        if skipped_count:
                            ui.badge(f"跳过 {skipped_count}", color="grey-7")
                    with ui.grid(columns=1).classes("w-full md:grid-cols-2 gap-2"):
                        for result in results:
                            status = result["status"]
                            icon, color = {
                                "ok": ("check_circle", "text-green-4"),
                                "warning": ("info", "text-amber-4"),
                                "error": ("error", "text-red-4"),
                                "skipped": ("skip_next", "text-slate-400"),
                            }[status]
                            with ui.card().classes("metric p-3"):
                                with ui.row().classes("items-start gap-2"):
                                    ui.icon(icon).classes(color)
                                    with ui.column().classes("gap-1"):
                                        ui.label(result["name"]).classes("font-semibold")
                                        ui.label(result["message"]).classes(
                                            "text-xs muted"
                                        )
            finally:
                test_button.enable()

        with ui.row().classes("items-center gap-3"):
            test_button = ui.button(
                "测试所有接口",
                icon="sensors",
                on_click=test_connections,
            ).props("outline color=cyan-4")

        def save() -> None:
            save_settings(
                username,
                {
                    "scene_api_url": scene_api_url.value.strip(),
                    "asr_url": asr_url.value.strip(),
                    "qwen_base_url": qwen_base.value.strip(),
                    "qwen_frame_model": frame_model.value.strip(),
                    "qwen_video_model": video_model.value.strip(),
                    "dashscope_api_key": api_key.value.strip(),
                    "wan_base_url": wan_base.value.strip(),
                    "wan_model": wan_model.value.strip(),
                }
            )
            ui.notify("设置已保存到本机。", type="positive")

        ui.button("保存服务设置", icon="save", on_click=save).props(
            "unelevated color=deep-purple-5"
        ).classes("self-start")


@ui.page("/accounts")
def accounts_page() -> None:
    if not _require_login():
        return
    if not _is_admin():
        ui.navigate.to("/")
        return
    _shell("accounts")
    with ui.column().classes("max-w-5xl mx-auto w-full px-5 md:px-8 py-8 gap-6"):
        ui.label("账号管理").classes("eyebrow")
        ui.label("创建账号并维护登录密码").classes(
            "text-3xl font-bold tracking-tight"
        )
        ui.label(
            "账号和明文密码存储在项目根目录 users.json。此文件只保存在本机，不会提交到 GitHub。"
        ).classes("muted")

        with ui.card().classes("surface w-full p-6 gap-4"):
            ui.label("添加账号").classes("section-title")
            with ui.row().classes("w-full items-end gap-3"):
                new_username = ui.input("新账号").classes("flex-1")
                new_password = ui.input(
                    "初始密码", password=True, password_toggle_button=True
                ).classes("flex-1")

                def add_account() -> None:
                    try:
                        create_user(
                            str(new_username.value or ""),
                            str(new_password.value or ""),
                        )
                    except Exception as exc:
                        ui.notify(str(exc), type="negative", position="top")
                        return
                    ui.notify("账号已创建。", type="positive", position="top")
                    ui.navigate.reload()

                ui.button("创建账号", icon="person_add", on_click=add_account).props(
                    "unelevated color=deep-purple-5"
                )

        with ui.card().classes("surface w-full p-6 gap-4"):
            ui.label("现有账号").classes("section-title")
            for user in load_users():
                account_username = str(user["username"])
                with ui.row().classes(
                    "w-full items-center gap-3 border-b border-slate-700/50 pb-3"
                ):
                    with ui.column().classes("min-w-32 gap-1"):
                        ui.label(account_username).classes("font-semibold")
                        if user.get("is_admin"):
                            ui.badge("管理员", color="deep-purple-5")
                    reset_password = ui.input(
                        "输入新密码（至少 8 位）",
                        password=True,
                        password_toggle_button=True,
                    ).classes("flex-1")

                    def reset_account_password(
                        target: str = account_username,
                        password_field: Any = reset_password,
                    ) -> None:
                        try:
                            update_user_password(
                                target, str(password_field.value or "")
                            )
                        except Exception as exc:
                            ui.notify(str(exc), type="negative", position="top")
                            return
                        ui.notify(f"{target} 的密码已更新。", type="positive", position="top")
                        ui.navigate.reload()

                    ui.button(
                        "更新密码",
                        icon="key",
                        on_click=reset_account_password,
                    ).props("outline color=cyan-4")
                    if account_username != "admin":

                        def remove_account(target: str = account_username) -> None:
                            try:
                                delete_user(target)
                            except Exception as exc:
                                ui.notify(str(exc), type="negative", position="top")
                                return
                            ui.notify(f"账号 {target} 已删除。", type="positive", position="top")
                            ui.navigate.reload()

                        ui.button(
                            "删除",
                            icon="delete_outline",
                            on_click=remove_account,
                        ).props("flat color=red-4")


def configure_static_files() -> None:
    (DATA_ROOT / "projects").mkdir(parents=True, exist_ok=True)
    app.add_middleware(LoginRequiredMiddleware)
    app.add_media_files("/local-media", str(DATA_ROOT / "projects"))
    output_dir = PROJECT_ROOT / "output"
    if output_dir.is_dir():
        app.add_media_files("/existing-output", str(output_dir))
