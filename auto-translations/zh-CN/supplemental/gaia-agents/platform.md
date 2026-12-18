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

应按照 [GAIA 安装指南](../../dependencies/gaia.md)中提供的说明预先安装 GAIA。

应按照 [Lemonade 安装指南](../../dependencies/lemonade.md)中提供的说明预先安装 Lemonade Server。

## 必需的模型

### Windows/Linux

硬件顾问智能体使用 **Qwen3-Coder-30B** 进行智能体推理。该模型会在执行 `gaia init` 期间自动下载，无需手动下载模型。