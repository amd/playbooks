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

TheNoise 是一款专注于图像生成与**编辑**的开源引擎，基于 AMD ROCm™ 软件构建。它经过调优，可在 AMD GPU 上快速运行，从 AMD Ryzen™ AI Halo 开发者平台到 AMD Radeon™ 独立显卡均可支持。

本教程将向你展示如何通过 TheNoise 使用 **Flux.2 Klein 4B** 模型编辑图像。这是一个经过蒸馏的流匹配模型，只需 **4 步**即可完成生成，还能根据文本指令**编辑**现有图像。你将先生成一张图片，然后指示模型对其进行修改，全部过程都在你的 GPU 上完成。

## 你将学到的内容

- 如何安装 TheNoise 并下载 Flux.2 Klein 4B 模型
- 扩散模型中图像生成与图像编辑的区别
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

## 安装软件前置条件

<!-- @os:windows -->
<!-- @require:driver -->
<!-- @os:end -->

<!-- @os:linux -->

<!-- @device:halo,grgh,stx,krk,rx7900xt,rx9070xt,r9700 -->
**授予你的用户访问 GPU 设备的权限**（需注销并重新登录才能生效）：

```bash
sudo usermod -aG render,video $LOGNAME
```
<!-- @device:end -->

<!-- @require:driver -->
<!-- @os:end -->

