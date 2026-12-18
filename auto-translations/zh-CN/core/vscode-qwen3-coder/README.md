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

<!-- @device:stx,krk,rx7900xt,rx9070xt,r9700 -->
> [!NOTE]
> 本 playbook 至少需要 **32GB** 系统内存。
<!-- @device:end -->

## 概述

编程智能体是功能强大的工具，通过与由大语言模型 (LLM) 驱动的 AI 智能体协作，为开发者赋能。它们可以嵌入到终端或 VS Code 等开发环境中，无缝融入开发者的工作流程。

本教程演示如何使用 Cline、VS Code 和 LM Studio 在你的本地机器上完全本地化地运行编程智能体。

<!-- @device:halo_box -->
> **注意：** 部分 AMD Ryzen AI Halo 系统已预装本 playbook 所需的模型，而另一些则没有。两种情况均受支持。当你进行到 **启动并配置 LM Studio** 部分时，请检查该模型在 LM Studio 中是否已可用——如果已可用，你可以直接加载；如果没有，请先在其中下载。
<!-- @device:end -->

## 你将学到什么

* 如何运行带有 Cline 编程智能体的 VS Code，以辅助完成软件工程任务。
* 如何配置 Cline 与 LM Studio 通信，以实现编程智能体的本地推理。
* 如何使用本地编程智能体解决实际的软件工程任务。 

<!-- @device:halo_box,halo,grgh,stx,krk -->
## 设置内存配置

<!-- @require:memory-config -->
<!-- @device:end -->

<!-- @device:halo_box -->
## 检查软件更新
> **注意**：如果尚未安装 VS Code，你可以通过 Ryzen AI Developer Center 进行安装。

<!-- @require:software-update -->
<!-- @device:end -->

## 安装必备软件

<!-- @require = dependency docs rendered on the website; @prereq = CI-only, validated and auto-installed before tests (never rendered) -->
<!-- @require:lmstudio,vscode -->
<!-- @prereq:lmstudio-models-qwen3-coder-30b,lmstudio,vscode -->

## 启动并配置 LM Studio

我们将使用 LM Studio 来提供驱动编程智能体的 LLM 服务。

- 在搜索栏中搜索 `LM Studio` 并启动该应用程序。你将看到以下页面。

![LM Studio 初始界面](assets/initial-lm-studio.png)

接下来，我们必须在系统上加载 LLM。我们将使用具有较大上下文长度的 `Qwen3-Coder-30B-A3B` 模型。如果该模型尚未安装，请先使用 Model 选项卡（搜索图标）下载；出厂时已预装该模型的系统可以直接加载。
- 点击 LM Studio 窗口顶部的搜索栏，或按 `CTRL+L`。点击开关 `Manually choose model load parameters`，然后点击 Qwen3-Coder-30B-A3B 模型。
- 将上下文长度从 `4096` 更改为 `32768`，并确保 `GPU Offload` 处于最大值。然后，点击 `Load Model`

![选择模型](assets/model-list-zoomed.png)

我们使用较大的上下文长度，以便智能体能够处理大型代码库并记住已做出的更改。

![配置模型](assets/selecting-model-zoomed.png)

接下来，我们需要启用 LM Studio Server。 
- 在 LM Studio 左侧点击 Developer 选项卡，或按 `CTRL+2`。
- 检查状态开关，并确保其设置为 `Running`。

<!-- @os:windows -->
<!-- @test:id=lmstudio-server-up-windows timeout=120 hidden=True -->
```powershell
lms server start --port 1234
curl.exe -s http://127.0.0.1:1234/v1/models
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=lmstudio-server-up-linux timeout=120 hidden=True -->
```bash
lms server start --port 1234
curl -s http://127.0.0.1:1234/v1/models
```
<!-- @test:end -->
<!-- @os:end -->

![服务器状态](assets/lm-studio-server-status.png)

<!-- @os:windows -->
<!-- @test:id=lmstudio-select-gpu-runtime-windows timeout=120 hidden=True -->
```powershell
# CI: pin a GPU (Vulkan) runtime so tests don't fall back to the CPU engine.
lms runtime ls
$rt = ((lms runtime ls) -match 'vulkan' | Select-Object -First 1)
if ($rt) {
  lms runtime select (($rt.Trim() -split '\s+')[0])
  lms runtime ls | Select-String 'ENGINE|✓'
} else {
  Write-Output "WARNING: no Vulkan runtime installed; GPU acceleration unavailable. Install with: lms get <vulkan-runtime>"
}
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=lmstudio-load-qwen3-coder-windows timeout=1200 hidden=True -->
```powershell
lms unload --all
lms ps
$ID = "qwen3coder-32k-$env:GITHUB_RUN_ID"
Set-Content -Path "$env:TEMP\lmstudio_model_id.txt" -Value $ID -Encoding utf8
# retry once: large-model loads can transiently fail under memory pressure
lms load qwen3-coder-30b --context-length 32768 --gpu max --identifier "$ID" -y
if ($LASTEXITCODE -ne 0) { lms unload --all; Start-Sleep 5; lms load qwen3-coder-30b --context-length 32768 --gpu max --identifier "$ID" -y }
lms ps
lms chat "$ID" -p "Reply with exactly: OK"
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=lmstudio-select-gpu-runtime-linux timeout=120 hidden=True -->
```bash
# CI: pin a GPU (Vulkan) runtime so tests don't fall back to the CPU engine.
lms runtime ls
GPU_RT="$(lms runtime ls 2>/dev/null | awk '/vulkan/{print $1; exit}')"
if [ -n "$GPU_RT" ]; then
  lms runtime select "$GPU_RT"
  lms runtime ls | grep -E 'ENGINE|✓'
