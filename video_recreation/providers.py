from __future__ import annotations

import base64
import asyncio
from io import BytesIO
import importlib.metadata
import ipaddress
import json
import mimetypes
import re
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from openai import OpenAI


class ProviderError(RuntimeError):
    pass


class SceneApiNotFoundError(ProviderError):
    """The configured optional scene API endpoint does not exist."""


def _connection_result(
    name: str, status: str, message: str
) -> dict[str, str]:
    return {"name": name, "status": status, "message": message}


def _safe_to_probe_without_inference(
    url: str, *, metadata_request: bool = False
) -> bool:
    """Only ping local services and Alibaba endpoints with metadata requests."""
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        if host == "localhost":
            return True
        try:
            if ipaddress.ip_address(host).is_loopback:
                return True
        except ValueError:
            pass
        return metadata_request and (
            host.endswith(".aliyuncs.com") or host == "aliyuncs.com"
        )
    except ValueError:
        return False


def _bailian_models_url(base_url: str) -> str:
    parsed = urlsplit(base_url.strip().rstrip("/"))
    path = parsed.path.rstrip("/")
    if path.endswith("/api/v1/models"):
        pass
    elif path.endswith("/api/v1"):
        path += "/models"
    elif path.endswith("/compatible-mode/v1"):
        path = path[: -len("/compatible-mode/v1")] + "/api/v1/models"
    else:
        path += "/api/v1/models"
    return urlunsplit(parsed._replace(path=path, query="", fragment=""))


def _asr_health_url(endpoint: str) -> str:
    parsed = urlsplit(endpoint.strip())
    path = parsed.path.rstrip("/")
    if path.endswith("/api/asr"):
        path = path[: -len("/api/asr")]
    else:
        path = path.rsplit("/", 1)[0] if "/" in path else ""
    return urlunsplit(parsed._replace(path=f"{path}/health", query="", fragment=""))


def _http_probe_result(
    name: str, response: httpx.Response, *, allow_method_not_allowed: bool = False
) -> dict[str, str]:
    status_code = response.status_code
    if 200 <= status_code < 300:
        return _connection_result(name, "ok", f"接口响应正常（HTTP {status_code}）。")
    if allow_method_not_allowed and status_code == 405:
        return _connection_result(
            name,
            "warning",
            "接口地址可达；服务只接受媒体处理请求，测试未上传文件。",
        )
    if status_code in (401, 403):
        message = "接口可达，但 API Key 或权限未通过。"
    elif status_code == 404:
        message = "接口路径不存在（HTTP 404）。"
    else:
        message = f"接口返回 HTTP {status_code}。"
    return _connection_result(name, "error", message)


