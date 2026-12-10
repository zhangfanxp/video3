# 爆款视频复刻工作台

本地视频创作工作台，使用 NiceGUI 构建。系统账号保存在项目根目录的 `users.json`；每个账号的服务地址、模型名和 API Key 单独保存在 `.env`。项目素材保存在 `data/projects/`。本项目没有 MySQL：SQLite 保存工作台项目状态，项目内容同时按阶段写入本地 JSON 文件，方便查看和备份。

## macOS 首次部署

建议使用 Python 3.12。项目根目录的 `.python-version` 和 `pyproject.toml` 已固定在 Python 3.12；`uv sync` 会创建 `.venv`、解析并安装依赖。安装 Python 与管理项目环境的官方说明见 [uv 安装指南](https://docs.astral.sh/uv/getting-started/installation/)、[Python 版本管理](https://docs.astral.sh/uv/guides/install-python/)和[项目使用指南](https://docs.astral.sh/uv/guides/projects/)。

首次部署先从示例创建本地配置文件：

```bash
cp .env.example .env
```

在 `.env` 中生成会话密钥，并填写需要的百炼 API Key。首次启动会创建 `users.json`，默认管理员账号为 `admin`，密码为 `1qaz2wsx`。`.env`、`users.json`、用户视频、生成文件和数据库都不会提交到 GitHub。

### 1. 安装 uv 与 FFmpeg

如果 Mac 已安装 Homebrew：

```bash
brew install uv ffmpeg
```

也可以按 uv 官方安装脚本安装 uv：

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
brew install ffmpeg
```

安装完成后，若终端找不到 `uv`，关闭并重新打开终端，再运行 `uv --version`。

### 2. 创建 Python 环境并安装依赖

```bash
cd /path/to/爆款视频复刻
uv python install 3.12
uv sync
```

`uv sync` 会在项目目录生成 `.venv/` 和 `uv.lock`。以后重新打开项目时，uv 会依据锁文件同步依赖。

### 3. 配置 API Key 并启动本地服务

打开项目根目录的 `.env`，填写会话密钥和百炼 API Key：

```bash
open -e .env
```

首次启动会在项目根目录创建 `users.json`，其中保存账号和明文密码。初始管理员账号为 `admin`，密码为 `1qaz2wsx`。登录后请在「账号管理」中尽快修改初始密码；管理员也可以创建账号、重置密码或删除普通账号。该文件已加入 Git 忽略规则，不会上传到 GitHub。

`APP_SESSION_SECRET` 必须设置为随机长字符串，可用下列命令生成，再复制到 `.env`：

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
```

工作台默认监听 `127.0.0.1:8080`。通过 Cloudflare Tunnel 对外提供服务时保留 `APP_COOKIE_SECURE=true`；直接用本机 HTTP 测试且浏览器未保存登录状态时，可以临时改为 `false`。

服务地址已经预填为：

- VibeVoice-ASR：`http://127.0.0.1:7862/api/asr`
- Qwen Image 3.0：直接调用阿里云百炼 Workspace API，不依赖本地图像服务。

PySceneDetect 已作为 Python 依赖安装，拆镜默认直接在本机运行，不需要单独启动 HTTP 服务。启动 VibeVoice-ASR 服务，并确认百炼 API Key 已填写。Qwen Image 3.0 由工作台直接调用百炼，无需本地图像服务。然后从项目根目录启动工作台：

```bash
uv run python app.py
```

浏览器打开 <http://127.0.0.1:8080>。停止服务时，在运行工作台的终端按 `Control-C`。

## 通过 Cloudflare Tunnel 绑定域名

先在 Cloudflare 账户中添加并启用自己的域名，然后在运行工作台的电脑上安装 `cloudflared`。macOS 可用 Homebrew：

```bash
brew install cloudflared
cloudflared tunnel login
cloudflared tunnel create video-recreation
cloudflared tunnel route dns video-recreation video.example.com
```

将 `video.example.com` 换成自己的域名。创建隧道后，在 `~/.cloudflared/config.yml` 写入以下配置，并把 UUID 与凭据文件路径替换为 `cloudflared tunnel create` 输出的值：

```yaml
tunnel: <TUNNEL-UUID>
credentials-file: /Users/<macOS-用户名>/.cloudflared/<TUNNEL-UUID>.json

ingress:
  - hostname: video.example.com
    service: http://127.0.0.1:8080
  - service: http_status:404
```

分别在两个终端启动工作台和隧道：

```bash
uv run python app.py
```

```bash
cloudflared tunnel run video-recreation
```

然后通过 `https://video.example.com` 访问。Cloudflare Tunnel 的本地管理流程和配置字段见 [Cloudflare 官方指南](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/create-local-tunnel/)。

对外开放前，请在「账号管理」中更改默认管理员密码，并设置随机 `APP_SESSION_SECRET`。不要把 `.env`、`users.json`、Cloudflare Tunnel 凭据文件或含用户素材的 `data/`、`output/` 目录提交到 GitHub。

### 常用操作

```bash
# 在项目环境中运行 Python 命令
uv run python --version

# 更新依赖锁定文件并同步环境
uv lock --upgrade
uv sync
```

## 工作流

1. 上传源视频并为项目命名；项目创建后会自动拆镜、提取镜头片段和候选首帧、逐镜执行 VibeVoice-ASR，并分析主要角色。
2. PySceneDetect 定位镜头切点，FFmpeg 导出每段静音片段和 PNG 候选首帧。
3. 按每个镜头的起止时间提取音频并调用 VibeVoice-ASR；局部时间戳会换算回原视频时间轴。原对白只作为剧情参考。
4. 使用 qwen3.7-flash 分析代表性镜头，估算主要角色数量与画面呈现性别，并按男一号、女一号、男二号、女二号等顺序起草独立角色 Prompt；角色参考图可由 Qwen Image 3.0 生成或由用户上传，所有版本保留在「历史图片」中。用户选择「最终定妆照」后，分镜首帧会使用对应角色的定妆照；重新分析角色时也会保留匹配角色的图片历史。
5. 使用 qwen3.8-flash 分析每个静音镜头片段及对应 ASR 文本，起草剧情摘要和 Wan Prompt；ASR 对白逐句复制到新对白中，用户可编辑台词并为每句指定说话人。
6. 用户编辑新对白和 Wan Prompt，按需设置 3–15 秒生成时长，再调用 Wan3.0-video 首帧图生视频，生成 480P MP4 片段。
7. FFmpeg 统一规格并合成终版 MP4，可添加 BGM、音效和字幕。

## 项目文件保存结构

每个新项目在 `data/projects/<项目ID>/` 下保存，项目状态每次变更都会同步写入 `project.json`。各阶段文件包括：

```text
data/
├── workspace.sqlite3                 # 本机项目列表索引（SQLite，不是 MySQL）
└── projects/<项目ID>/
    ├── project.json                  # 完整项目状态快照
    ├── source/source.mp4             # 上传的源视频（保留原扩展名）
    ├── analysis/scenes.json          # 拆镜结果
    ├── analysis/shot-01-silent.mp4   # 给视频理解模型用的静音代理片段
    ├── clips/shot-01.mp4             # 原片拆出的镜头片段（保留原音）
    ├── frames/source/shot-01.png     # 原片候选首帧
    ├── transcript/transcript.json    # ASR 原始响应、转写文本与时间戳
    ├── prompts/character.json        # 角色分析结果、各角色 Prompt 与确认状态
    ├── prompts/shots/shot-01.json    # 每镜头图片/视频 Prompt、对白和状态
    ├── images/                       # 角色参考图与新场景首帧
    ├── videos/                       # Wan 生成的分镜 MP4
    ├── post/                         # 上传的 BGM、音效等后期素材
    └── final/
        ├── composition.json          # 合成参数、字幕和素材路径
        ├── captions.srt              # 可选字幕文件
        └── final-video.mp4           # 最终合成视频
```

工作台不连接 MySQL。项目 JSON 文件是可直接查看和备份的本地文本记录，SQLite 保存工作台里的项目状态；生成的图片会保存为 PNG，上传的角色参考图会规范化为 JPEG 或 PNG，视频保存为 MP4。要备份完整项目，复制 `data/projects/` 和 `data/workspace.sqlite3`。API Key 保存在根目录 `.env`，不要将它分享或提交到代码仓库。

## 服务配置

工作台的「服务设置」页会将当前账号的地址、模型名和密钥保存到项目根目录 `.env` 的 `APP_USER_SETTINGS_JSON` 配置中。各账号的配置相互独立；新账号使用默认服务地址和模型名，需要分别填写自己的百炼 API Key。原有 `.env` 全局配置会在首次启动时迁移给 `admin`。

- PySceneDetect：默认直接调用已安装的本地 Python 库，不需要单独运行服务。若要使用自定义 HTTP API，可在设置页填写 multipart POST 地址（字段 `file`、`threshold`）；同步接口可直接返回场景列表，异步接口可返回 `202` 与 `task_id`，工作台会轮询任务并读取结果。异步调用会关闭 API 侧图片/视频导出，由工作台统一提取镜头片段和候选首帧；配置的路由返回 404 时会回退到本地库。
- VibeVoice-ASR：默认 `http://127.0.0.1:7862/api/asr`。
- Qwen 多模态接口：使用 `.env` 中的百炼 Base URL，`qwen3.7-flash` 负责图片 Prompt，`qwen3.8-flash` 负责视频镜头分析；填写 `DASHSCOPE_API_KEY`。
- Wan3.0-video：使用 `.env` 中的百炼视频 API Base URL 和模型名，提交 480P 任务。
- 角色参考图与镜头首帧：直接调用阿里云百炼 `qwen-image-3.0`，使用 `DASHSCOPE_API_KEY` 和 Workspace API Base URL（默认值与 Wan 视频接口共用 Workspace）；图生图参考帧以 Data URL 传入。生成结果会转换并以 PNG 保存。

百炼输入使用 Base64 Data URL 传送提取的 PNG 单帧或静音镜头片段。生成视频使用首帧模式，Wan 只接收新首帧和人工确认过的视频 Prompt/新对白，不会收到原片视频或原片音轨。

## 代码结构

- `app.py`：应用入口。
- `video_recreation/ui.py`：NiceGUI 页面与交互。
- `video_recreation/workflow.py`：项目工作流与模型 Prompt。
- `video_recreation/providers.py`：Qwen、VibeVoice-ASR、图像 API 和 Wan 接口。
- `video_recreation/media.py`：PySceneDetect、FFmpeg、FFprobe 与最终合成。
- `video_recreation/store.py`：SQLite 索引和本地 JSON 阶段记录。
- `.env`：会话设置和按账号隔离的服务地址、模型名及密钥，已加入 Git 忽略。
- `users.json`：系统账号和明文密码，已加入 Git 忽略；首次启动时自动创建默认管理员。
- `.env.example`：新部署时复制使用的配置模板，不含真实密钥。
- `data/`：SQLite 项目索引和每个项目的素材/JSON 文件。
- `output/`：本机示例及中间素材，不纳入代码仓库。

当前账号体系用于登录和隔离模型/服务配置。项目列表和 `data/` 项目素材仍由所有已登录账号共用。
