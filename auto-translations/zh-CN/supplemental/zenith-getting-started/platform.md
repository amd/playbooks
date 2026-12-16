<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

<!-- auto-translated-disclaimer v2 -->
> [!WARNING]
> **机器翻译。**本页面由英文自动翻译，未经人工审核。其中可能包含错误，某些说明、命令、下载内容、产品可用性或其他内容可能因语言或地区而异。如内容存在任何不一致或差异，应以英文原版 playbook 为准。
<!-- auto-translated-disclaimer:end -->

# 平台配置 — Windows Ryzen AI Halo (Project Zenith)

本文档介绍本 playbook 的预装软件和平台前提条件。它仅适用于 Ryzen AI Halo 的 **Windows** 镜像，该镜像随附 Microsoft Project Zenith。

## AMD AI 软件栈

| 软件 | 版本 | 用途 |
|----------|---------|---------|
| Lemonade Server | 最新发布版本 | 提供 OpenAI 兼容 API 的本地 LLM 服务器。为所有用户安装。登录时不会自动启动。未预装任何模型。 |
| ComfyUI Desktop | 最新发布版本 | 基于节点图的图像和扩散工作流。自带 Python 和 ROCm 运行时。 |
| PyTorch (ROCm) | torch、torchvision、torchaudio，搭配 `rocm-sdk-devel` 7.14.0 | GPU 加速的 PyTorch，以离线方式安装到系统 Python 中 |

## Project Zenith 工具链

| 软件 | 版本 | 备注 |
|----------|---------|-------|
| Python | 3.14.7 | 系统 Python；承载 ROCm PyTorch 软件栈 |
| PowerShell | 7.6.8 | 默认 Terminal 配置文件 |
| Intelligent Terminal | 预览版 | 首次登录时按用户安装 |
| GitHub Copilot CLI | 1.0.94 | 全机安装；拥有专用的 Terminal 配置文件 |
| GitHub Copilot（应用） | 最新版 | 桌面快捷方式已移除；请从“开始”菜单启动 |
| WSL 与 Ubuntu | 26.04.1 | 首次登录时创建每用户副本（约 1.46 GB） |
| Node.js + NVM for Windows | 1.2.2 (nvm) | nvm 仅为第一个用户帐户安装 |
| uv | 最新版 | Python 包和环境管理器 |
| PowerToys | 0.101 | 命令面板按用户注册 |
| .NET SDK | 10 | |
| Windows App CLI (`winapp`) | 最新版 | |
| Git、Visual Studio Code | 最新版 | |
| GitHub CLI、Azure CLI | 最新版 | |
| Oh My Posh、Coreutils for Windows | 最新版 | 已注册到每个用户的 PowerShell 配置文件中 |
| OpenSSH Server | 系统内置 | 已安装；`sshd` 服务默认处于禁用和停止状态 |

## 预配置的 Windows 设置

| 设置 | 值 |
|---------|-------|
| 长路径 | 已在全机范围启用 (`LongPathsEnabled = 1`) |
| 文件资源管理器 | 在标题栏中显示完整路径 |
| 外观 | 为新用户设置深色模式 |
| 字体 | Cascadia Mono NF、Cascadia Mono NF Italic、Cascadia Code NF |
| Terminal 默认配置文件 | PowerShell 7 |
| 任务栏固定项 | Windows Terminal、Visual Studio Code、AMD Ryzen AI Developer Center |

## 本地服务器端点

| 属性 | 值 |
|----------|-------|
| 基础 URL | `http://localhost:13305/v1` |
| 备用路径前缀 | `http://localhost:13305/api/v1` |
| 身份验证 | 默认无。要求密钥非空的应用可接受任意占位符。 |
| 健康检查 | `http://localhost:13305/api/v1/health` |
| 模型列表 | `http://localhost:13305/api/v1/models` |

## 模型

镜像中未预装任何模型。模型通过 Lemonade 的 Model Manager 或 CLI 按需下载。

在本平台上进行智能体工作的推荐起点：

| 模型 | 类型 | 备注 |
|-------|------|-------|
| Qwen3.8 27B | 稠密 | 单 token 推理能力更强；生成速度较慢，因为吞吐量受带宽限制 |
| Qwen3.6 35B MTP | 混合专家 | 在相近规模下交互响应更快；通常是智能体工作流更好的默认选择 |

### 默认模型存储位置

通过 Lemonade 下载的模型遵循 Hugging Face Hub 规范：

| 平台 | 默认路径 |
|----------|-------------|
| Windows | `%USERPROFILE%\.cache\huggingface\hub\` |

设置 `HF_HOME` 环境变量可更改存储位置。

## 硬件要求

| 硬件目标 | 要求 |
|----------------|-------------|
| **设备** | AMD Ryzen AI Halo (Gorgon Halo)，Windows 镜像 |
| **GPU** | AMD Radeon™ 集成显卡 (RDNA 3.5) |
| **NPU** | AMD XDNA™ 2 NPU，供 Lemonade 混合执行模式使用 |
| **内存** | 最低 64 GB；运行更大的模型建议 128 GB 及以上 |

## 网络要求

- 首次下载模型需要互联网连接（1–25 GB，视模型而定）
- 如使用云端智能体，登录时需要互联网连接
- 模型下载完成后，本地推理无需互联网连接

## 已知平台注意事项

- **Lemonade Server 登录时不会自动启动。** 其启动快捷方式已从镜像中移除，因此必须先手动启动，依赖它的应用才能访问该端点。
- **nvm 仅为第一个用户帐户安装。** Node.js 同时也在全机范围安装，因此可能需要调整两者之间的 PATH 优先级。
- **Intelligent Terminal 按用户安装**，在首次登录时安装，而非全机安装。
- **Intelligent Terminal 中的自定义模型端点需要以 GitHub Copilot CLI 或 OpenCode** 作为底层智能体。其他内置智能体不支持自定义的 OpenAI 兼容提供方。