async def test_service_connections(settings: dict[str, Any]) -> list[dict[str, str]]:
    """Check configured services using only health/catalog GET requests.

    Never submit media or invoke text, image, or video generation here. Custom
    remote services are skipped because their provider may bill arbitrary GETs.
    """
    results: dict[str, dict[str, str]] = {}
    timeout = httpx.Timeout(5.0, connect=3.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:

        async def get_result(
            name: str,
            url: str,
            headers: dict[str, str] | None = None,
            *,
            allow_method_not_allowed: bool = False,
        ) -> None:
            try:
                response = await client.get(url, headers=headers)
                results[name] = _http_probe_result(
                    name, response, allow_method_not_allowed=allow_method_not_allowed
                )
            except httpx.TimeoutException:
                results[name] = _connection_result(name, "error", "连接超时。")
            except httpx.RequestError as exc:
                results[name] = _connection_result(
                    name, "error", f"无法连接：{type(exc).__name__}。"
                )

        async def add_http_probe(
            name: str,
            url: str,
            headers: dict[str, str] | None = None,
            *,
            allow_method_not_allowed: bool = False,
            metadata_request: bool = False,
        ) -> None:
            if not url.strip():
                results[name] = _connection_result(name, "skipped", "未配置。")
            elif not _safe_to_probe_without_inference(
                url, metadata_request=metadata_request
            ):
                results[name] = _connection_result(
                    name,
                    "skipped",
                    "外部自定义服务可能按请求计费，已跳过以避免产生费用。",
                )
            else:
                await get_result(
                    name,
                    url,
                    headers,
                    allow_method_not_allowed=allow_method_not_allowed,
                )

        async def probe_asr() -> None:
            endpoint = str(settings.get("asr_url", "")).strip()
            name = "VibeVoice-ASR"
            if not endpoint:
                results[name] = _connection_result(name, "skipped", "未配置。")
                return
            health_url = _asr_health_url(endpoint)
            await add_http_probe(name, health_url)

        async def probe_qwen() -> None:
            name = "Qwen 文本模型 API"
            base_url = str(settings.get("qwen_base_url", "")).strip()
            api_key = str(settings.get("dashscope_api_key", "")).strip()
            if not base_url or not api_key:
                results[name] = _connection_result(
                    name, "error", "请填写 Qwen Base URL 和百炼 API Key。"
                )
                return
            endpoint = base_url.rstrip("/")
            if not endpoint.endswith("/models"):
                endpoint += "/models"
            await add_http_probe(
                name,
                endpoint,
                {"Authorization": f"Bearer {api_key}"},
                metadata_request=True,
            )

        async def probe_bailian_workspace() -> None:
            name = "百炼图像 / 视频 Workspace API"
            base_url = str(settings.get("wan_base_url", "")).strip()
            api_key = str(settings.get("dashscope_api_key", "")).strip()
            if not base_url or not api_key:
                results[name] = _connection_result(
                    name, "error", "请填写 Workspace Base URL 和百炼 API Key。"
                )
                return
            await add_http_probe(
                name,
                _bailian_models_url(base_url),
                {"Authorization": f"Bearer {api_key}"},
                metadata_request=True,
            )

        async def probe_scene_api() -> None:
            name = "PySceneDetect API"
            endpoint = str(settings.get("scene_api_url", "")).strip()
            if not endpoint:
                results[name] = _connection_result(
                    name, "skipped", "未配置（当前使用本地 PySceneDetect）。"
                )
                return
            await add_http_probe(
                name, endpoint, allow_method_not_allowed=True
            )

        async def probe_local_tools() -> None:
            for key, label in (("ffmpeg_path", "FFmpeg"), ("ffprobe_path", "FFprobe")):
                executable = shutil.which(str(settings.get(key, "")))
                if not executable:
                    results[label] = _connection_result(
                        label, "error", "找不到可执行文件。"
                    )
                    continue
                try:
                    completed = await asyncio.to_thread(
                        subprocess.run,
                        [executable, "-version"],
                        capture_output=True,
                        text=True,
                        timeout=4,
                        check=False,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    results[label] = _connection_result(
                        label, "error", "无法正常启动。"
                    )
                else:
                    results[label] = _connection_result(
                        label,
                        "ok" if completed.returncode == 0 else "error",
                        "可正常运行。" if completed.returncode == 0 else "启动检查失败。",
                    )
            try:
                version = importlib.metadata.version("scenedetect")
                results["本地 PySceneDetect"] = _connection_result(
                    "本地 PySceneDetect", "ok", f"已安装（{version}）。"
                )
            except importlib.metadata.PackageNotFoundError:
                results["本地 PySceneDetect"] = _connection_result(
                    "本地 PySceneDetect", "error", "未安装。"
                )

        await asyncio.gather(
            probe_asr(),
            probe_qwen(),
            probe_bailian_workspace(),
            probe_scene_api(),
            probe_local_tools(),
        )

    order = [
        "PySceneDetect API",
        "本地 PySceneDetect",
        "VibeVoice-ASR",
        "Qwen 文本模型 API",
        "百炼图像 / 视频 Workspace API",
        "FFmpeg",
        "FFprobe",
    ]
    return [results[name] for name in order]


def _openai_client(base_url: str, api_key: str) -> OpenAI:
    if not base_url.strip():
        raise ProviderError("请先在「服务设置」里填写模型 API 地址。")
    return OpenAI(
        api_key=api_key or "local",
        base_url=base_url.rstrip("/") + "/",
        timeout=600.0,
        max_retries=2,
    )


def _bailian_image_endpoint(base_url: str) -> str:
    base_url = base_url.strip().rstrip("/")
    if not base_url:
        raise ProviderError("请在「服务设置」里填写百炼 Workspace API Base URL。")
    parsed = urlsplit(base_url)
    path = parsed.path.rstrip("/")
    image_path = "/api/v1/services/aigc/multimodal-generation/generation"
    service_path = "/services/aigc/multimodal-generation/generation"
    compatible_suffix = "/compatible-mode/v1"
    if path.endswith(image_path):
        pass
    elif path.endswith("/api/v1"):
        path += service_path
    elif path.endswith(compatible_suffix):
        path = path[: -len(compatible_suffix)] + image_path
    else:
        path += image_path
    return urlunsplit(parsed._replace(path=path))


def _bailian_image_bytes(value: Any) -> bytes:
    if isinstance(value, dict):
        value = value.get("url") or value.get("image") or value.get("b64_json")
    if not isinstance(value, str) or not value:
        raise ProviderError("百炼响应中没有有效的图片内容。")
    if value.startswith("data:"):
        header, separator, encoded = value.partition(",")
        if not separator or ";base64" not in header:
            raise ProviderError("百炼返回了无法识别的图片 Data URL。")
        try:
            return base64.b64decode(encoded)
        except Exception as exc:
            raise ProviderError(f"百炼图片 Base64 解码失败：{exc}") from exc
    if value.startswith("https://"):
        try:
            response = httpx.get(value, timeout=180.0, follow_redirects=True)
            response.raise_for_status()
            return response.content
        except Exception as exc:
            raise ProviderError(f"无法下载百炼生成的图片：{exc}") from exc
    try:
        return base64.b64decode(value, validate=True)
    except Exception as exc:
        raise ProviderError("百炼返回了无法识别的图片格式。") from exc


def _generate_bailian_image(
    settings: dict[str, Any],
    prompt: str,
    reference_image: str | Path | None,
    size: str,
) -> bytes:
    api_key = str(settings.get("dashscope_api_key", "")).strip()
    if not api_key:
        raise ProviderError("请先在「服务设置」里填写百炼 API Key。")
    size_match = re.fullmatch(r"\s*(\d{1,5})\s*[xX*×]\s*(\d{1,5})\s*", size)
    if not size_match:
        raise ProviderError(f"无法识别图像尺寸：{size}")
    content: list[dict[str, str]] = []
    if reference_image:
        content.append({"image": file_data_url(reference_image)})
    content.append({"text": prompt})
    payload = {
        "model": "qwen-image-3.0",
        "input": {"messages": [{"role": "user", "content": content}]},
        "parameters": {
            "n": 1,
            "size": f"{size_match.group(1)}*{size_match.group(2)}",
            "prompt_extend": True,
            "watermark": False,
            "response_format": "b64_json",
        },
    }
    endpoint = _bailian_image_endpoint(str(settings.get("wan_base_url", "")))
    try:
        response = httpx.post(
            endpoint,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            json=payload,
            timeout=httpx.Timeout(600.0, connect=15.0),
        )
        try:
            result = response.json()
        except ValueError as exc:
            raise ProviderError(
                f"百炼返回了非 JSON 响应（HTTP {response.status_code}）。"
            ) from exc
        if response.is_error or result.get("code"):
            code = result.get("code") or response.status_code
            message = result.get("message") or result.get("detail") or "请求失败"
            request_id = result.get("request_id") or response.headers.get(
                "x-request-id", ""
            )
            suffix = f"，request_id={request_id}" if request_id else ""
            raise ProviderError(f"百炼图像 API 错误 {code}：{message}{suffix}")
    except httpx.RequestError as exc:
        raise ProviderError(f"连接百炼 Qwen Image API 失败：{exc}") from exc
    except ProviderError:
        raise
    except Exception as exc:
        raise ProviderError(f"百炼 Qwen Image API 调用失败：{exc}") from exc

    try:
        choices = result.get("output", {}).get("choices", [])
        for choice in choices:
            items = choice.get("message", {}).get("content", [])
            if isinstance(items, dict):
                items = [items]
            for item in items:
                if isinstance(item, dict) and item.get("image"):
                    return _bailian_image_bytes(item["image"])
    except (AttributeError, TypeError) as exc:
        raise ProviderError("百炼响应格式不符合 Qwen Image 接口约定。") from exc
    raise ProviderError("百炼响应中没有返回生成图片。")


def file_data_url(path: str | Path) -> str:
    file_path = Path(path)
    if not file_path.is_file():
        raise ProviderError(f"找不到素材文件：{file_path}")
    mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    encoded = base64.b64encode(file_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ).strip()
    return str(content or "").strip()


def chat_completion(
    settings: dict[str, Any],
    model: str,
    system_prompt: str,
    user_prompt: str,
    image_path: str | Path | None = None,
    video_path: str | Path | None = None,
) -> str:
    content: list[dict[str, Any]] = []
    if image_path:
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": file_data_url(image_path)},
            }
        )
    if video_path:
        content.append(
            {
                "type": "video_url",
                "video_url": {"url": file_data_url(video_path)},
            }
        )
    content.append({"type": "text", "text": user_prompt})
    client = _openai_client(
        str(settings.get("qwen_base_url", "")),
        str(settings.get("dashscope_api_key", "")),
    )
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content},
            ],
            extra_body={"enable_thinking": True},
        )
    except Exception as exc:
        raise ProviderError(f"{model} 调用失败：{exc}") from exc
    if not response.choices:
        raise ProviderError(f"{model} 没有返回内容。")
    return _content_text(response.choices[0].message.content)


