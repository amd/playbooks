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

ComfyUI 是一款功能强大的节点式界面，适用于 Stable Diffusion 及其他扩散模型。与只提供简单提示词输入框的传统文生图界面不同，ComfyUI 将整个图像生成流程以可视化图的形式呈现出来，让你能够精细控制从文本编码、潜空间操作到最终解码的每一个步骤。

本教程将教你如何在 GPU 上将 ComfyUI 与 Z Image Turbo 模型搭配使用，生成高质量的 AI 图像。

<!-- @device:halo_box -->
> **注意：** 部分 AMD Ryzen AI Halo 系统已预装本教程所需的模型，部分则没有。两种情况均受支持。进行到模型下载部分时，请检查 ComfyUI 中是否已有该模型——如果已有，可以跳过下载；如果没有，请按照该部分的步骤进行下载。
<!-- @device:end -->

## 你将学到什么

- 如何启动 ComfyUI 并加载 Z-Image Turbo 模板
- 了解扩散流程的各个组件
- 生成图像并调整生成参数
- 保存和分享工作流

<!-- @device:halo_box,halo,grgh,stx,krk -->
## 设置内存配置

<!-- @require:memory-config -->
<!-- @device:end -->

<!-- @device:halo_box -->
## 检查软件更新

<!-- @require:software-update -->
<!-- @device:end -->

## 安装软件前置依赖

<!-- @os:windows -->
<!-- @require:driver,comfyui -->
<!-- @os:end -->

<!-- @os:linux -->

<!-- @device:halo,grgh,stx,krk,rx7900xt,rx9070xt,r9700 -->
**授予你的用户访问 GPU 设备的权限**（需注销并重新登录后生效）：

```bash
sudo usermod -aG render,video $LOGNAME
```

#### 创建虚拟环境
在 Linux 上，在你选择的目录中打开终端，并运行以下命令来创建 venv：

<!-- @test:id=create-venv-linux timeout=300 -->
```bash
sudo apt update
sudo apt install -y python3-venv
python3 -m venv comfyui-env
source comfyui-env/bin/activate
```
<!-- @test:end -->
<!-- @setup:id=activate-venv command="source comfyui-env/bin/activate" -->
<!-- @device:end -->

<!-- @require:driver,pytorch,comfyui -->
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=comfyui-desktop-workspace-present-windows timeout=60 hidden=True -->
```powershell
# The new Comfy Desktop (since June 2026) installs into %LOCALAPPDATA%\Comfy-Desktop\
# Layout: ComfyUI-Installs\<name>\ComfyUI\ holds main.py + .venv
#         ComfyUI-Shared\ holds the shared model library
$instBase  = Join-Path $env:LOCALAPPDATA "Comfy-Desktop\ComfyUI-Installs\ComfyUI"
$comfyRoot = Join-Path $instBase "ComfyUI"
$py        = Join-Path $comfyRoot ".venv\Scripts\python.exe"
$mainPy    = Join-Path $comfyRoot "main.py"
$sharedModels = Join-Path $env:LOCALAPPDATA "Comfy-Desktop\ComfyUI-Shared\models"

if (-not (Test-Path $instBase))     { throw "Comfy Desktop instance not found at: $instBase" }
if (-not (Test-Path $comfyRoot))    { throw "ComfyUI source not found at: $comfyRoot" }
if (-not (Test-Path $py))           { throw "ComfyUI venv python not found: $py" }
if (-not (Test-Path $mainPy))       { throw "ComfyUI main.py not found: $mainPy" }
if (-not (Test-Path $sharedModels)) { throw "Comfy Desktop shared models dir not found: $sharedModels" }

Write-Host "OK: instance root: $instBase"
Write-Host "OK: ComfyUI source: $comfyRoot"
Write-Host "OK: Python: $py"
Write-Host "OK: main.py: $mainPy"
Write-Host "OK: shared models: $sharedModels"
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=comfyui-clone-linux timeout=300 hidden=True -->
```bash
set -euo pipefail
if [ -d "ComfyUI/.git" ]; then
 (cd ComfyUI && git fetch --all && git reset --hard origin/master)
