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

刚收到你的 Windows 版 Ryzen AI Halo？

你的 **Ryzen™ AI Halo** 到手时，Windows 已为本地 AI 开发配置就绪。系统镜像附带 AMD 的 AI 软件栈，即 **Lemonade Server**、**ComfyUI** 和**支持 ROCm™ 的 PyTorch**，同时还附带 **Microsoft Project Zenith**，这是一个预先配置好的 Windows 开发者环境，包含现代化工具链和智能体终端应用。

在本次导览中，你将了解哪些软件已经安装、哪些设置已为你预先配置，以及如何尽快上手运行。


## 你将学到什么

完成本手册后，你将能够：

* **识别 Ryzen AI Halo 随附的 AI 软件**，并了解每个组件的用途。
* **认识已为你预先配置的 Windows 和工具链设置**。
* **启动 Lemonade Server**，下载模型，并确认其 OpenAI 兼容端点已上线。
* **将 Intelligent Terminal 连接**到你的本地 Lemonade 模型。
* **将 GitHub Copilot CLI 连接**到同一个本地端点（可选）。
* 根据任务需要，**在本地模型和云端模型之间做出选择**。

## 检查软件更新

<!-- @require:software-update -->

## 设置内存配置

<!-- @require:memory-config -->

<!-- @device:halo_box -->
<!-- @os:windows -->
> **运行接近或超过 128 GB 的模型：** 在运行 Windows 的 AMD Ryzen™ AI Max 400 系列 (Gorgon Halo) 系统上，内存占用接近或超过 128 GB 的模型需要额外配置才能正常运行而不出错。加载模型之前，请先按照 [AMD Ryzen AI Max PRO 400 系列 Windows 操作系统指南](https://docs.amd.com/v/u/en-US/73342_1.00_AMD_Ryzen_AI_Max_PRO_400_Series_Windows_OS_Guidelines)进行操作。
<!-- @os:end -->
<!-- @device:end -->

---

## 第 1 部分 — 你的机器上有什么

### AMD AI 软件栈

正是这些组件让 Ryzen AI Halo 成为一台本地 AI 机器。三者均已预装。

| 软件 | 功能 | 启动方式 |
|----------|--------------|-----------------|
| **Lemonade Server** | 提供 OpenAI 兼容 API 的本地 LLM 服务器。在你的 GPU 和 NPU 上运行模型，其他应用也正是通过它来使用本地模型。 | 开始菜单 → **Lemonade Server** |
| **ComfyUI** | 用于图像和扩散模型的节点图应用。自带运行时，独立完备。 | 桌面快捷方式 |
| **PyTorch with ROCm** | GPU 加速的 PyTorch，已预装到系统 Python 中。 | 在任意终端中运行 `python` |

### Zenith 开发者工具链

Microsoft 的 Project Zenith 带来了现代化的 Windows 开发环境。主要新增内容如下：

| 工具 | 用途 |
|------|---------------|
| **Intelligent Terminal** | 内置 AI 智能体窗格的终端。用自然语言描述你想要的命令，无需回忆语法。使用 `Ctrl+Shift+.` 打开智能体窗格 |
| **GitHub Copilot CLI** | 终端中的智能体式编程：规划多步骤工作、编辑文件，并在你批准后运行命令。在 Terminal 下拉菜单中有独立的配置文件。 |
| **WSL 2 with Ubuntu** | 完整的 Linux 环境，适用于以 Linux 为主的 ML 工具。运行 `wsl` 即可进入。`wslc` 用于创建和运行 Linux 容器。 |
| **uv** | 快速的 Python 包和环境管理器。使用 `uv venv` 和 `uv pip install` 代替 pip。 |
| **PowerShell 7** | 默认 shell，取代了较旧的 Windows PowerShell 5。 |
| **PowerToys** | 实用工具集，包括 Command Palette (`Win+Alt+Space`) 和 FancyZones 窗口平铺。 |

此外还包括：Git、Visual Studio Code、Node.js（含 nvm）、.NET SDK 10、GitHub CLI、Azure CLI、Windows App CLI (`winapp`)、Oh My Posh 以及 Coreutils for Windows。

### 已为你配置好的 Windows 设置

Zenith 预设了许多开发者通常需要手动更改的 Windows 和 shell 设置。这里的内容并非必读，列出来只是为了让你知道哪些设置是有意为之，而非偶然。

| 设置 | 配置为 | 有何帮助 |
|---------|---------------|--------------|
| 默认 shell | PowerShell 7 | 具备现代 shell 功能；较旧的 PowerShell 5 不再是默认选项 |
| 长路径支持 | 已启用 | 深层依赖树不会再触及 260 个字符的路径限制 |
| 文件资源管理器 | 标题栏中显示完整路径 | 在多个项目文件夹间工作时更容易查看 |
| 外观 | 深色模式 | 设为新用户的默认设置 |
| 终端字体 | Cascadia Mono NF | 包含 CLI 工具所需的字形 |
| 提示符 | Oh My Posh | 在提示符中显示 Git 分支和 Python 环境 |
| `ls` 行为 | Coreutils | `ls`、`cat` 和 `grep` 的行为与在 Linux 上一致 |
| 任务栏 | 已固定 Terminal、VS Code、AMD Ryzen AI Developer Center | 最常用的工具一键即达 |

---

## 第 2 部分 — 运行本地模型

Lemonade 是一款针对 AMD 本地推理优化的本地 LLM 服务器。 

### 步骤 1 — 启动 Lemonade Server

点击快捷方式或通过 Windows 开始菜单打开 **Lemonade**，然后打开位于 `http://localhost:13305` 的 Web GUI，确认它正在运行。

<!-- @require:lemonade-ready -->

### 步骤 2 — 下载模型

**镜像中未预装任何模型** — 打开 Lemonade 选择你的模型并下载。

> [!TIP]
> 你可能需要从右下角的工具栏打开 Web UI。

<!-- Screenshot: loading the lemonade Model to help users find it -->
<p align="center">
  <img src="assets/lemonade_model.png" alt="Loading a Lemonade Model in the UI" width="600"/>
</p>

针对 Ryzen AI Halo 上的智能体工作，有两个推荐：

| 模型 | 类型 | 选择理由 |
|-------|------|---------------|
| **Qwen3.8 27B** | 稠密 | 每个 token 都会用到全部参数，这通常意味着在难题上有更强的推理能力。生成速度较慢，因为这里的速度受内存带宽限制。 |
| **Qwen3.6 35B-A3B MTP** | 混合专家 | 每个 token 只激活一小部分参数，因此生成速度明显快于同等规模的稠密模型，同时仍是一个大模型。 |

两者都能装入 Ryzen AI Halo 的统一内存。如果你拿不定主意，就从 MoE 模型开始 — 对于日常编程，响应速度比纯粹的能力更重要，而且你随时可以切换。


> [!TIP]
> **对于智能体工作，可以考虑关闭思考模式。** Qwen3.6-35B-A3B 默认在每次响应前都会思考，而这种延迟在智能体循环中会迅速累积。[lemonade-sdk/recipes](https://github.com/lemonade-sdk/recipes/blob/main/coding-agents/Qwen3.6-35B-A3B-NoThinking.json) 仓库发布了一个现成的配置，可将其禁用：
>
> ```powershell
> curl.exe -LO https://raw.githubusercontent.com/lemonade-sdk/recipes/main/coding-agents/Qwen3.6-35B-A3B-NoThinking.json
> lemonade import Qwen3.6-35B-A3B-NoThinking.json
> ```

### 步骤 3 — 找到你的模型名称

智能体工具需要的模型名称必须与 Lemonade 报告的完全一致。使用 CLI 列出已加载的模型：

<!-- @test:id=zenith-lemonade-models timeout=60 -->
```powershell
curl.exe http://localhost:13305/api/v1/models
```
<!-- @test:end -->

或者，直接记下 UI 中的模型名称 — 你将在下一部分粘贴它。

> [!TIP]
> 你的 Lemonade 端点是 `http://localhost:13305/v1`。不需要 API 密钥，但有些应用要求该字段不能为空 — 系统提示时输入任意占位文本即可。

---

## 第 3 部分 — 连接 Zenith 智能体工具

许多应用会首先指向云端订阅。下面介绍如何让它们改为指向你刚刚启动的免费本地模型。

### 连接 Intelligent Terminal

Intelligent Terminal 为你的标准终端添加了一个智能体窗格，这样你就可以使用自然语言来帮助编写和理解终端输出。

1. 从“开始”菜单打开 **Intelligent Terminal**。它是一个独立于经典 Windows Terminal 的应用。
2. 打开智能体的设置，找到 **BYOM**（自带模型）或 **Custom endpoint or local model** 部分。
3. 选择 **Add New** 并输入：
   - **Base URL:** `http://localhost:13305/v1`
   - **Model ID:** 你在第 2 部分步骤 3 中记下的模型名称
4. 保存，然后从模型下拉列表中选择你的新提供方。自定义模型会带有 `(BYOK)` 后缀。

<!-- Screenshot: the BYOM / custom endpoint dialog with Base URL and Model ID filled in, just before saving. -->
<p align="center">
  <img src="assets/add_lemonade_endpoint.png" alt="Adding a local Lemonade model to Intelligent Terminal: the custom endpoint dialog with the Base URL and Model ID filled in" width="600"/>
</p>

5. 按 `Ctrl+Shift+.` 打开智能体窗格并向它提问。它可以浏览你的文件夹、写入文件，并帮助你处理复杂的终端命令。

> [!TIP]
> 你的提示词现在会发送到运行在你自己的 GPU 和 NPU 上的模型。没有任何数据离开这台机器 — 你可以在智能体工作时观察 Lemonade 的 Web UI 是否随之出现活动来确认这一点。


<!-- Screenshot: the terminal with the agent pane open, mid-task — e.g. reading a file or navigating a folder — with the local (BYOK) model selected and visible. -->
<p align="center">
  <img src="assets/agent_pane_screen.png" alt="Intelligent Terminal with the agent pane open, using the local Lemonade model to read a file and navigate the project folder" width="600"/>
</p>

> [!NOTE]
> Intelligent Terminal 将端点凭据存储在 Windows 凭据管理器中，而不是设置文件中。如需日后更改密钥，请移除该端点后重新添加。

### 可选：连接 GitHub Copilot CLI

> [!IMPORTANT]
> **你必须先登录 GitHub，才能配置本地模型。** Copilot CLI 将自定义提供方配置置于 GitHub 账户身份验证之后，因此即使你的最终状态完全是本地的，登录这一步也不可避免。一个免费的 GitHub Copilot 账户就足够了。

Copilot CLI 已在你的 PATH 中，并且在 Terminal 下拉列表中有一个专用配置文件。

1. 打开 **Windows Terminal** 并选择 **GitHub Copilot** 配置文件，或在任意 shell 中运行 `copilot`。
2. 如果你尚未完成初始设置，请先完成。
3. 配置一个兼容 OpenAI 的自定义提供方，使其指向 Lemonade 端点（`http://localhost:13305/v1`）并使用你的模型名称。

进入后可用的实用命令：

| 命令 | 作用 |
|---------|--------------|
| `/plan` | 在编写任何代码之前起草实现计划 |
| `Shift+Tab` | 循环切换智能体模式，包括 autopilot |
| `/resume` | 恢复之前的会话及其上下文 |

### 选择本地还是云端

这两个工具都可以在提供方之间切换，这使得两级工作流切实可行：

- **本地 (Lemonade)** — 日常编程、重构、解释代码、迭代。无限制、私密、可离线工作。
- **云端** — 偶尔遇到的、需要前沿模型额外能力的问题。

大多数工作都可以轻松归入第一类，这正是拥有如此强大的本地算力的意义所在。

---

## 后续步骤

| 如果你想… | 试试这份操作手册 |
|-----------------|-------------------|
| 深入学习 Lemonade — 视觉、语音、图像生成、后端 | [Lemonade 入门](https://developer.amd.com/playbooks/lemonade-getting-started) |
| 使用基于节点的工作流生成图像 | [使用 ComfyUI 和 Z Image Turbo 生成图像](https://developer.amd.com/playbooks/comfyui-image-gen) |
| 在 VS Code 中使用本地模型 | [使用 VSCode 和 Qwen3-Coder 进行本地 LLM 编程](https://developer.amd.com/playbooks/vscode-qwen3-coder) |
| 在本地服务器上构建智能体工作流 | [使用 Lemonade Server 在本地运行 OpenClaw](https://developer.amd.com/playbooks/openclaw-lemonade-server) |
| 使用你自己的数据微调模型 | [使用 Unsloth 微调 LLM](https://developer.amd.com/playbooks/unsloth-llms-finetuning) |

## 故障排除

### 智能体工具无法访问模型

Lemonade 不会在登录时自动启动 — 请从“开始”菜单打开它。要确认服务器已启动：

<!-- @test:id=zenith-lemonade-status timeout=60 -->
```powershell
lemonade status
```
<!-- @test:end -->

### 模型名称被拒绝

模型名称必须与 Lemonade 报告的名称完全一致。重新运行 `/api/v1/models` 命令，并原样复制其中的值。

### 检查 ROCm PyTorch

你的 GPU 无需任何设置即可供 PyTorch 使用。验证方法如下：

<!-- @test:id=zenith-torch-check timeout=120 -->
```powershell
python -c "import torch; print('GPU available:', torch.cuda.is_available())"
```
<!-- @test:end -->

如果返回 `False`，请从任务栏打开 **AMD Ryzen AI Developer Center**，安装所有待处理的更新，然后重启。

### 使用大模型时响应缓慢

Token 生成速度受限于内存带宽而非内存容量，因此更大的模型并不是简单地按其大小成比例变慢。请切换到混合专家模型，例如 Qwen3.6 35B MTP，它在生成每个 token 时只激活一小部分参数，生成速度比规模相近的稠密模型快得多。

### 模型下拉列表为空

镜像中不附带任何模型。请先通过 Lemonade 的 Model Manager 下载一个模型，参见第 2 部分的第 2 步。