<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

<!-- auto-translated-disclaimer v2 -->
> [!WARNING]
> **机器翻译。**本页面由英文自动翻译，未经人工审核。其中可能包含错误，某些说明、命令、下载内容、产品可用性或其他内容可能因语言或地区而异。如内容存在任何不一致或差异，应以英文原版 playbook 为准。
<!-- auto-translated-disclaimer:end -->

# 平台配置

本文档描述了在 AMD ROCm™ 软件上运行此 playbook 所需的平台配置。

## 所需应用程序/框架
### Windows/Linux

TheNoise 应通过 [uv](https://docs.astral.sh/uv/) 从源代码安装。启动器脚本（Linux 上的 `./thenoise.sh`，Windows 上的 `thenoise.bat`）会创建一个托管的 Python 虚拟环境，为该 GPU 安装 ROCm 版本的 PyTorch，并以可编辑模式安装 TheNoise。克隆仓库需要用到 [Git](https://git-scm.com/downloads)。无需其他设置。

- [uv](https://docs.astral.sh/uv/) 和 Git 是唯一的系统先决条件。
- ROCm torch 版本会根据 GPU 自动选择（Linux 上为 `/sys/class/kfd`；Windows 上为该 GPU 的 PCI 设备 ID，可通过 `$env:GFX_ARCH` 进行覆盖）。
- 克隆得到的根目录是执行所有 `generate`、`edit` 和 `serve` 命令的工作目录。

## 所需模型

### Windows/Linux

Flux.2 Klein 4B 模型通过项目的辅助工具下载到
`./models/klein/`：

```bash
.venv/bin/python scripts/download.py --model klein
```

| 模型类型 | 文件名 | 位置 | 大小 | 下载 |
|------------|----------|----------|------|------|
| 扩散模型 | `flux-2-klein-4b.safetensors` | `models/klein/split_files/diffusion_models/` | ~7.8 GB | [链接](https://huggingface.co/Comfy-Org/vae-text-encorder-for-flux-klein-4b/resolve/main/split_files/diffusion_models/flux-2-klein-4b.safetensors) |
| 文本编码器 | `qwen_3_4b.safetensors` | `models/klein/split_files/text_encoders/` | ~8 GB | [链接](https://huggingface.co/Comfy-Org/vae-text-encorder-for-flux-klein-4b/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors) |
| VAE | `flux2-vae.safetensors` | `models/klein/split_files/vae/` | ~0.3 GB | [链接](https://huggingface.co/Comfy-Org/vae-text-encorder-for-flux-klein-4b/resolve/main/split_files/vae/flux2-vae.safetensors) |

如果 `scripts/download.py --model klein` 顺利完成且上述三个文件均存在于 `./models/klein/` 下，则说明模型已正确放置。

## 硬件要求

- 一块支持 ROCm 的 **AMD GPU**。主要目标平台：**AMD Ryzen™ AI Halo Developer Platform**
  （gfx1151）；同时也在 gfx1150 / gfx1152 以及 AMD Radeon™ 独立显卡上测试过。
- **内存：** 最低 32 GB；建议 64 GB 以上。128 GB 的 Strix Halo
  配置可以流畅运行所有内容。
- **磁盘：** 上述模型文件（Flux.2 Klein 4B 总计约 16 GB）
  外加几 GB 的余量空间。