else
 git clone https://github.com/Comfy-Org/ComfyUI.git
fi
cd ComfyUI
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux --> 
<!-- @test:id=comfyui-requirements-linux timeout=600 hidden=True setup=activate-venv -->
```bash
set -euo pipefail
python -m pip install --upgrade pip
python -m pip install -r ./ComfyUI/requirements.txt
```
<!-- @test:end --> 
<!-- @os:end -->

<!-- @os:windows -->
<!-- @test:id=comfyui-sync-requirements-windows timeout=600 hidden=True -->
```powershell
$comfyRoot = Join-Path $env:LOCALAPPDATA "Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI"
$py  = Join-Path $comfyRoot ".venv\Scripts\python.exe"
$req = Join-Path $comfyRoot "requirements.txt"

if (-not (Test-Path $py))  { throw "ComfyUI venv python not found: $py" }
if (-not (Test-Path $req)) { throw "ComfyUI requirements.txt not found: $req" }

& $py -m pip install --upgrade --force-reinstall --no-cache-dir comfyui-frontend-package
if ($LASTEXITCODE -ne 0) { throw "Failed to install comfyui-frontend-package into workspace venv." }

& $py -c "import importlib.metadata as m; print(m.version('comfyui-frontend-package'))"
if ($LASTEXITCODE -ne 0) { throw "comfyui-frontend-package metadata still missing after install." }
```
<!-- @test:end --> 
<!-- @os:end -->

<!-- @os:windows --> 
<!-- @test:id=comfyui-backend-usable-windows timeout=120 hidden=True -->
```powershell
$py = Join-Path $env:LOCALAPPDATA "Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "Missing ComfyUI venv python: $py" }

& $py -c "import torch; print('torch', torch.__version__); print('cuda_available', torch.cuda.is_available()); print('hip', getattr(torch.version,'hip',None));"
if ($LASTEXITCODE -ne 0) { throw "Torch import/check failed in ComfyUI venv." }
```
<!-- @test:end --> 
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=comfyui-install-rocm-torch-linux timeout=900 hidden=True setup=activate-venv -->
```bash
set -euo pipefail

python - <<'PY'
import torch
print(f"PyTorch version: {torch.__version__}")
print(f"ROCm/HIP version: {getattr(torch.version, 'hip', None)}")
print(f"CUDA/ROCm available: {torch.cuda.is_available()}")
print("PASS: All imports successful")
PY
```
<!-- @test:end --> 
<!-- @os:end -->

<!-- @os:linux --> 
<!-- @test:id=comfyui-verify-torch-linux timeout=120 hidden=True setup=activate-venv -->
```bash
set -euo pipefail
export LD_LIBRARY_PATH=/opt/rocm/lib:${LD_LIBRARY_PATH:-}
python -c "import torch; print('torch', torch.__version__); print('cuda_available', torch.cuda.is_available()); print('hip', getattr(torch.version,'hip',None));"
```
<!-- @test:end --> 
<!-- @os:end -->


