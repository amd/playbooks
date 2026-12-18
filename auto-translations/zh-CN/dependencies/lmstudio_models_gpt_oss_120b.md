<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

### 在 LM Studio 上下载 GPT-OSS 120B

<!-- @device:halo_box -->
> **注意:** 如果 LM Studio 中已有此模型,你可以跳过本节。否则,请按照以下步骤进行下载。
<!-- @device:end -->

要下载 GPT-OSS 120B 模型:

1. 按下键盘上的 "Ctrl" + "Shift" + "M",或点击左侧边栏中的 "Discover" 选项卡(放大镜图标)
2. 搜索 `ggml-org/gpt-oss-120b-GGUF`
3. 选择 `mxfp4` 并点击 Download

<p align="center">
  <img src="/api/dependencies/assets/lmstudio_download.png" alt="LM Studio Download Models" width="600"/>

LM Studio 会自动下载模型并将其放置到正确的目录中。

如果你想下载更多模型,可以在 Discover 选项卡中搜索它们,其余的工作将由 LM Studio 处理。

<!-- @os:windows -->
<!-- @test:id=lmstudio-model-present-windows timeout=60 hidden=True -->
```powershell
lms ls --llm | Select-String -Pattern "gpt-oss-120b"
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=lmstudio-model-present-linux timeout=60 hidden=True -->
```bash
lms ls --llm | grep -i "gpt-oss-120b"
```
<!-- @test:end -->
<!-- @os:end -->