<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

<!-- auto-translated-disclaimer v2 -->
> [!WARNING]
> **机器翻译。**本页面由英文自动翻译，未经人工审核。其中可能包含错误，某些说明、命令、下载内容、产品可用性或其他内容可能因语言或地区而异。如内容存在任何不一致或差异，应以英文原版 playbook 为准。
<!-- auto-translated-disclaimer:end -->

# 平台配置

本文档介绍运行此 playbook 所需的平台配置。

## 必需的应用/框架
### Windows/Linux

应按照 [ComfyUI 安装指南](../../dependencies/comfyui.md)中提供的说明预先安装 ComfyUI。

## 必需的模型

### Windows/Linux

以下模型必须位于 ComfyUI 安装目录下的 `models` 文件夹中。

| 模型类型 | 文件名 | 大小 | 位置 | 下载 |
|------------|----------|------|----------|----------|
| 文本编码器 | `qwen_3_4b.safetensors` | 7.49 GB | `models/text_encoders/` | [链接](https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors) |
| LoRA | `pixel_art_style_z_image_turbo.safetensors` | 162.25 MB | `models/loras/` | [链接](https://huggingface.co/tarn59/pixel_art_style_lora_z_image_turbo/resolve/main/pixel_art_style_z_image_turbo.safetensors) |
| 扩散模型 | `z_image_turbo_bf16.safetensors` | 11.46 GB | `models/diffusion_models/` | [链接](https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/diffusion_models/z_image_turbo_bf16.safetensors) |
| VAE | `ae.safetensors` | 319.77 MB | `models/vae/` | [链接](https://huggingface.co/Comfy-Org/z_image_turbo/resolve/main/split_files/vae/ae.safetensors) |


要测试模型是否已正确放置，请[使用引导网站预览 ComfyUI playbook](https://github.com/amd/playbooks/blob/main/CONTRIBUTING.md#5-preview-and-submit) 并按照说明操作。如果在启动 Z-Image Turbo 模板时没有出现“Models not found”页面，则说明模型已正确放置。