<!-- @os:windows --> 
<!-- @test:id=comfyui-populate-models-from-cache-windows timeout=600 hidden=True -->
```powershell
# The new Comfy Desktop (since June 2026) uses a shared model library separate from the ComfyUI source.
# Models are served from %LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\models\
# as configured in shared_model_paths.yaml.
$modelsRoot = Join-Path $env:LOCALAPPDATA "Comfy-Desktop\ComfyUI-Shared\models"
if (-not (Test-Path $modelsRoot)) { throw "Comfy Desktop shared models dir not found: $modelsRoot" }

$cacheDiff = "C:\ModelCache\ComfyUI\models\diffusion_models\z_image_turbo_bf16.safetensors"
$cacheTE   = "C:\ModelCache\ComfyUI\models\text_encoders\qwen_3_4b.safetensors"
$cacheVAE  = "C:\ModelCache\ComfyUI\models\vae\ae.safetensors"

if (-not (Test-Path $cacheDiff)) { throw "models missing on runner: $cacheDiff" }
if (-not (Test-Path $cacheTE))   { throw "models missing on runner: $cacheTE" }
if (-not (Test-Path $cacheVAE))  { throw "models missing on runner: $cacheVAE" }

New-Item -ItemType Directory -Force -Path (Join-Path $modelsRoot "diffusion_models")
New-Item -ItemType Directory -Force -Path (Join-Path $modelsRoot "text_encoders")
New-Item -ItemType Directory -Force -Path (Join-Path $modelsRoot "vae")

Copy-Item -Force $cacheDiff (Join-Path $modelsRoot "diffusion_models\z_image_turbo_bf16.safetensors")
Copy-Item -Force $cacheTE   (Join-Path $modelsRoot "text_encoders\qwen_3_4b.safetensors")
Copy-Item -Force $cacheVAE  (Join-Path $modelsRoot "vae\ae.safetensors")

Write-Host "OK: models copied into $modelsRoot"
```
<!-- @test:end --> 
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=comfyui-populate-models-from-cache-linux timeout=600 hidden=True -->
```bash
cd ComfyUI
cache_diff="/opt/model_cache/ComfyUI/models/diffusion_models/z_image_turbo_bf16.safetensors"
cache_te="/opt/model_cache/ComfyUI/models/text_encoders/qwen_3_4b.safetensors"
cache_vae="/opt/model_cache/ComfyUI/models/vae/ae.safetensors"
test -f "$cache_diff" || (echo "models missing on runner: $cache_diff" && exit 1)
test -f "$cache_te" || (echo "models missing on runner: $cache_te" && exit 1)
test -f "$cache_vae" || (echo "models missing on runner: $cache_vae" && exit 1)
mkdir -p models/diffusion_models models/text_encoders models/vae
cp -f "$cache_diff" models/diffusion_models/z_image_turbo_bf16.safetensors
cp -f "$cache_te" models/text_encoders/qwen_3_4b.safetensors
cp -f "$cache_vae" models/vae/ae.safetensors
```
<!-- @test:end --> 
<!-- @os:end -->


<!-- @os:windows -->
<!-- @test:id=comfyui-server-up-windows timeout=300 hidden=True -->
```powershell
$comfyRoot   = Join-Path $env:LOCALAPPDATA "Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI"
$py          = Join-Path $comfyRoot ".venv\Scripts\python.exe"
$mainPy      = Join-Path $comfyRoot "main.py"
$sharedPaths = Join-Path $env:APPDATA "Comfy Desktop\shared_model_paths.yaml"

$proc = Start-Process -FilePath $py `
 -ArgumentList "`"$mainPy`" --listen 127.0.0.1 --port 8188 --extra-model-paths-config `"$sharedPaths`"" `
 -WorkingDirectory $comfyRoot `
 -NoNewWindow -PassThru

try {
 $ok = $false
 for ($i=0; $i -lt 60; $i++) {
   $resp = curl.exe -s --max-time 2 http://127.0.0.1:8188/
   if ($LASTEXITCODE -eq 0 -and $resp) { $ok = $true; break }
   Start-Sleep -Seconds 1
 }
 if (-not $ok) { throw "ComfyUI server not reachable at http://127.0.0.1:8188/" }
 Write-Host "OK: ComfyUI server is reachable!"
} finally {
 Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
}
```
<!-- @test:end --> 
<!-- @os:end -->

<!-- @os:linux --> 
<!-- @test:id=comfyui-server-up-linux timeout=300 hidden=True setup=activate-venv -->
```bash
set -euo pipefail
export LD_LIBRARY_PATH=/opt/rocm/lib:${LD_LIBRARY_PATH:-}
python ./ComfyUI/main.py --listen 127.0.0.1 --port 8188 >/tmp/comfyui.log 2>&1 &
PID=$!

cleanup() {
 kill -9 "$PID" >/dev/null 2>&1 || true
}
trap cleanup EXIT

ok=0
for i in $(seq 1 60); do
 resp="$(curl -s --max-time 2 http://127.0.0.1:8188/ || true)"
 if [ -n "$resp" ]; then ok=1; break; fi
 sleep 1
done

if [ "$ok" -ne 1 ]; then
 echo "ComfyUI server not reachable at http://127.0.0.1:8188/"
 tail -n 200 /tmp/comfyui.log || true
 exit 1
fi

echo "OK: ComfyUI server is reachable!"
```
<!-- @test:end --> 
<!-- @os:end -->