def parse_json_object(text: str) -> dict[str, Any]:
    candidate = text.strip()
    fence = chr(96) * 3
    if candidate.startswith(fence):
        candidate = re.sub(r"^" + re.escape(fence) + r"(?:json)?\s*", "", candidate)
        candidate = re.sub(r"\s*" + re.escape(fence) + r"$", "", candidate)
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start < 0 or end <= start:
            raise ProviderError("模型返回的内容不是可解析的 JSON，请重试或手动填写。")
        try:
            value = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ProviderError(f"模型返回的 JSON 格式有误：{exc}") from exc
    if not isinstance(value, dict):
        raise ProviderError("模型返回的内容应为 JSON 对象。")
    return value


def _time_seconds(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "0").strip()
    try:
        return float(text)
    except ValueError:
        parts = text.split(":")
        if len(parts) == 3:
            return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return float(parts[0]) * 60 + float(parts[1])
        raise ProviderError(f"无法识别 PySceneDetect 时间格式：{text}")


def detect_scenes_api(
    endpoint: str,
    video_path: str | Path,
    threshold: float = 27.0,
) -> list[dict[str, Any]]:
    path = Path(video_path)
    if not endpoint.strip():
        raise ProviderError("PySceneDetect API 地址不能为空。")
    try:
        with path.open("rb") as handle:
            response = httpx.post(
                endpoint,
                files={"file": (path.name, handle, "application/octet-stream")},
                data={
                    "threshold": str(threshold),
                    "options": json.dumps(
                        {
                            "detector": "content",
                            "content_threshold": threshold,
                            "save_images": False,
                            "split_video": False,
                        }
                    ),
                },
                timeout=1800.0,
            )
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict) and payload.get("task_id"):
            task_id = str(payload["task_id"])
            status_url = urljoin(
                endpoint,
                str(payload.get("status_url") or f"/api/tasks/{task_id}"),
            )
            result_url = urljoin(
                endpoint,
                str(payload.get("result_url") or f"/api/tasks/{task_id}/result"),
            )
            deadline = time.monotonic() + 1800.0
            while time.monotonic() < deadline:
                state_response = httpx.get(status_url, timeout=30.0)
                state_response.raise_for_status()
                state = state_response.json()
                status = str(state.get("status", "")).lower()
                if status == "completed":
                    final_result_url = urljoin(
                        endpoint, str(state.get("result_url") or result_url)
                    )
                    result_response = httpx.get(final_result_url, timeout=120.0)
                    result_response.raise_for_status()
                    payload = result_response.json()
                    break
                if status in {"failed", "interrupted", "cancelled"}:
                    raise ProviderError(
                        "PySceneDetect 任务失败："
                        + str(state.get("error") or state.get("message") or status)
                    )
                if status not in {"queued", "pending", "running", "processing"}:
                    raise ProviderError(
                        f"PySceneDetect 返回未知任务状态：{status or '空状态'}"
                    )
                time.sleep(1.0)
            else:
                raise ProviderError(
                    f"等待 PySceneDetect 任务超时（任务 ID：{task_id}）。"
                )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise SceneApiNotFoundError(
                f"PySceneDetect API 路由不存在（404）：{endpoint}"
            ) from exc
        raise ProviderError(f"PySceneDetect API 调用失败：{exc}") from exc
    except Exception as exc:
        raise ProviderError(f"PySceneDetect API 调用失败：{exc}") from exc
    items: Any = payload
    if isinstance(payload, dict):
        items = payload.get("scenes") or payload.get("data") or payload.get("result")
        if isinstance(items, dict):
            items = items.get("scenes") or items.get("segments")
    if not isinstance(items, list):
        raise ProviderError(
            "PySceneDetect API 应返回 JSON 数组，或包含 scenes 列表的 JSON 对象。"
        )
    scenes = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        start = item.get(
            "start",
            item.get("start_sec", item.get("start_seconds", item.get("start_time"))),
        )
        end = item.get(
            "end",
            item.get("end_sec", item.get("end_seconds", item.get("end_time"))),
        )
        if start is None or end is None:
            continue
        scenes.append(
            {
                "start": _time_seconds(start),
                "end": _time_seconds(end),
                "name": str(
                    item.get("name")
                    or item.get("id")
                    or item.get("scene_id")
                    or f"镜头 {index:02d}"
                ),
            }
        )
    if not scenes:
        raise ProviderError("PySceneDetect API 没有返回有效的 start/end 场景列表。")
    return scenes


