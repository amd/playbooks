<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

<!-- auto-translated-disclaimer v2 -->
> [!WARNING]
> **机器翻译。**本页面由英文自动翻译，未经人工审核。其中可能包含错误，某些说明、命令、下载内容、产品可用性或其他内容可能因语言或地区而异。如内容存在任何不一致或差异，应以英文原版 playbook 为准。
<!-- auto-translated-disclaimer:end -->

<!-- @github-only -->
> [!IMPORTANT]
> This playbook uses AMD Playbooks comment tags that are interpreted by the
> AMD Playbooks site. GitHub renders the Markdown content, but not the device,
> OS, variable, or hidden-test directives.
<!-- @github-only:end -->

## 概述

[OpenHands](https://github.com/All-Hands-AI/OpenHands) 是一个 AI 软件智能体，
能够在真实的工作区中编写代码、运行命令、浏览网页和编辑文件。
你不必再从聊天窗口中复制建议，而是让智能体指向一个项目文件夹，
由它来完成工作：实现功能、修复 bug、
编写测试或讲解代码库。

[Agent Canvas](https://github.com/OpenHands/agent-canvas) 是运行 OpenHands 的推荐
浏览器 UI。只需一条 `agent-canvas` 命令，即可同时启动
智能体服务器、自动化后端和 Web 前端，这样你就可以
在浏览器中与智能体进行对话。

为了让一切都保留在你的 AMD 系统上，智能体会与 Lemonade Server 提供的
本地模型通信。Lemonade 通过与 OpenAI 兼容的 API 公开该模型，
因此 Agent Canvas 可以像配置其他任何 OpenAI 风格的端点一样配置它，
同时模型、你的代码和对话上下文全部保留在你的
机器上。

在本操作手册中，你将启动一个本地模型，启动 Agent Canvas，将其指向
该模型，并针对一个真实的项目文件夹运行你的第一个编程任务。

## 你将学到什么

- 如何启动 Lemonade Server 并确认本地模型能够响应聊天请求
- 如何通过 npm 包安装并启动 Agent Canvas
- 如何配置 Agent Canvas，使其使用本地 Lemonade 模型作为 LLM
- 如何发起 OpenHands 对话，并观察智能体在工作区中编辑文件和运行
  命令
- 如何查看智能体所做的更改，并通过后续消息引导它

## 核心概念

| 概念 | 它是什么 | 在本操作手册中的作用 |
| --- | --- | --- |
| Lemonade Server | 专为 AMD 硬件打造的本地 LLM 服务平台，提供与 OpenAI 兼容的 API。你的数据永远不会离开你的机器。 | 运行为智能体提供支持的模型。 |
| OpenHands | 一个 AI 软件智能体，可在工作区内读取和编辑文件、运行 shell 命令以及浏览网页。 | 你通过聊天驱动的智能体。 |
| Agent Canvas | 运行 OpenHands 对话并显示工具调用和文件更改的浏览器 UI 和后端。 | 启动整个技术栈并承载你的对话。 |
| 工作区 | 允许智能体读取和修改的项目文件夹。 | 智能体进行编辑和执行命令的目标。 |

<!-- @device:stx,krk,rx7900xt,rx9070xt,r9700 -->
> [!NOTE]
> 编程智能体工作流受益于更大的模型和上下文窗口。请使用至少
> 32 GB 的系统内存；对于更大的 GGUF 模型，建议使用 64 GB 或更多。
<!-- @device:end -->

## 设置内存配置

<!-- @require:memory-config -->

<!-- @device:halo_box -->
## 检查软件更新

<!-- @require:software-update -->
<!-- @device:end -->

## 前提条件


<!-- @os:linux -->
<!-- @require = dependency docs rendered on the website; @prereq = CI-only, validated and auto-installed before tests (never rendered) -->
<!-- @require:lemonade,nodejs -->
<!-- @prereq:uv,agent-canvas,lemonade-models-qwen3-6-35b-a3b,lemonade,nodejs -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @require:lemonade -->
<!-- On Windows the Agent Canvas stack runs from the Docker image (which bundles
     Node.js, uv and agent-canvas), so the host needs only Docker and the model.
     lemonade-chat-windows asserts the model is already downloaded. -->
<!-- @prereq:docker,lemonade-models-qwen3-6-35b-a3b -->
<!-- @os:end -->

你需要：

- 已安装 Lemonade Server，并且能够提供下文所述的模型。

<!-- @os:linux -->
- Node.js 22.12 或更高版本以及 `npm`（供 `agent-canvas` CLI 使用）。
- `uv`，即 Agent Canvas 用来管理智能体服务器环境的 Python 包管理器。
  如果你的系统尚未安装它，请在启动 Agent Canvas 之前
  按照 [uv 安装指南](https://docs.astral.sh/uv/getting-started/installation/)
  进行安装。
<!-- @os:end -->

<!-- @os:windows -->
- [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/)，
  已安装并正在运行。在 Windows 上，Agent Canvas 技术栈通过
  已发布的 Docker 镜像运行，该镜像捆绑了 Node.js、`uv` 和
  `@openhands/agent-canvas` 包，因此你无需在主机上安装这些组件。
<!-- @os:end -->

- 一个用于工作的项目文件夹。它可以是你希望智能体处理的任何本地 git 仓库或
  代码目录。

<!-- @var:id=lemonade_model value="Qwen3.6-35B-A3B-GGUF" -->

<!-- @os:linux -->
<!-- @test:id=prereq-clis-linux timeout=120 hidden=True -->
```bash
set -euo pipefail
export PATH="$HOME/.npm-global/bin:$HOME/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"

lemonade --version
node -v
npm -v

# uv is a required prerequisite (agent-canvas uses it to build its Python env).
# Install it only if the runner doesn't already have it.
# TODO: remove this self-provisioning once the runners ship uv by default.
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
uv --version

echo "OK: lemonade, node, npm, and uv are all available"
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=prereq-clis-windows timeout=120 hidden=True -->
```powershell
$ErrorActionPreference = "Stop"

# On Windows the Agent Canvas stack runs from the published Docker image, so the
# only host prerequisites are Lemonade and a running Docker engine. Node.js, uv,
# and agent-canvas are bundled inside the container.
lemonade --version
docker version --format "{{.Server.Version}}"

Write-Host "OK: lemonade and docker are available"
```
<!-- @test:end -->
<!-- @os:end -->

## 1. 启动 Lemonade Server

通过 Lemonade CLI 启动模型：

```bash
lemonade config set llamacpp.backend=vulkan
lemonade config set ctx_size=65536
lemonade run "Qwen3.6-35B-A3B-GGUF"
```

> **选择适合你硬件的模型。** `Qwen3.6-35B-A3B-GGUF`（约 20 GB）是一个强大的编程模型，但需要较大的内存池。如果你的设备内存或 GPU VRAM 有限，请改为从 Lemonade 模型库中选择一个较小的 GGUF 模型，并在本操作手册的全部步骤中使用该模型 ID。

> **注意：** 首次执行 `lemonade run` 时，如果模型尚不存在，则会下载该模型，这可能需要一些时间，具体取决于模型大小和你的网络连接。

Lemonade 在以下地址公开与 OpenAI 兼容的 API：

```text
http://127.0.0.1:13305/api/v1
```

## 2. 验证本地模型

确认 Lemonade 能够提供所选模型：

```bash
curl -s "http://127.0.0.1:13305/api/v1/models" | python3 -m json.tool
```

然后发送一个简短的聊天请求：

```bash
curl -sS "http://127.0.0.1:13305/api/v1/chat/completions" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "Qwen3.6-35B-A3B-GGUF",
    "messages": [
      {"role": "user", "content": "Reply with exactly: OK"}
    ],
    "temperature": 0,
    "max_tokens": 64
  }' | python3 -m json.tool
```

如果返回了 `choices` 数组，则说明 Lemonade 已为 Agent Canvas 准备就绪。

<!-- @os:linux -->
<!-- @test:id=lemonade-chat-linux timeout=1200 hidden=True -->
```bash
set -euo pipefail

models_json=""
for i in $(seq 1 120); do
  models_json="$(curl -s --max-time 2 http://127.0.0.1:13305/api/v1/models || true)"
  if [ -n "$models_json" ]; then
    break
  fi
  sleep 1
done

if [ -z "$models_json" ]; then
  echo "Lemonade server not ready on http://127.0.0.1:13305"
  exit 1
fi
echo "OK: Lemonade server is responding"

export MODELS_JSON="$models_json"

python3 - <<'PY'
import json
import os
import sys

data = json.loads(os.environ["MODELS_JSON"])
model_id = "${lemonade_model}"

entry = None
for item in data.get("data", []):
    if item.get("id") == model_id:
        entry = item
        break

if entry is None:
    print(f"Model {model_id} is not present in Lemonade /api/v1/models.")
    sys.exit(1)

if not entry.get("downloaded", False):
    print(f"Model {model_id} is present but not downloaded in Lemonade. Please download it before running CI.")
    sys.exit(1)

print(f"OK: {model_id} model is downloaded in Lemonade")
PY

body='{
  "model": "${lemonade_model}",
  "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
  "temperature": 0,
  "max_tokens": 32
}'

out="$(curl -sS --fail-with-body --max-time 300 http://127.0.0.1:13305/api/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d "$body")"

if [ -z "$out" ]; then
  echo "Empty response from Lemonade chat/completions"
  exit 1
fi

echo "OK: Lemonade chat/completions returned a response"
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=lemonade-chat-windows timeout=1200 hidden=True -->
```powershell
$ErrorActionPreference = "Stop"

$modelsJson = $null
for ($i = 0; $i -lt 120; $i++) {
  $modelsJson = curl.exe -s --max-time 2 http://127.0.0.1:13305/api/v1/models
  if ($modelsJson) { break }
  Start-Sleep -Seconds 1
}

if (-not $modelsJson) {throw "Lemonade server not ready on http://127.0.0.1:13305"}
Write-Host "OK: Lemonade server is responding"

$parsed = $modelsJson | ConvertFrom-Json
$entry = $parsed.data | Where-Object { $_.id -eq "${lemonade_model}" } | Select-Object -First 1

if (-not $entry) {throw "Model ${lemonade_model} is not present in Lemonade /api/v1/models."}
if (-not $entry.downloaded) {throw "Model ${lemonade_model} is present but not downloaded in Lemonade. Please download it before running CI."}
Write-Host "OK: ${lemonade_model} model is downloaded in Lemonade"

$body = @{
  model = "${lemonade_model}"
  messages = @(
    @{
      role = "user"
      content = "Reply with exactly: OK"
    }
  )
  temperature = 0
  max_tokens = 32
} | ConvertTo-Json -Depth 5

$tmpBody = Join-Path $env:TEMP "openhands-lemonade-chat-body.json"
[System.IO.File]::WriteAllText($tmpBody, $body, [System.Text.UTF8Encoding]::new($false))

try {
  $out = curl.exe -sS --fail-with-body --max-time 300 http://127.0.0.1:13305/api/v1/chat/completions `
    -H "Content-Type: application/json" `
    --data-binary "@$tmpBody"
  if (-not $out) {throw "Empty response from Lemonade chat/completions"}
  Write-Host "OK: Lemonade chat/completions returned a response"
}
finally {
  Remove-Item $tmpBody -Force -ErrorAction SilentlyContinue
}
```
<!-- @test:end -->
<!-- @os:end -->

## 3. 安装并启动 Agent Canvas

<!-- @os:linux -->
全局安装已发布的 Agent Canvas 软件包：

```bash
npm install -g @openhands/agent-canvas
```

<!-- @test:id=agent-canvas-version-linux timeout=1200 hidden=True -->
```bash
set -euo pipefail
export PATH="$HOME/.npm-global/bin:$HOME/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"

# agent-canvas is expected to be provisioned on the runner. Fail loudly if it
# isn't, rather than installing it here.
if ! command -v agent-canvas >/dev/null 2>&1; then
  echo "agent-canvas is not on PATH; the runner must provision it before CI runs"
  exit 1
fi

# Prefer --version; fall back to --help if this build has no --version flag.
agent-canvas --version || agent-canvas --help

echo "OK: agent-canvas CLI is on PATH"
```
<!-- @test:end -->

然后在终端中启动完整的服务栈：

```bash
agent-canvas
```

默认情况下，Agent Canvas 在 `http://localhost:8000` 上启动。在浏览器中
打开该 URL。这个端口并无特殊之处——如果 8000 已被占用，可在启动 Agent Canvas 时
通过 `--port`（或 `-p`）指定任意空闲端口：

```bash
agent-canvas --port 3000
```

然后改为打开 `http://localhost:3000`。默认的本地后端应在主屏幕上
显示为健康状态。

`agent-canvas` 命令会同时启动智能体服务器、自动化后端和
Web 前端。你只需这一条命令即可在本地运行
OpenHands。

<!-- @test:id=agent-canvas-server-linux timeout=1200 hidden=True -->
```bash
set -euo pipefail
export PATH="$HOME/.npm-global/bin:$HOME/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"

log="/tmp/agent-canvas-ci.log"
p=""
cleanup() {
  if [ -n "${p:-}" ] && kill -0 "$p" 2>/dev/null; then
    kill "$p" 2>/dev/null || true
    sleep 2
    kill -9 "$p" 2>/dev/null || true
  fi
}
trap cleanup EXIT

rm -f "$log"

# First launch builds the agent server's uv-managed Python env, so allow a generous startup window.
agent-canvas >"$log" 2>&1 &
p=$!

# Probe the agent-server backend health (18000/server_info), NOT just the 8000
# ingress root: the ingress serves the static frontend and returns 200 for /
# even when the agent-server is down.
ok=false
for i in $(seq 1 300); do
  code="$(curl -s -o /dev/null -w "%{http_code}" --max-time 2 http://127.0.0.1:18000/server_info || true)"
  if [ "$code" = "200" ]; then
    ok=true
    break
  fi
  if ! kill -0 "$p" 2>/dev/null; then
    echo "agent-canvas process exited before it finished starting"
    break
  fi
  sleep 1
done

if [ "$ok" != "true" ]; then
  echo "agent-server not ready on http://127.0.0.1:18000/server_info"
  echo "---- agent-canvas log ----"
  cat "$log" || true
  exit 1
fi

echo "OK: agent-canvas agent-server is responding"
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
在 Windows 上，使用 Docker Desktop 运行已发布的 Agent Canvas 容器镜像。
该镜像捆绑了 Agent Server、自动化后端和 Web 前端，因此
你无需在主机上安装 Node.js、`uv` 或 CLI。

首先，创建容器要挂载的配置文件夹和工作区文件夹：

```powershell
$env:PROJECTS_PATH = Join-Path $HOME "projects"
New-Item -ItemType Directory -Force -Path $env:PROJECTS_PATH, (Join-Path $env:USERPROFILE ".openhands") | Out-Null
```

拉取已发布的镜像（它是公开的，因此无需登录）：

```powershell
docker pull ghcr.io/openhands/agent-canvas:1.14.0
```

然后启动服务栈：

```powershell
docker run -it --rm `
  -p 8000:8000 `
  -v "$($env:USERPROFILE)\.openhands:/home/openhands/.openhands" `
  -v "$($env:PROJECTS_PATH):/projects" `
  ghcr.io/openhands/agent-canvas:1.14.0
```

在浏览器中打开 `http://localhost:8000/canvas`。如果端口 8000 已被
占用，请映射其他主机端口，例如 `-p 8080:8000`，然后改为打开
`http://localhost:8080/canvas`。

> **注意：**首次启动时会在容器内初始化 Agent Server，
> 因此可能需要一两分钟后端才会报告健康状态。

`.openhands` 挂载可在容器重启后保留你的 LLM 配置文件和设置。
本手册的其余部分均通过浏览器中的 Agent
Canvas UI 完成所有配置。

<!-- @test:id=agent-canvas-docker-windows timeout=1200 hidden=True -->
```powershell
$ErrorActionPreference = "Stop"

$image    = "ghcr.io/openhands/agent-canvas:1.14.0"
$name     = "openhands-agent-canvas-ci"
$hostPort = 18080

# The image is expected to be provisioned on the runner. Fail loudly if it
# isn't, rather than pulling it here.
$imgId = docker images -q $image
if (-not $imgId) {
  throw "Image $image is not present; the runner must provision it before CI runs"
}
Write-Host "OK: $image is present"

if (docker ps -aq -f "name=$name") { docker rm -f $name | Out-Null }

try {
  docker run -d --name $name -p "${hostPort}:8000" $image | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "docker run failed for $image" }

  # Probe the agent-server backend health through the container proxy
  # (/server_info -> agent-server on 18000 inside the container), not just the
  # /canvas static UI, which can return 200 while the backend is still down.
  $ok = $false
  for ($i = 0; $i -lt 300; $i++) {
    $canvas = try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://localhost:${hostPort}/canvas").StatusCode } catch { 0 }
    $info   = try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://localhost:${hostPort}/server_info").StatusCode } catch { 0 }
    if ($canvas -eq 200 -and $info -eq 200) { $ok = $true; break }
    $state = docker inspect -f "{{.State.Status}}" $name 2>$null
    if ($state -ne "running") { throw "Container $name exited before it finished starting" }
    Start-Sleep -Seconds 2
  }

  if (-not $ok) {
    docker logs --tail 40 $name
    throw "agent-canvas backend not healthy on http://localhost:${hostPort}/server_info"
  }
  Write-Host "OK: agent-canvas Docker stack is healthy (/canvas and /server_info return 200)"
}
finally {
  if (docker ps -aq -f "name=$name") { docker rm -f $name | Out-Null }
}
```
<!-- @test:end -->
<!-- @os:end -->

## 4. 配置本地 LLM

首次启动时，Agent Canvas 会打开引导流程。在该流程中：

1. 保持选择 **OpenHands** 作为智能体，然后点击 **Next**。
2. 在 **Set up your LLM** 页面，选择 **Advanced**。
3. 将 **Authentication** 保持设置为 **API key**。
4. 将 **Custom Model** 设置为 `openai/Qwen3.6-35B-A3B-GGUF`。
5. 将 **Base URL** 设置为 `http://127.0.0.1:13305/api/v1`。
   <!-- @os:windows -->
   > 在 Windows 上，服务栈运行在容器中，而容器无法通过
   > `127.0.0.1` 访问主机。请改用 `http://host.docker.internal:13305/api/v1`，以便
   > 容器化的智能体能够访问运行在 Windows 主机上的 Lemonade。
   <!-- @os:end -->
6. 对于 **API Key**，输入任意非空占位符，例如 `lemonade-local`。
   Lemonade 不需要真实的密钥，但 OpenHands 客户端需要有一个值
   可供发送。
7. 点击 **Next**。

填写完成的 Advanced 设置应如下所示。API 密钥字段会被
UI 遮蔽。

![Agent Canvas 首次使用时的 LLM Advanced 设置，其中包含 Lemonade 模型和本地 Base URL](assets/01-llm-advanced-settings.png)

Agent Canvas 会将这些值保存为一个 LLM 配置文件。如果你的版本要求你
为该配置文件命名，请使用不含空格的名称，例如 `lemonade-local`。如果你之后更换
模型，请打开 **Settings > LLM** 并更新相同的 Advanced 字段。你
可以在聊天输入框中使用 `/model` 命令切换已保存的配置文件。

## 5. 打开工作区

智能体只能读取和修改你所选工作区内的文件。在
开始任务之前，将 Agent Canvas 指向你的项目文件夹：

1. 在主屏幕上，选择 **Open Workspace**。
2. 选择包含你的项目的文件夹（例如，你希望
   智能体处理的 git 仓库）。
3. 在该工作区中开始新的对话。

智能体所做的一切——读取文件、运行命令、编辑代码——都
限定在该工作区范围内。

![完成引导后的 Agent Canvas 主页](assets/02-agent-canvas-home.png)

## 6. 运行你的第一个编程任务

打开工作区并选定本地 LLM 后，在聊天框中输入一个具体的
任务。好的首个任务应当小而可验证，例如：

```text
Create a new file called hello.py that defines a function greet(name) that
returns "Hello, {name}!", and add a small test that prints greet("World")
when run as a script.
```

观察对话时间线。OpenHands 将：

- 读取工作区以了解其布局。
- 创建 `hello.py`，其中包含所要求的函数和测试代码块。
- 视情况运行 `python3 hello.py` 以验证输出。
- 在聊天中报告它所做的操作以及所有命令输出。

你应该会看到新文件出现在工作区中，并且智能体的最后一条
消息应描述它所做的更改。这就是见证成果的时刻：
智能体在你的项目文件夹中编写并运行了真实的代码。

## 7. 审查并引导智能体

智能体完成一个步骤后，在接受下一步之前先审查它的工作：

- **文件更改**：使用工作区文件浏览器或智能体的 diff 视图，
  查看具体添加、更改或删除了哪些内容。
- **命令输出**：展开智能体运行过的任意命令，查看 stdout、stderr
  和退出码。
- **后续跟进**：如果结果不符合你的预期，在同一
  对话中回复并给出修正意见。智能体会保留之前的上下文，并
  在相同的文件上继续迭代。

例如，如果测试没有打印出预期的问候语，可以回复：

```text
The script did not print anything. Run python3 hello.py and fix it so the
greet("World") test prints to stdout.
```

智能体会重新读取文件、运行命令、诊断问题，并再次编辑
文件——这一切都在同一对话中完成。

## 故障排查

<!-- @os:linux -->
- **`agent-canvas` 不在 PATH 中：** 使用
  `npm install -g @openhands/agent-canvas` 重新安装，并确认 npm 全局二进制文件
  目录已在你的 PATH 中，然后才能从新的终端启动
  `agent-canvas`。
- **`npm install -g` 因权限错误而失败：** 配置一个归用户所有的
  全局 npm 目录，然后重新打开终端并再次安装 Agent Canvas。

  ```bash
  mkdir -p ~/.npm-global
  npm config set prefix ~/.npm-global
  echo 'export PATH="$HOME/.npm-global/bin:$PATH"' >> ~/.profile
  . ~/.profile
  npm install -g @openhands/agent-canvas
  ```
- **缺少 `uv`：** 按照
  [uv 安装指南](https://docs.astral.sh/uv/getting-started/installation/)进行安装。
  Agent Canvas 使用 `uv` 来管理智能体服务器的 Python 环境。
<!-- @os:end -->

<!-- @os:windows -->
- **`docker pull` 或 `docker run` 连接失败：** 确保 Docker Desktop
  正在运行（其鲸鱼图标位于系统托盘中），并且引擎已
  完成启动。`docker version` 应同时输出 Client 和 Server
  两个部分。
- **容器已启动，但后端始终未进入健康状态：** 首次
  启动时会在容器内初始化 Agent Server；请等待一两
  分钟，然后查看 `docker logs <container>` 中是否有错误。
- **容器无法访问 Lemonade：** 容器通过
  `host.docker.internal` 访问主机。使用
  `lemonade status` 确认 Lemonade 正在 Windows 主机上提供服务，并在配置 LLM 时使用 `http://host.docker.internal:13305/api/v1` 作为
  Base URL。
<!-- @os:end -->

- **UI 能加载，但后端显示不健康：** 等待一两分钟，让
  智能体服务器完成启动，然后刷新。如果仍然不健康，请重启
  整个服务栈并查看日志中是否有错误。
- **Lemonade 聊天请求因连接错误而失败：** 确认
  `curl -fsS "http://127.0.0.1:13305/api/v1/health"` 执行成功，并使用 `lemonade status` 确认
  Lemonade 仍在提供该模型的服务。
- **智能体报出上下文长度或 token 上限的错误信息：** 开启一个
  新的对话，避免智能体携带过大的历史记录。如果问题
  持续出现，请在内存允许的情况下，使用比默认值
  65536 更大的 `ctx_size`（例如 `ctx_size=131072`）重启 Lemonade。
- **智能体生成的编辑质量较低或不完整：** 在 Lemonade 中切换到更大的
  模型，或者给智能体一个更小、更具体的任务，等它
  完成后再提出下一项修改。

## 后续步骤

- 在同一工作区中尝试更大的任务，例如添加单元测试文件或
  修复一个已知 bug，并在保留更改之前审查智能体的 diff。
- 在 **Customize** 下连接 GitHub 或 Slack 等 MCP 服务器，这样
  智能体就能在工作时读取 issue 或发布更新。
- 保存多个 LLM 配置文件（一个快速的小模型和一个更强的大模型），并
  在对话过程中使用 `/model` 在它们之间切换。
- 继续学习 [OpenHands 自动化](https://docs.openhands.dev/openhands/usage/automations/overview)，
  将重复性的开发循环转变为定时或事件触发的智能体运行。

## 资源

- [OpenHands 文档](https://docs.openhands.dev/)
- [Agent Canvas 概览](https://docs.openhands.dev/openhands/usage/agent-canvas/overview)
- [Agent Canvas 设置](https://docs.openhands.dev/openhands/usage/agent-canvas/setup)
- [LLM 配置文件与模型配置](https://docs.openhands.dev/openhands/usage/agent-canvas/llm-profiles)
- [Lemonade Server 文档](https://lemonade-server.ai/docs)

<!-- @os:linux -->
<!-- @test:id=lemonade-unload-linux timeout=60 hidden=True -->
```bash
# CI cleanup: unload the model so the GPU pool is free
lemonade unload || true
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=lemonade-unload-windows timeout=60 hidden=True -->
```powershell
# CI cleanup: unload the model so the GPU pool is free
lemonade unload
exit 0
```
<!-- @test:end -->
<!-- @os:end -->