## 启动 ComfyUI

<!-- @device:halo_box -->
<!-- @os:windows -->
要在 Windows 上启动 ComfyUI，请点击桌面上的 ComfyUI Desktop Launcher。按照步骤安装适用于 AMD 的本地版本。

<p align="center">
  <img src="assets/new_installer.png" alt="ComfyUI Desktop Launcher and Installer" width="600"/>
</p>

然后，点击应用顶部中间的 ComfyUI 按钮。这将打开一个设置选项卡。如果你的 Halo 设备已预装模型，请打开 Storage 选项卡，并确保路径按如下方式设置，以便访问预装的模型。

<p align="center">
  <img src="assets/models_storage.png" alt="ComfyUI Desktop Menu Storage Tab" width="600"/>
</p>

否则，请按照模板中的提示安装模型。

<!-- @os:end -->

<!-- @os:linux -->
在 AMD Ryzen™ AI Halo 上，ComfyUI 运行在预构建的容器中，无需额外配置 Python。

要在 Linux 上启动 ComfyUI，请点击任务栏中的 ComfyUI 快捷方式。它应该会自动在浏览器窗口中打开。
>**提示**：ComfyUI 及其模型存储在 `~/.local/share/ComfyUI/models`。你可以在这里手动添加工作流或新模型。


<!-- @os:end -->
<!-- @device:end -->

<!-- @device:halo,grgh,stx,krk,rx7900xt,rx9070xt,r9700 -->
<!-- @os:windows -->
要在 Windows 上启动 ComfyUI，只需点击桌面上的 ComfyUI 快捷方式。
<!-- @os:end -->

<!-- @os:linux -->

要启动 ComfyUI：

1. 确保你位于 ComfyUI 目录中。 
2. 运行 `python3 main.py --use-pytorch-cross-attention`

ComfyUI 会启动一个本地 Web 服务器。在浏览器中打开 `http://127.0.0.1:8188` 即可访问界面。

> **提示**：使用 ComfyUI 期间请保持终端窗口打开。关闭它将停止服务器。
<!-- @os:end -->
<!-- @device:end -->


## 查找 Z-Image Turbo 模板

在生成图像之前，你需要加载 Z-Image Turbo 模板。查找方法如下：

1. **查看屏幕最左侧边缘**——应用最左侧有一条从上到下的垂直工具栏。

2. **找到文件夹图标**——在左侧工具栏中，找到一个看起来像文件夹的图标。将鼠标悬停在上面时，它会显示“Templates”标签。

<p align="center">
  <img src="assets/templates.png" alt="Templates button in the left toolbar" width="600"/>
</p>

3. **点击文件夹图标**——这将打开 Templates 面板。

4. **搜索“Z-Image Turbo”**——使用搜索栏或滚动浏览可用模板，找到 Z-Image Turbo Text To Image 工作流，然后点击加载。

<p align="center">
  <img src="assets/select-template.png" alt="Selecting the Z-Image Turbo template" width="600"/>
</p>

## 下载模型

<!-- @require:comfyui-models -->
<!-- @prereq:comfyui-models -->

## 了解界面

Z-Image Turbo 模板加载后，你会看到一个包含 2 个主要节点的画布。第一个节点名为“Text to Image (Z-Image-Turbo)”，第二个节点用于查看图像。 

<p align="center">
  <img src="assets/zimagenode.png" alt="ComfyUI Main Node" width="600"/>
</p>


在 Z-Image 节点上，点击右上角的按钮展开该节点并查看子图。

<p align="center">
  <img src="assets/subgraph_good.png" alt="ComfyUI Node Subgraph" width="600"/>
</p>

### 流程组件

Z-Image Turbo 工作流使用四个协同工作的关键模型组件：