def generate_image(
    settings: dict[str, Any],
    prompt: str,
    output_path: str | Path,
    reference_image: str | Path | None = None,
    size: str = "1024x1024",
) -> Path:
    try:
        image_bytes = _generate_bailian_image(
            settings, prompt, reference_image, size
        )
    except Exception as exc:
        raise ProviderError(f"百炼图像生成失败：{exc}") from exc
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image

        with Image.open(BytesIO(image_bytes)) as image:
            has_alpha = "A" in image.getbands() or "transparency" in image.info
            mode = "RGBA" if has_alpha else "RGB"
            image.convert(mode).save(target, format="PNG")
    except Exception as exc:
        raise ProviderError(f"图像结果无法转换为 PNG：{exc}") from exc
    return target


async def transcribe_audio(
    settings: dict[str, Any], video_path: str | Path
) -> dict[str, Any]:
    endpoint = str(settings.get("asr_url", "")).strip()
    if not endpoint:
        raise ProviderError("请在「服务设置」里填写 VibeVoice-ASR 地址。")
    path = Path(video_path)
    if not path.is_file():
        raise ProviderError(f"找不到原视频：{path}")
    try:
        async with httpx.AsyncClient(timeout=3600.0) as client:
            with path.open("rb") as handle:
                response = await client.post(
                    endpoint,
                    files={"file": (path.name, handle, "application/octet-stream")},
                    data={"output_format": "json"},
                )
            response.raise_for_status()
            try:
                return response.json()
            except ValueError:
                return {"text": response.text, "segments": []}
    except Exception as exc:
        raise ProviderError(f"VibeVoice-ASR 调用失败：{exc}") from exc