TheNoise 使用 [uv](https://docs.astral.sh/uv/) 创建受管理的 Python 环境，并自动安装其自带的 PyTorch ROCm 构建版本。系统层面唯一的前置条件是 uv 本身和 [Git](https://git-scm.com/downloads)，后者用于下文的克隆操作。

## 安装 TheNoise

<!-- @require:uv -->

### 克隆 TheNoise

TheNoise 在 GitHub 上开发，并通过 [uv](https://docs.astral.sh/uv/) 进行引导安装。uv 提供受管理的 Python 并安装所有依赖项；启动脚本会自动创建虚拟环境，并为你的 GPU 安装 PyTorch 的 ROCm 构建版本。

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

首次运行 `./thenoise.sh` 时，会创建 `.venv`，为你的 GPU 安装 ROCm torch 构建版本（通过 `/sys/class/kfd` 自动检测），并使 `./thenoise.sh` 可供使用。首次运行预计需要几分钟。
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=thenoise-bootstrap-windows timeout=1800 workdir=thenoise -->
```powershell
.\thenoise.bat --help
```
<!-- @test:end -->

首次运行 `thenoise.bat` 时，会创建 `.venv`，并为你的 GPU 安装 ROCm torch 构建版本（自动检测；如需覆盖，请设置 `$env:GFX_ARCH`）。首次运行预计需要几分钟。
<!-- @os:end -->

从现在开始，请使用克隆根目录中的启动器（Linux 上为 `./thenoise.sh`，Windows 上为 `thenoise.bat`）来执行每一条 `generate`、`edit` 和 `serve` 命令。本指南中的所有命令均假定你位于 `thenoise` 克隆目录中。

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

Flux.2 Klein 是一个经过蒸馏的流匹配 MMDiT，有两种规模（4B 和 9B）。**4B** 是追求速度的选择，也是本指南的默认模型。它可以进行**编辑**：给它一张或多张参考图像以及一条指令，它就会返回编辑后的图像。

该项目附带了一个模型下载辅助工具。获取 4B 检查点（DiT、文本编码器以及共享的 Flux.2 VAE 都会存放在 `./models/klein/` 中）：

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

这三个文件就是模型本身及其依赖的全部内容：

| 文件 | 作用 |
|------|------|
| `flux-2-klein-4b.safetensors` | DiT：核心流匹配网络，将潜变量去噪为图像 |
| `qwen_3_4b.safetensors` | 文本编码器：将你的提示词转换为嵌入 |
| `flux2-vae.safetensors` | VAE：在图像与潜空间之间进行编码和解码 |

## 理解图像编辑

**扩散模型**生成图像的方式是：从纯随机噪声开始，在文本描述的引导下逐步去除噪声，直到留下一张清晰的图片。它在一种称为**潜空间**的紧凑内部表示上工作，并通过若干去噪步骤对其进行细化。

**生成**从纯噪声开始，根据你的文本生成一张全新的图像。**编辑运行的是同一个循环**：TheNoise 首先将你的照片编码到潜空间，形成**参考 token**，再与提示词嵌入拼接成 DiT 所关注的序列，从而影响正常的去噪过程并生成编辑后的图像。

Flux.2 Klein 经过训练，可以在接收文本指令的同时接收一张或多张**参考图像**。当你运行 `edit` 时，TheNoise 会自动将这些图像传递给模型，你只需提供一张照片和一条指令，其余的都由模型完成。

### 各个组成部分

| 组件 | 功能 |
|-----------|--------------|
| **文本编码器**（Qwen3-4B） | 将你的文本指令转换为模型可以使用的一组数字（嵌入） |
| **扩散模型**（Flux.2 Klein 4B） | 核心网络，反复对潜在表示进行去噪以生成图像 |
| **VAE** | 将输入图像编码到潜空间，并将最终的潜变量解码回像素 |
| **参考图像** | 编辑所依据的照片；第一张决定输出尺寸 |

## 编辑你的第一张图像

我们先准备一张干净的图像用来编辑。先生成一张图像，然后指示模型对它进行修改。这是最有趣的部分：你会看到同一张图片仅凭几句话就发生变化。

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

> **注意**：`generate` 和 `edit` 每次运行时都会加载模型。`serve` 会让模型保持加载状态，因此后续图像的处理速度会快得多。

现在来编辑这张图像。与生成相比，你需要把命令从 `generate` 换成 `edit`，添加 `--image` 并指定要修改的照片，然后把提示词写成你想要的修改指令：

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

打开 `city_edited.png`，并将它与 `city.png` 进行比较。城市还是同一座城市，但氛围已经改变：现在是傍晚时分，灯光亮起，左下角还有一行用等宽字体书写的短语。模型只修改了你的指令所要求的内容。

`city_edited.png` 也比 `city.png` 更大。如果省略 `--width`/`--height`，`edit` 会根据第一张参考图像确定输出尺寸，即保持其宽高比、约一百万像素，并取整到模型的尺寸网格上。传入这两个标志即可自行选择尺寸。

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

## 在 Web UI 中编辑

CLI 非常适合可复现的脚本化编辑，但 TheNoise 也提供了一个简单的 Web UI，便于更快地迭代。使用同样的三个检查点启动服务器：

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

服务器在启动时加载模型，之后会将其保留在内存中，因此在你按下 **Ctrl+C** 之前，这个终端会一直处于占用状态。等待出现 `Uvicorn running on http://127.0.0.1:8000`，然后让它保持运行。Web UI 和 HTTP API 都要与它通信。

> **注意**：如果你的机器上已有其他程序占用了 8000 端口，请使用 `--port` 在另一个端口上启动服务器，并在下面的 URL 中使用该端口。

打开 `http://localhost:8000/`。由于 Flux.2 Klein 支持编辑，界面会在 Generate 旁边显示一个 **Edit** 标签页。

<p align="center">
  <img src="assets/thenoise_generate_image.jpg" alt="TheNoise web UI Generate tab with Flux.2 Klein 4B loaded" width="80%"/>
</p>

1. 点击 **Edit** 标签页。
2. 加载你的 `city.png`（或任意图像）作为参考图像。
3. 输入一条指令，例如：`Set the scene to early evening. Light up the city's windows. Increase the contrast. Add the text 'AMD ROCm' in a monospaced font in the bottom-left corner.`。
4. 点击 **Edit** 按钮，观察图像的变化。

<p align="center">
  <img src="assets/thenoise_edit_image.jpg" alt="TheNoise web UI Edit tab with an image and an instruction" width="80%"/>
</p>

### 使用多张参考图像

编辑时可以使用多张图像。**第一张**图像决定输出尺寸；其余图像用作额外的参考。下面的示例展示了如何让模型融合两个主体。

`Prompt`：取图像 2 中的城市景观，将其放置在图像 1 的前景中。保留图像 2 的氛围和色彩。

`Image 1`：

<p align="center">
  <img src="assets/city.jpg" alt="City" height="320"/>
</p>

`Image 2`：
<p align="center">
  <img src="assets/city2.jpg" alt="City 2" height="320"/>
</p>

用该提示词将两张图像组合后，得到如下结果：

<p align="center">
  <img src="assets/multi_image_editing.jpg" alt="Multi-image editing" width="80%"/>
</p>

### 调整生成/编辑参数

| 参数 | 控制内容 |
|------|------------------|
| Steps | 去噪迭代的次数。增加该值可生成更干净的图像。蒸馏模型是针对特定步数训练的，但在某些情况下多给 1 到 2 步会有所帮助。 |
| Guidance Scale | 遵循指令的紧密程度。值 ≤ 1.0 时会禁用 CFG，从而缩短生成时间。蒸馏模型需要禁用引导，否则会生成“过火”的图像。 |
| Sampler | 可以改变图像的整体观感。Euler 是最简单、最通用的选项。 |
| Seed | 影响噪声潜变量的初始化。即使其他所有参数都相同，更改该值也会生成不同的图像。 |

## 从其他软件调用 TheNoise

`serve` 模式在同一地址上提供一个小型 JSON API，因此其他程序也可以驱动同样的编辑操作。`/edit` 在请求体中接收图像的 **base64** 编码副本，并返回编辑后的 PNG。所有字段和端点请参阅 [HTTP API 参考](https://github.com/lemonade-sdk/thenoise/blob/main/docs/api.md)。

保持服务器运行，将以下内容另存为 `thenoise` 文件夹中的 `edit_api.py`（本 playbook 也附带了该文件：[edit_api.py](assets/edit_api.py)），然后在第二个终端中运行它。它从 `THENOISE_PORT` 读取端口，默认为 8000。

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

编辑后的图像保存在 `city_edited_api.png` 中，与你用 `edit` 命令生成的 `city_edited.png` 位于同一位置。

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

- **尝试其他模型**：TheNoise 还可以运行 Qwen-Image-Edit、Mage-Flow 和 9B Flux.2 Klein。如果你的内存足够，9B 是追求画质的首选。
- **放大你的结果**：使用内置的 2× 潜空间精修器或 Real-ESRGAN 像素放大器，最高可获得 8× 的输出。
- **添加 LoRA**：通过 `--lora-dir` 和针对单张图像的 `--lora file:weight` 标志应用风格或主体适配器。
- **后期处理**：添加胶片颗粒（`--film-grain`）和 RCAS 锐化（`--sharpening`），为你的编辑收尾。
- **实现自动化**：将 HTTP API 接入流水线，或通过 [Lemonade](https://lemonade-server.ai/docs/dev/backends-reference/#backends) 提供 TheNoise 服务，Lemonade 已将 TheNoise 作为后端内置。

如需了解更多信息，请参阅 [TheNoise 文档](https://github.com/lemonade-sdk/thenoise)，其中的 CLI 参考、HTTP API 参考和各模型页面涵盖了所有标志和端点。