| 组件 | 作用 |
|-----------|------|
| **文本编码器**（Qwen 3 4B） | 将你的文本提示词转换为扩散模型能够理解的嵌入 |
| **扩散模型**（Z-Image Turbo） | 核心神经网络，通过迭代去噪将潜在表示转化为图像 |
| **VAE**（变分自编码器） | 在图像与潜空间之间进行编码和解码（将最终的潜变量解码为像素） |
| **LoRA**（可选） | 轻量级适配器，无需重新训练基础模型即可改变风格或主体 |

工作流中的每个节点都对应其中一个组件。数据从左向右流动：文本 → 嵌入 → 引导去噪 → 潜变量 → 最终图像。

## 生成你的第一张图像

Z-Image Turbo 模型已加载完毕。要生成图像：

1. 在主 Z-Image 节点中**输入你的提示词**。描述要尽量详细。下面是一个示例：
   ```
   A photorealistic red fox sitting in a snowy forest clearing, 
   morning light filtering through pine trees, 
   detailed fur texture, bokeh background
   ```
2. **（可选）**：确认或调整子图中的其他具体设置。
3. **点击**右侧角落的**蓝色“Run Workflow”按钮**（或按 `Ctrl+Enter`）
4. 观察各节点在每个步骤执行时依次高亮

整个工作流的执行应在 30 秒内完成。生成的图像会显示在 **Save Image** 节点中，并保存到 `output/` 文件夹。

<!-- @os:windows -->
<!-- @test:id=comfyui-generate-zimage-windows timeout=1200 hidden=True -->
```powershell
$comfyRoot      = Join-Path $env:LOCALAPPDATA "Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI"
$py             = Join-Path $comfyRoot ".venv\Scripts\python.exe"
$mainPy         = Join-Path $comfyRoot "main.py"
$sharedPaths    = Join-Path $env:APPDATA "Comfy Desktop\shared_model_paths.yaml"

$proc = Start-Process -FilePath $py `
 -ArgumentList "`"$mainPy`" --listen 127.0.0.1 --port 8188 --extra-model-paths-config `"$sharedPaths`"" `
 -WorkingDirectory $comfyRoot `
 -NoNewWindow -PassThru

try {
 $ok = $false
 for ($i=0; $i -lt 60; $i++) {
   $resp = curl.exe -s --max-time 2 http://127.0.0.1:8188/
   if ($LASTEXITCODE -eq 0 -and $resp) { $ok = $true; break }
   Start-Sleep -Seconds 1
 }
 if (-not $ok) { throw "ComfyUI server not ready on http://127.0.0.1:8188/" }

 # run submit script from assets working dir (where image_z_image_turbo.json should exist)
 @'
import json, time, urllib.request, urllib.error, sys, os
wf_path = "image_z_image_turbo.json"
if not os.path.exists(wf_path):
 raise SystemExit(f"Missing workflow json in working dir: {os.getcwd()} -> {wf_path}")
with open(wf_path, "r", encoding="utf-8") as f:
 workflow = json.load(f)
data = json.dumps({"prompt": workflow}).encode("utf-8")
req = urllib.request.Request(
 "http://127.0.0.1:8188/prompt",
 data=data,
 headers={"Content-Type":"application/json"},
 method="POST",
)
try:
 with urllib.request.urlopen(req, timeout=60) as r:
   prompt_id = json.load(r)["prompt_id"]
except urllib.error.HTTPError as e:
 body = e.read().decode("utf-8", "replace")
 print("HTTPError", e.code, e.reason)
 print(body)
 sys.exit(1)
except Exception as e:
  print("Request failed:", repr(e))
  sys.exit(1)

for _ in range(600):
 with urllib.request.urlopen(f"http://127.0.0.1:8188/history/{prompt_id}", timeout=60) as r:
   hist = json.load(r)
 entry = hist.get(prompt_id, {})
 if entry.get("outputs"):
   print("OK, output image generated!")
   sys.exit(0)
 time.sleep(1)

print("No outputs after waiting.")
print("history status:", json.dumps(entry.get("status", {})))  # surfaces the ComfyUI node/execution error
sys.exit(1)
'@ | & $py -
 if ($LASTEXITCODE -ne 0) { throw "Workflow submit/generation failed" }

} finally {
 Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
}
```
<!-- @test:end --> 
<!-- @os:end -->