async def generate_wan_video(
    settings: dict[str, Any],
    prompt: str,
    first_frame: str | Path,
    output_path: str | Path,
    duration: float,
    ratio: str = "adaptive",
    poll_interval: float = 8.0,
    max_wait_seconds: int = 1800,
    on_task_created: Callable[[str], None] | None = None,
) -> tuple[Path, str]:
    import asyncio
    import time

    base_url = str(settings.get("wan_base_url", "")).rstrip("/")
    api_key = str(settings.get("dashscope_api_key", ""))
    if not base_url or not api_key:
        raise ProviderError("请在「服务设置」里填写 Wan API 地址和百炼 API Key。")
    frame_url = file_data_url(first_frame)
    duration_seconds = max(2, min(30, round(float(duration))))
    endpoint = f"{base_url}/services/aigc/video-generation/video-synthesis"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-DashScope-Async": "enable",
    }
    payload = {
        "model": str(settings.get("wan_model", "wan3.0-video")),
        "input": {
            "prompt": prompt,
            "media": [{"type": "first_frame", "url": frame_url}],
        },
        "parameters": {
            "resolution": "480P",
            "ratio": ratio,
            "duration": duration_seconds,
            "audio": True,
            "watermark": False,
            "prompt_extend": False,
        },
    }
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            created = await client.post(endpoint, headers=headers, json=payload)
            created.raise_for_status()
            created_data = created.json()
            task_id = created_data.get("output", {}).get("task_id")
            if not task_id:
                raise ProviderError(
                    f"Wan 未返回 task_id：{json.dumps(created_data, ensure_ascii=False)[:1200]}"
                )
            if on_task_created:
                on_task_created(str(task_id))
            deadline = time.monotonic() + max_wait_seconds
            while time.monotonic() < deadline:
                await asyncio.sleep(poll_interval)
                status_response = await client.get(
                    f"{base_url}/tasks/{task_id}",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                status_response.raise_for_status()
                status_data = status_response.json()
                result = status_data.get("output", {})
                status = str(result.get("task_status", "")).upper()
                if status == "SUCCEEDED":
                    video_url = result.get("video_url")
                    if not video_url:
                        raise ProviderError("Wan 任务成功，但响应里没有 video_url。")
                    target = Path(output_path)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    download = await client.get(video_url, timeout=600.0)
                    download.raise_for_status()
                    target.write_bytes(download.content)
                    return target, str(task_id)
                if status in {"FAILED", "CANCELED", "UNKNOWN"}:
                    reason = result.get("message") or result.get("code") or status
                    raise ProviderError(f"Wan 视频生成失败：{reason}")
            raise ProviderError(
                f"Wan 任务 {task_id} 等待超时。可以稍后在任务记录中继续查询。"
            )
    except ProviderError:
        raise
    except Exception as exc:
        raise ProviderError(f"Wan3.0-video 调用失败：{exc}") from exc
