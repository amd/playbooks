<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

<!-- auto-translated-disclaimer v2 -->
> [!WARNING]
> **机器翻译。**本页面由英文自动翻译，未经人工审核。其中可能包含错误，某些说明、命令、下载内容、产品可用性或其他内容可能因语言或地区而异。如内容存在任何不一致或差异，应以英文原版 playbook 为准。
<!-- auto-translated-disclaimer:end -->

# 平台配置

本文档介绍在 AMD ROCm™ 软件上运行本 playbook 时预期的平台配置。

## 所需应用/框架
### Windows/Linux

TheNoise 应使用 [uv](https://docs.astral.sh/uv/) 从源码安装。启动脚本（Linux 上为 `./thenoise.sh`，Windows 上为 `thenoise.bat`）会创建一个受管理的 Python 虚拟环境，为 GPU 安装 ROCm 版本的 PyTorch，并以可编辑模式安装 TheNoise。克隆仓库需要 [Git](https://git-scm.com/downloads)。无需其他设置。

- [uv](https://docs.astral.sh/uv/) 和 Git 是仅有的系统前置条件。
- ROCm torch 构建版本会根据 GPU 自动选择（Linux 上通过 `/sys/class/kfd`；Windows 上通过 GPU 的 PCI 设备 ID，可使用 `$env:GFX_ARCH` 覆盖）。
- 克隆根目录是所有 `generate`、`edit` 和 `serve` 命令的工作目录。

## 所需模型

### Windows/Linux

Flux.2 Klein 4B 模型通过项目的辅助脚本下载到
`./models/klein/`：

```bash
.venv/bin/python scripts/download.py --model klein
```

| 模型类型 | 文件名 | 位置 | 大小 | 下载 |
|------------|----------|----------|------|----------|
| 扩散模型 | `flux-2-klein-4b.safetensors` | `models/klein/split_files/diffusion_models/` | ~7.8 GB | [链接](https://huggingface.co/Comfy-Org/vae-text-encorder-for-flux-klein-4b/resolve/main/split_files/diffusion_models/flux-2-klein-4b.safetensors) |
| 文本编码器 | `qwen_3_4b.safetensors` | `models/klein/split_files/text_encoders/` | ~8 GB | [链接](https://huggingface.co/Comfy-Org/vae-text-encorder-for-flux-klein-4b/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors) |
| VAE | `flux2-vae.safetensors` | `models/klein/split_files/vae/` | ~0.3 GB | [链接](https://huggingface.co/Comfy-Org/vae-text-encorder-for-flux-klein-4b/resolve/main/split_files/vae/flux2-vae.safetensors) |

如果 `scripts/download.py --model klein` 顺利完成且
没有报错，并且上述三个文件位于 `./models/klein/` 下，则说明模型已正确放置。

## 硬件要求

- 支持 ROCm 的 **AMD GPU**。主要目标平台：**AMD Ryzen™ AI Halo 开发者平台**
  (gfx1151)；也已在 gfx1150 / gfx1152 和 AMD Radeon™ 独立 GPU 上测试。
- **内存：** 最低 32 GB；建议 64 GB 以上。128 GB 的 Strix Halo
  配置可以轻松运行所有内容。
- **磁盘：** 上述模型文件（Flux.2 Klein 4B 总计约 16 GB），外加
  几 GB 的余量。