<!-- @os:linux --> 
<!-- @test:id=comfyui-generate-zimage-linux timeout=1200 hidden=True setup=activate-venv -->
```bash
set -euo pipefail
export LD_LIBRARY_PATH=/opt/rocm/lib:${LD_LIBRARY_PATH:-}
# start server
python ./ComfyUI/main.py --listen 127.0.0.1 --port 8188 >/tmp/comfyui.log 2>&1 &
PID=$!

cleanup() {
 kill -9 "$PID" >/dev/null 2>&1 || true
}
trap cleanup EXIT

# wait ready
ok=0
for i in $(seq 1 60); do
 resp="$(curl -s --max-time 2 http://127.0.0.1:8188/ || true)"
 if [ -n "$resp" ]; then ok=1; break; fi
 sleep 1
done

if [ "$ok" -ne 1 ]; then
 echo "ComfyUI server not ready"
 tail -n 200 /tmp/comfyui.log || true
 exit 1
fi

# submit workflow json from assets folder (one level up from ComfyUI)
python - <<'PY'
import json, time, urllib.request, urllib.error, sys, os

wf_path = "image_z_image_turbo.json"
if not os.path.exists(wf_path):
 raise SystemExit(f"Missing workflow json in working dir: {os.getcwd()} -> {wf_path}")

with open(wf_path, "r", encoding="utf-8") as f:
 workflow = json.load(f)

data = json.dumps({"prompt": workflow}).encode("utf-8")
req = urllib.request.Request(
 "http://127.0.0.1:8188/prompt",
 data=data,
 headers={"Content-Type":"application/json"},
 method="POST",
)

try:
 with urllib.request.urlopen(req, timeout=60) as r:
   prompt_id = json.load(r)["prompt_id"]
except urllib.error.HTTPError as e:
 body = e.read().decode("utf-8", "replace")
 print("HTTPError", e.code, e.reason)
 print(body)
 sys.exit(1)

for _ in range(600):
 with urllib.request.urlopen(f"http://127.0.0.1:8188/history/{prompt_id}", timeout=60) as r:
   hist = json.load(r)
 entry = hist.get(prompt_id, {})
 if entry.get("outputs"):
   print("OK, output image generated!")
   sys.exit(0)
 time.sleep(1)

print("No outputs after waiting.")
print("history status:", json.dumps(entry.get("status", {})))  # surfaces the ComfyUI node/execution error
sys.exit(1)
PY
```
<!-- @test:end --> 
<!-- @os:end --> 


<!-- @os:windows -->
<!-- @test:id=comfyui-output-exists-windows timeout=60 hidden=True -->
```powershell
$outDir = Join-Path $env:LOCALAPPDATA "Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI\output"

# ComfyUI saves into date-stamped subdirectories, so recurse to find PNGs
$files = Get-ChildItem -Path $outDir -Filter *.png -File -Recurse -ErrorAction SilentlyContinue
if (-not $files) {
 throw "No PNG files found under: $outDir"
}
$files | Sort-Object LastWriteTime -Descending | Select-Object -First 5 | ForEach-Object { $_.FullName }
```
<!-- @test:end --> 
<!-- @os:end -->

<!-- @os:linux --> 
<!-- @test:id=comfyui-output-exists-linux timeout=60 hidden=True -->
```bash
set -euo pipefail
ls -1 ComfyUI/output/*.png >/dev/null 2>&1 || (echo "No PNG files found in ComfyUI/output" && exit 1)
ls -1t ComfyUI/output/*.png | head -n 5
```
<!-- @test:end --> 
<!-- @os:end -->


<!-- @os:linux -->
## 优化注意力机制以提升性能

现在你已经生成了一张图像，接下来可以调整 ComfyUI 计算**注意力**的方式，让你的 AMD GPU 发挥出最佳性能。在 ROCm 上，注意力后端通过 `--use-pytorch-cross-attention`（上文启动步骤中使用的标志）或 `--use-flash-attention` 等启动标志来选择，它对生成速度、内存占用和稳定性都有显著影响。