else
  echo "WARNING: no Vulkan runtime installed; GPU acceleration unavailable. Install with: lms get <vulkan-runtime>"
fi
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=lmstudio-load-qwen3-coder-linux timeout=1200 hidden=True -->
```bash
lms unload --all || true
lms ps
ID="qwen3coder-32k-${GITHUB_RUN_ID}"
echo "$ID" > /tmp/lmstudio_model_id.txt
# retry once: large-model loads can transiently fail under memory pressure
lms load qwen3-coder-30b --context-length 32768 --gpu max --identifier "$ID" -y || { lms unload --all; sleep 5; lms load qwen3-coder-30b --context-length 32768 --gpu max --identifier "$ID" -y; }
lms ps # Verify model is really loaded
lms chat "$ID" -p "Reply with exactly: OK"
```
<!-- @test:end -->
<!-- @os:end -->

## 启动并配置 VS Code

我们将在 VS Code 中安装 Cline 扩展，并将其连接到我们刚刚创建的 LM Studio 服务器。
- 在搜索栏中搜索 `VS Code` 并启动该应用程序。
- 点击 VS Code 左侧栏中的 `Extensions` 图标并搜索 `Cline`。然后，点击 `Install` 按钮。 

![安装 Cline 扩展](assets/installing-cline-vscode-extension.png)

- 左侧应该会出现一个 Cline 图标。点击它以打开 Cline。此时会出现一个窗口，询问 `How will you use Cline?` 由于我们将使用通过 LM Studio 运行的本地 LLM，请选择 `Bring my own API Key` 并点击 `Continue`。 

<!-- @os:windows -->
<!-- @test:id=cline-install-and-verify-windows timeout=300 hidden=True -->
```powershell
code --install-extension saoudrizwan.claude-dev
code --list-extensions | Select-String -Pattern "saoudrizwan.claude-dev"
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=cline-install-and-verify-linux timeout=300 hidden=True -->
```bash
code --install-extension saoudrizwan.claude-dev
code --list-extensions | grep -i "saoudrizwan.claude-dev"
```
<!-- @test:end -->
<!-- @os:end -->

![创建账户](assets/cline-how-will-you-use-cline-zoomed.png)

接下来，我们需要配置 Cline，使其与我们设置好的 LM Studio 服务器通信。 
- 将 API Provider 设置为 `LM Studio`，并将模型设置为 `Qwen3-Coder-30B-A3B-GGUF`。 

>**提示**：可能已有更新的模型可用。如有需要，可以考虑下载并切换到 Qwen3.6 模型。


![模型配置](assets/cline-model-configuration-zoomed.png)

## 创建你的第一个项目

让我们使用本地智能体来创建一个网站吧！在 VSCode 中打开你选择的一个目录，Cline 将在其中创建文件。
- 为此，请在 VS Code 左上角前往 `File -> Open Folder`，并选择一个文件夹，例如 `Documents`。

![VS Code 空文件夹](assets/open-cline-test.png)

现在我们已准备好向本地编程智能体发送提示词。 
- 点击左侧栏中的 Cline 扩展，并输入提示词以启动智能体。作为示例，让我们使用以下提示词：
```code
Create a website showcasing the ability to run local large-language models on an AMD device.
```

随后，智能体将开始根据提示词创建文件。作为用户，你可以在 VS Code 中观看代码的生成过程，如下所示。每次 Cline 想要创建文件时，你可能都需要点击 `Save`。 

![Cline 代码生成](assets/cline-code-generation.png)

软件生成完毕后，智能体的工作即告完成，你可以运行该应用程序。在本例中，智能体写入了三个文件：`index.html`、`script.js` 和 `styles.css`。只需双击 HTML 文件，我们就可以加载生成的网站并与之交互。

<!-- @os:windows -->
<!-- @test:id=lmstudio-coding-prompt-endpoint-windows timeout=300 hidden=True -->
```python
import json, urllib.request, os

