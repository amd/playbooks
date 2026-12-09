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
> This playbook uses special tags that GitHub cannot render. Please visit [amd.com/playbooks](https://amd.com/playbooks) to correctly preview this content.
<!-- @github-only:end -->

## 概述

TheNoise 是一款基于 AMD ROCm™ 软件构建的、专注于图像生成与**编辑**的开源引擎。它经过调优，能够在 AMD GPU 上高速运行——从 AMD Ryzen™ AI Halo 开发者平台到 AMD Radeon™ 独立显卡皆可。

本教程将向你展示如何使用 TheNoise 配合 **Flux.2 Klein 4B** 模型来编辑图像——这是一个经过蒸馏的流匹配模型，仅需 **4 步**即可完成生成，并且还可以根据文本指令**编辑**现有图像。你将生成一张图片，然后指示模型对其进行修改，整个过程都在你的 GPU 上完成。

## 你将学到什么

- 如何安装 TheNoise 并下载 Flux.2 Klein 4B 模型
- 扩散模型中图像生成与图像编辑之间的区别
- 如何使用 `edit` 命令根据文本指令编辑图像
- 如何使用 Web UI 进行交互式编辑

<!-- @device:halo_box,halo,grgh,stx,krk -->
## 设置内存配置

<!-- @require:memory-config -->
<!-- @device:end -->

<!-- @device:halo_box -->
## 检查软件更新

<!-- @require:software-update -->
<!-- @device:end -->

## 安装软件先决条件

<!-- @os:windows -->
<!-- @require:driver -->
<!-- @os:end -->

<!-- @os:linux -->

<!-- @device:halo,grgh,stx,krk,rx7900xt,rx9070xt,r9700 -->
**为你的用户授予访问 GPU 设备的权限**（需要注销并重新登录才能生效）：

```bash
sudo usermod -aG render,video $LOGNAME
```
<!-- @device:end -->

<!-- @require:driver -->
<!-- @os:end -->

TheNoise 使用 [uv](https://docs.astral.sh/uv/) 来创建托管的 Python 环境，并会自动安装其专属的 ROCm 版 PyTorch 构建。系统层面唯一需要的先决条件是 uv 本身以及 [Git](https://git-scm.com/downloads)（下文克隆仓库时会用到）。

## 安装 TheNoise

<!-- @require:uv -->

### 克隆 TheNoise

TheNoise 在 GitHub 上开发，并通过 [uv](https://docs.astral.sh/uv/) 进行引导。uv 提供托管的 Python 并安装所有依赖项；启动脚本会创建虚拟环境，并自动为你的 GPU 安装 ROCm 版本的 PyTorch。

<!-- @os:linux -->
<!-- @test:id=thenoise-clone-linux timeout=600 -->
```bash
git clone https://github.com/lemonade-sdk/thenoise.git
cd thenoise
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=thenoise-clone-windows timeout=600 -->
```powershell
git clone https://github.com/lemonade-sdk/thenoise.git
cd thenoise
```
<!-- @test:end -->
<!-- @os:end -->

#### （可选）检出特定版本

<!-- @os:linux -->
<!-- @test:id=thenoise-pin-linux timeout=120 workdir=thenoise -->
```bash
git checkout v0.15.1
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=thenoise-pin-windows timeout=120 workdir=thenoise -->
```powershell
git checkout v0.15.1
```
<!-- @test:end -->
<!-- @os:end -->

#### 首次运行

<!-- @os:linux -->
<!-- @test:id=thenoise-bootstrap-linux timeout=1800 workdir=thenoise -->
```bash
export PATH="$HOME/.local/bin:$PATH" #hide
./thenoise.sh --help
```
<!-- @test:end -->

首次运行 `./thenoise.sh` 会创建一个 `.venv`，为你的 GPU 安装 ROCm torch 构建（从 `/sys/class/kfd` 自动检测），并使 `./thenoise.sh` 准备就绪可供使用。预计首次运行需要几分钟时间。
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=thenoise-bootstrap-windows timeout=1800 workdir=thenoise -->
```powershell
.\thenoise.bat --help
```
<!-- @test:end -->

首次运行 `thenoise.bat` 会创建一个 `.venv`，并为你的 GPU 安装 ROCm torch 构建（自动检测；可通过设置 `$env:GFX_ARCH` 来覆盖）。预计首次运行需要几分钟时间。
<!-- @os:end -->

从此以后，请使用克隆仓库根目录下的启动器——Linux 上为 `./thenoise.sh`，Windows 上为 `thenoise.bat`——来执行每一条 `generate`、`edit` 和 `serve` 命令。本教程中的所有命令都假定你位于 `thenoise` 克隆目录中。

<!-- @os:linux -->
<!-- @test:id=thenoise-gpu-linux timeout=300 workdir=thenoise hidden=True -->
```bash
.venv/bin/python -c "import torch; assert torch.cuda.is_available(), 'PyTorch does not see the GPU'; print('GPU:', torch.cuda.get_device_name(0))"
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=thenoise-gpu-windows timeout=300 workdir=thenoise hidden=True -->
```powershell
& .\.venv\Scripts\python.exe -c "import torch; assert torch.cuda.is_available(), 'PyTorch does not see the GPU'; print('GPU:', torch.cuda.get_device_name(0))"
```
<!-- @test:end -->
<!-- @os:end -->

## 下载 Flux.2 Klein 4B 模型

Flux.2 Klein 是一个经过蒸馏的流匹配 MMDiT 模型，有两种规格（4B 和 9B）。**4B** 版本以速度见长，是本教程的默认选择。它能够进行**编辑**：提供一张或多张参考图像以及一条指令，它就会返回编辑后的图像。

该项目自带模型下载辅助工具。获取 4B 权重文件（DiT、文本编码器以及共享的 Flux.2 VAE 都会存放到 `./models/klein/` 中）：

<!-- @os:linux -->
<!-- @test:id=thenoise-download-klein-linux timeout=3600 workdir=thenoise -->
```bash
.venv/bin/python scripts/download.py --model klein
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=thenoise-download-klein-windows timeout=3600 workdir=thenoise -->
```powershell
& .\.venv\Scripts\python.exe scripts/download.py --model klein
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @test:id=thenoise-model-files timeout=60 workdir=thenoise hidden=True -->
```python
import os
import sys

files = [
    "models/klein/split_files/diffusion_models/flux-2-klein-4b.safetensors",
    "models/klein/split_files/text_encoders/qwen_3_4b.safetensors",
    "models/klein/split_files/vae/flux2-vae.safetensors",
]
missing = [f for f in files if not os.path.isfile(f)]
empty = [f for f in files if os.path.isfile(f) and os.path.getsize(f) < 1_000_000]
if missing or empty:
    sys.exit(f"Flux.2 Klein 4B download incomplete: missing={missing} empty={empty}")
print("OK: Flux.2 Klein 4B checkpoints present")
```
<!-- @test:end -->

这三个文件就是模型本身及其所依赖的一切：

| 文件 | 作用 |
|------|------|
| `flux-2-klein-4b.safetensors` | DiT——负责将潜在表示去噪为图像的核心流匹配网络 |
| `qwen_3_4b.safetensors` | 文本编码器——将你的提示词转换为嵌入向量 |
| `flux2-vae.safetensors` | VAE——在图像与潜在空间之间进行编码/解码 |

## 理解图像编辑

**扩散模型**通过从纯随机噪声出发，在文本描述的引导下逐步去除噪声，直至得到一张清晰的图像，从而生成图像。它在一种称为**潜在空间**的紧凑内部表示上进行操作，并通过几个去噪步骤对其进行细化。

**生成**从纯噪声出发，根据你的文本生成一张全新的图像。**编辑则运行同一套流程**——TheNoise 首先将你的照片编码进潜在空间，形成**参考 tokens**，并与提示词嵌入拼接成 DiT 关注的序列，从而影响正常的去噪过程，产生编辑后的图像。

Flux.2 Klein 经过训练，可以在文本指令之外接受一张或多张**参考图像**。当你运行 `edit` 时，TheNoise 会自动将这些图像传递给模型——你只需提供一张照片和一条指令，其余的工作交给模型完成。

### 各组成部分

| 组件 | 作用 |
|-----------|--------------|
| **文本编码器**（Qwen3-4B） | 将你的文本指令转换为模型可使用的一组数值（嵌入） |
| **扩散模型**（Flux.2 Klein 4B） | 核心网络，反复对潜在表示进行去噪以生成图像 |
| **VAE** | 将输入图像编码为潜在空间，并将最终的潜在表示解码回像素 |
| **参考图像** | 编辑所依据的照片；第一张图像决定输出尺寸 |
## 编辑你的第一张图像

先从一张干净的图像开始编辑。先生成一张图像，再指示模型对其进行修改。这是最有意思的部分：你将看到同一张图片根据几句话发生变化。

<!-- @os:linux -->
<!-- @test:id=thenoise-generate-city-linux timeout=1800 workdir=thenoise -->
```bash
export PATH="$HOME/.local/bin:$PATH" #hide
./thenoise.sh generate \
  --dit ./models/klein/split_files/diffusion_models/flux-2-klein-4b.safetensors \
  --vae ./models/klein/split_files/vae/flux2-vae.safetensors \
  --text-encoder ./models/klein/split_files/text_encoders/qwen_3_4b.safetensors \
  --prompt "An expansive urban landscape at dusk, polished panoramic view. A sea of trees in the foreground leading to a dense skyscraper skyline. Silhouette of a vibrant evening city against a fiery sunset sky. Colors: burnt orange, dusty rose, deep violet, and charcoal gray. Moody, cinematic lighting, heavy atmospheric haze, photorealistic but dreamy. Inspired by wide-angle architectural photography." \
  --width 960 --height 540 \
  --out city.png
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=thenoise-generate-city-windows timeout=1800 workdir=thenoise -->
```powershell
& .\thenoise.bat generate `
  --dit .\models\klein\split_files\diffusion_models\flux-2-klein-4b.safetensors `
  --vae .\models\klein\split_files\vae\flux2-vae.safetensors `
  --text-encoder .\models\klein\split_files\text_encoders\qwen_3_4b.safetensors `
  --prompt "An expansive urban landscape at dusk, polished panoramic view. A sea of trees in the foreground leading to a dense skyscraper skyline. Silhouette of a vibrant evening city against a fiery sunset sky. Colors: burnt orange, dusty rose, deep violet, and charcoal gray. Moody, cinematic lighting, heavy atmospheric haze, photorealistic but dreamy. Inspired by wide-angle architectural photography." `
  --width 960 --height 540 `
  --out city.png
```
<!-- @test:end -->
<!-- @os:end -->

> **注意**：`generate` 和 `edit` 每次运行时都会重新加载模型。而 `serve` 会让模型保持加载状态，因此后续生成图像的速度会快很多。

现在来编辑这张图像。与生成相比，你需要把命令从 `generate` 切换为 `edit`，加上 `--image` 并指定要修改的照片，然后将提示词写成你想要的修改指令：

<!-- @os:linux -->
<!-- @test:id=thenoise-edit-city-linux timeout=1800 workdir=thenoise -->
```bash
export PATH="$HOME/.local/bin:$PATH" #hide
./thenoise.sh edit \
  --dit ./models/klein/split_files/diffusion_models/flux-2-klein-4b.safetensors \
  --vae ./models/klein/split_files/vae/flux2-vae.safetensors \
  --text-encoder ./models/klein/split_files/text_encoders/qwen_3_4b.safetensors \
  --image city.png \
  --prompt "Set the scene to early evening. Light up the city's windows. Increase the contrast. Add the text 'AMD ROCm' in a monospaced font in the bottom-left corner." \
  --out city_edited.png
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=thenoise-edit-city-windows timeout=1800 workdir=thenoise -->
```powershell
& .\thenoise.bat edit `
  --dit .\models\klein\split_files\diffusion_models\flux-2-klein-4b.safetensors `
  --vae .\models\klein\split_files\vae\flux2-vae.safetensors `
  --text-encoder .\models\klein\split_files\text_encoders\qwen_3_4b.safetensors `
  --image city.png `
  --prompt "Set the scene to early evening. Light up the city's windows. Increase the contrast. Add the text 'AMD ROCm' in a monospaced font in the bottom-left corner." `
  --out city_edited.png
```
<!-- @test:end -->
<!-- @os:end -->

打开 `city_edited.png`，并与 `city.png` 进行对比。城市本身还是一样的，但氛围发生了变化：现在是傍晚时分，灯光已经亮起，并且左下角还出现了一段以等宽字体书写的短语。模型只改变了你指令中要求的内容。

`city_edited.png` 的尺寸也比 `city.png` 大。如果省略 `--width`/`--height`，`edit` 会根据第一张参考图像来确定输出尺寸——大约为一兆像素，并按其宽高比，再按模型的尺寸网格进行取整。如果想自行选择尺寸，可以传入这两个参数。

<!-- @test:id=thenoise-edit-output timeout=60 workdir=thenoise hidden=True -->
```python
import struct
import sys

data = open("city_edited.png", "rb").read()
if data[:8] != b"\x89PNG\r\n\x1a\n":
    sys.exit(f"city_edited.png is not a PNG ({len(data)} bytes) — the edit did not render")
print("OK: city_edited.png is a %dx%d PNG" % struct.unpack(">II", data[16:24]))
```
<!-- @test:end -->

## 在 Web UI 中进行编辑

CLI 非常适合可复现的脚本化编辑，但 TheNoise 也提供了一个简单的 Web UI，便于更快速地迭代。使用相同的三个检查点启动服务器：

<!-- @os:linux -->
```bash
./thenoise.sh serve \
  --dit ./models/klein/split_files/diffusion_models/flux-2-klein-4b.safetensors \
  --vae ./models/klein/split_files/vae/flux2-vae.safetensors \
  --text-encoder ./models/klein/split_files/text_encoders/qwen_3_4b.safetensors \
  --host 127.0.0.1 --port 8000
```
<!-- @os:end -->

<!-- @os:windows -->
```powershell
& .\thenoise.bat serve `
  --dit .\models\klein\split_files\diffusion_models\flux-2-klein-4b.safetensors `
  --vae .\models\klein\split_files\vae\flux2-vae.safetensors `
  --text-encoder .\models\klein\split_files\text_encoders\qwen_3_4b.safetensors `
  --host 127.0.0.1 --port 8000
```
<!-- @os:end -->

服务器在启动时会加载模型，然后将其一直保留在内存中，因此在你按下 **Ctrl+C** 之前，这个终端会一直处于占用状态。等待出现 `Uvicorn running on http://127.0.0.1:8000`，然后让它保持运行——Web UI 和 HTTP API 都会与它通信。

> **注意**：如果你的机器上已经有其他程序占用了 8000 端口，可以使用 `--port` 在另一个端口上启动服务器，并在下面的网址中使用该端口。

打开 `http://localhost:8000/`。由于 Flux.2 Klein 支持编辑功能，界面上会在 Generate 旁边显示一个 **Edit** 标签页。

<p align="center">
  <img src="assets/thenoise_generate_image.jpg" alt="TheNoise web UI Generate tab with Flux.2 Klein 4B loaded" width="80%"/>
</p>

1. 点击 **Edit** 标签页。
2. 将你的 `city.png`（或任意图像）加载为参考图像。
3. 输入一条指令，例如：`Set the scene to early evening. Light up the city's windows. Increase the contrast. Add the text 'AMD ROCm' in a monospaced font in the bottom-left corner.`。
4. 点击 **Edit** 按钮，观察图像的变化。

<p align="center">
  <img src="assets/thenoise_edit_image.jpg" alt="TheNoise web UI Edit tab with an image and an instruction" width="80%"/>
</p>

### 使用多张参考图像

在编辑时你可以使用多张图像。**第一张**图像决定输出尺寸；其余的则用作额外的参考。下面是一个示例，展示了如何指示模型融合两个主体。

`提示词`：Take the cityscape from image 2 and place it in the foreground of image 1. Preserve the mood and colors of image 2.

`图像 1`：

<p align="center">
  <img src="assets/city.jpg" alt="City" height="320"/>
</p>

`图像 2`：
<p align="center">
  <img src="assets/city2.jpg" alt="City 2" height="320"/>
</p>

将这两张图像与上述提示词结合后，会得到如下结果：

<p align="center">
  <img src="assets/multi_image_editing.jpg" alt="Multi-image editing" width="80%"/>
</p>

### 调整生成/编辑参数

| 参数 | 控制内容 |
|------|------------------|
| 步数 | 去噪迭代的次数。增加该值会生成更干净的图像。蒸馏模型是针对特定步数训练的，但在某些情况下允许多出 1 到 2 步会有所帮助。 |
| 引导强度 | 决定对指令的遵循程度。值 ≤ 1.0 会禁用 CFG，从而缩短生成时间。蒸馏模型需要禁用引导，否则会生成“过度渲染”的图像。 |
| 采样器 | 可以改变图像的整体风格。Euler 是最简单、最通用的选项。 |
| 种子 | 影响噪声潜变量的初始化。即使其他所有参数保持一致，改变该值也会生成不同的图像。 |

## 从其他软件调用 TheNoise

`serve` 模式会在同一地址上提供一个小型 JSON API，因此其他程序也可以驱动同样的编辑操作。`/edit` 在请求体中接收图像的 **base64** 编码副本，并返回编辑后的 PNG——有关每个字段和端点的详细信息，请参阅 [HTTP API 参考文档](https://github.com/lemonade-sdk/thenoise/blob/main/docs/api.md)。

保持服务器运行，将以下内容保存为 `thenoise` 文件夹下的 `edit_api.py`——该文件也已随本手册一并提供，见 [edit_api.py](assets/edit_api.py)——然后在另一个终端中运行它。它会从 `THENOISE_PORT` 读取端口，默认值为 8000。

```python
import base64
import json
import os
import urllib.request

PORT = os.environ.get("THENOISE_PORT", "8000")

PROMPT = ("Set the scene to early evening. Light up the city's windows. Increase the "
          "contrast. Add the text 'AMD ROCm' in a monospaced font in the bottom-left corner.")

with open("city.png", "rb") as f:
    image = base64.b64encode(f.read()).decode()

body = json.dumps({"image": image, "prompt": PROMPT, "steps": 4}).encode()
request = urllib.request.Request(
    f"http://127.0.0.1:{PORT}/edit",
    data=body,
    headers={"Content-Type": "application/json"},
)

with urllib.request.urlopen(request) as response:
    with open("city_edited_api.png", "wb") as f:
        f.write(response.read())

print("Saved city_edited_api.png")
```

<!-- @os:linux -->
```bash
.venv/bin/python edit_api.py
```
<!-- @os:end -->

<!-- @os:windows -->
```powershell
& .\.venv\Scripts\python.exe edit_api.py
```
<!-- @os:end -->

编辑后的图像会生成为 `city_edited_api.png`，与你使用 `edit` 命令生成的 `city_edited.png` 放在一起。

<!-- @test:id=thenoise-serve-api timeout=2400 workdir=thenoise hidden=True -->
```python
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.request

with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    PORT = str(probe.getsockname()[1])

if os.name == "nt":
    LAUNCH = ["cmd", "/c", os.path.abspath("thenoise.bat")]
else:
    os.environ["PATH"] = os.path.expanduser("~/.local/bin") + os.pathsep + os.environ["PATH"]
    LAUNCH = [os.path.abspath("thenoise.sh")]
ARGS = LAUNCH + [
    "serve",
    "--dit", "./models/klein/split_files/diffusion_models/flux-2-klein-4b.safetensors",
    "--vae", "./models/klein/split_files/vae/flux2-vae.safetensors",
    "--text-encoder", "./models/klein/split_files/text_encoders/qwen_3_4b.safetensors",
    "--host", "127.0.0.1", "--port", PORT,
]

with open("serve.log", "wb") as log:
    server = subprocess.Popen(ARGS, stdout=log, stderr=subprocess.STDOUT,
                              start_new_session=os.name == "posix")
    try:
        deadline = time.time() + 300
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=5) as r:
                    print("server:", json.load(r)["status"])
                    break
            except Exception:
                if server.poll() is not None or time.time() > deadline:
                    raise SystemExit("serve did not come up — see serve.log")
                time.sleep(5)
        subprocess.run([sys.executable, "../edit_api.py"], check=True,
                       env={**os.environ, "THENOISE_PORT": PORT})
        png = open("city_edited_api.png", "rb").read()
        if png[:8] != b"\x89PNG\r\n\x1a\n":
            raise SystemExit("the /edit reply was not a PNG")
        print("OK: /edit returned a %dx%d PNG" % struct.unpack(">II", png[16:24]))
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(server.pid), "/T", "/F"], check=False)
        else:
            os.killpg(server.pid, signal.SIGTERM)
```
<!-- @test:end -->

## 后续步骤

- **尝试其他模型**：TheNoise 还支持运行 Qwen-Image-Edit、Mage-Flow 以及 90 亿参数的 Flux.2 Klein——如果你的内存足够，90 亿参数版本是追求质量的首选。
- **放大你的结果**：使用内置的 2 倍潜空间精细化器，或 Real-ESRGAN 像素放大器，最高可实现 8 倍输出放大。
- **添加 LoRA**：通过 `--lora-dir` 以及针对单张图像的 `--lora file:weight` 参数，应用风格或主体适配器。
- **后处理**：添加胶片颗粒（`--film-grain`）和 RCAS 锐化（`--sharpening`）来完善你的编辑结果。
- **实现自动化**：将 HTTP API 接入流水线，或通过 [Lemonade](https://lemonade-server.ai/docs/dev/backends-reference/#backends) 来提供 TheNoise 服务，该项目将 TheNoise 作为后端提供。

更多信息请参阅 [TheNoise 文档](https://github.com/lemonade-sdk/thenoise)——其中的 CLI 参考文档、HTTP API 参考文档以及各模型的专属页面涵盖了每一个参数和端点。