可选阅读的 AMD ROCm 博客针对 AMD 平台做了实用的解析，介绍了可用的后端（PyTorch SDPA/AOTriton、Flash Attention/CK Tile、Sage Attention 和 xformers）、每种后端与 ROCm 的对应关系，以及应根据工作负载选择哪个标志：

> **可选 — 获得最佳性能：** [了解用于图像和视频生成的注意力算法及其后端](https://rocm.blogs.amd.com/software-tools-optimization/comfyui-fa-backends/README.html)

该指南给出的简单经验法则是：`--use-pytorch-cross-attention`（PyTorch SDPA）是 AMD 上最稳妥的默认选项，而 `--use-flash-attention` 通常能提供最佳的原始性能。使用不同的标志重新启动 ComfyUI 并比较生成时间，找出最适合你的模型和 GPU 的方案。
<!-- @os:end -->

## 调整生成参数

### KSampler 设置

KSampler 节点控制核心的扩散过程：

| 参数 | 控制内容 | Z-Image Turbo 推荐值 |
|-----------|------------------|-------------------------------|
| **steps** | 去噪迭代次数 | 4–10（turbo 模型经过蒸馏，所需步数更少） |
| **cfg** | 无分类器引导强度，即生成结果遵循提示词的程度 | 1.0–2.0（turbo 模型使用很低的引导强度） |
| **sampler_name** | 去噪算法 | `euler` 和 `res_multistep` 在 turbo 模型上效果很好 |
| **scheduler** | 噪声调度曲线 | `normal` 或 `simple` |
| **seed** | 用于复现结果的随机种子 | 设置固定值，以便在同一构图上反复迭代 |

### 图像尺寸

要调整输出尺寸，请找到 **Empty Latent Image** 节点并修改 **width** 和 **height**。为获得最佳质量，最长边请保持在 1024 像素或以下。

### ModelSamplingAuraFlow

**ModelSamplingAuraFlow** 节点是一个专用的采样修改器，用于调整扩散过程处理噪声调度的方式。在 Z-Image Turbo 工作流中，你会看到该节点连接在模型输出上。

| 参数 | 控制内容 | 推荐值 |
|-----------|------------------|-------------------|
| **shift** | 调整噪声调度的时序，数值越高，越多的细节优化会被推到后面的步骤 | 1.0–4.0（默认值为 3.0） |

何时调整 **shift**：

- **较低的值（1.0–2.0）**：收敛更快，适合简单构图
- **较高的值（3.0–4.0）**：优化过程更平缓，可改善复杂场景中的精细细节

AuraFlow 采样方法专为 Z-Image Turbo 这类流匹配模型设计，可确保整个生成过程中的噪声分布正确。

## 使用工作流

### 保存工作流

点击菜单中的 **Save** 按钮，将你的工作流导出为 JSON 文件。其中包含：

- 所有节点及其参数
- 节点之间的所有连接
- 当前的提示词文本

### 加载工作流

将工作流 JSON 文件拖到画布上，或使用菜单中的 **Load**。你默认看到的 Z-Image Turbo 工作流就是从已保存的工作流文件加载的。

### 分享工作流

工作流是自包含的：把 JSON 文件分享给同事，他们就能完整复现你的设置。这使得 ComfyUI 非常适合协作实验。

## 后续步骤

- **探索 LoRA 节点**：无需重新训练即可应用风格或主体适配器
- **添加负向提示词**：将第二个 CLIP Text Encode 节点连接到 KSampler 的 **negative** 条件输入，引导模型避开模糊、伪影或水印等不想要的特征
- **构建自定义工作流**：串联多次生成、添加放大处理，或创建图像变体
- **浏览社区工作流**：[ComfyUI 示例](https://github.com/comfyanonymous/ComfyUI_examples)提供了许多现成可用的工作流

ComfyUI 的优势在于实验：尝试以不同方式连接节点、调整参数，并观察每项更改对输出的影响。这种动手探索有助于你建立对扩散模型工作原理的直观认识。

如需了解更多信息，请查阅 [ComfyUI 文档](https://docs.comfy.org/)。