model_id_path = os.path.join(os.environ["TEMP"], "lmstudio_model_id.txt")
with open(model_id_path, "r", encoding="utf-8") as f:
    model_id = f.read().strip()

req = urllib.request.Request(
    "http://127.0.0.1:1234/v1/chat/completions",
    data=json.dumps({
        "model": model_id,
        "messages": [{"role":"user","content":"Write a Python function add(a,b) that returns a+b. Only output code."}],
        "temperature": 0,
        "max_tokens": 64
    }).encode("utf-8"),
    headers={"Content-Type":"application/json"},
    method="POST",
)
with urllib.request.urlopen(req, timeout=120) as r:
    print(r.read().decode("utf-8", "replace"))
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=lmstudio-coding-prompt-endpoint-linux timeout=300 hidden=True -->
```python
import json, urllib.request
with open("/tmp/lmstudio_model_id.txt", "r", encoding="utf-8") as f:
    model_id = f.read().strip()
req = urllib.request.Request(
    "http://127.0.0.1:1234/v1/chat/completions",
    data=json.dumps({
        "model": model_id,
        "messages": [{"role":"user","content":"Write a Python function add(a,b) that returns a+b. Only output code."}],
        "temperature": 0,
        "max_tokens": 64
    }).encode("utf-8"),
    headers={"Content-Type":"application/json"},
    method="POST",
)
with urllib.request.urlopen(req, timeout=120) as r:
    print(r.read().decode("utf-8", "replace"))
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=lmstudio-server-stop-windows timeout=300 hidden=True -->
```powershell
$ID = Get-Content "$env:TEMP\lmstudio_model_id.txt" -Raw
$ID = $ID.Trim()
lms unload "$ID"
lms ps
lms server stop
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=lmstudio-server-stop-linux timeout=300 hidden=True -->
```bash
ID="$(cat /tmp/lmstudio_model_id.txt)"
lms unload "$ID" || true
lms ps
lms server stop
```
<!-- @test:end -->
<!-- @os:end -->

## 后续步骤

生成网站后，你可以继续使用 Cline 来改进网站。以下是两项可行的改进：

- **文档**：只需向智能体输入提示词 `Add a README`，智能体就会生成一个用于说明该网站的 `README.md` 文件。
- **动画**：向模型输入提示词 `Add an animation that visually represents a large language model running on a laptop.`，即可为网站生成一段动画。

我们鼓励你尝试使用这套配置生成其他应用程序。以下是我们尝试过的一些有趣示例：

- **复古街机游戏**：试试其他提示词。让智能体使用 `PyGame` 包以 Python 创建复古风格的游戏也很有趣，可使用以下提示词：

```code
Create a simple pong game using the PyGame python package.
```

- **数据分析**：编程智能体特别有用的一个领域是脚本编写和数据分析。下面这个提示词可以展示本地模型生成股票价格可视化数据分析软件的能力：

```code
Write a Python script that fetches daily price data for AMD (ticker: AMD) from an online API (use the yfinance library so no API key is needed). Loads the last 365 calendar days of data into a Pandas DataFrame. Computes 20-day and 50-day simple moving averages of the closing price. Store the data in a sqlite database and when the script is first run check to see if the sqlite database contains the requested data, if not, fetch it from the API. Plots a single matplotlib line chart with: Close, SMA-20, and SMA-50. Include a title, axis labels, and a legend. Saves the figure to amd_price_sma.png in the current directory and prints the path when done. Allow the user to pass in command line arguments for the total time period of data, the time period for the simple moving average to calculate, as well as to provide different tickers.
```

## 资源

以下是一些补充资源，可帮助你进一步了解编程智能体、Cline 以及如何运行工作负载

* 有关 AMD 与 LM Studio 合作及集成的更多信息：https://www.amd.com/en/ecosystem/isv/consumer-partners/lm-studio.html
* AMD 博客，介绍如何在 AMD Ryzen™ AI 和 Radeon™ 显卡上运行 Cline：https://www.amd.com/en/blogs/2025/how-to-vibe-coding-locally-with-amd-ryzen-ai-and-radeon.html
* Cline 博客，介绍如何在 AI PC 上本地运行编程智能体：https://cline.bot/blog/local-models-amd