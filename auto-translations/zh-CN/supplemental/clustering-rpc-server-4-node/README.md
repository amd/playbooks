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

# 使用 RPC 将四台 Ryzen™ AI Halo 组成集群

## 概述

你的 Ryzen™ AI Halo 已经能够在本地运行大型语言模型。集群则更进一步，通过本地网络将多台系统的 GPU 内存合并起来，让你能够使用更大的模型，获得更强的推理能力、更好的代码生成和更深入的多语言理解，而这一切完全在你自己的硬件上运行。

本手册将教你如何使用 llama.cpp 的 RPC 引擎将四台 Ryzen AI Halo 系统组成集群，并借助 AMD ROCm™ 加速，在全部四台机器上运行大型混合专家模型 Kimi K2.6。

## 你将学到什么

- 如何在 Ryzen AI Halo 系统上扩展 VRAM 分配
- 安装支持 ROCm 和 RPC 的 llama.cpp
- 配置 RPC 工作节点并在四个节点上启动分布式推理
- 在四台联网的 Ryzen AI Halo 系统上运行 1T 参数模型

## 设置内存配置

> **注意**：请在**全部四台机器（机器 1 至机器 4）** 上完成此步骤。

在集群上运行 1T 参数模型需要分配大量 GPU 内存，
因此这一步在此处是必需的（而非可选）。请按照下方的内存
配置进行操作，并将每台机器上的分配量设置为至少
**96 GB**（Windows：Adrenalin 中的 AMD Variable Graphics Memory；Linux：`amd-ttm --set 120`）。

<!-- @device:halo_box -->
<!-- @os:windows -->
> **运行接近或超过 128 GB 的模型**：在运行 Windows 的 AMD Ryzen™ AI Max 400 系列（Gorgon Halo）系统上，内存占用接近或超过 128 GB 的模型需要额外配置才能无错误运行。加载模型之前，请先按照 [AMD Ryzen AI Max PRO 400 系列 Windows 操作系统指南](https://docs.amd.com/v/u/en-US/73342_1.00_AMD_Ryzen_AI_Max_PRO_400_Series_Windows_OS_Guidelines) 进行操作。
<!-- @os:end -->
<!-- @device:end -->

<!-- @require:memory-config -->

<!-- @device:halo_box -->
## 检查软件更新

<!-- @require:software-update -->
<!-- @device:end -->
## 前提条件

### 硬件

本手册需要四台 Ryzen AI Halo 设备和一台以太网交换机，以星型拓扑连接，每台设备都通过网线直接连接到交换机。

| 组件 | 数量 | 说明 |
|-----------|----------|-------------|
| Ryzen AI Halo | 4 | 组成集群的计算节点 |
| 10Gbps 以太网交换机 | 1 | 用于实现多节点 Ryzen AI Halo 通信的中心交换机（至少 4 个端口） |
| 以太网线 | 4 | 将每台 Halo 设备连接到交换机（建议使用 Cat 7 或更高规格） |

> **注意**：连接四台 Ryzen AI Halo 设备需要四个以太网交换机端口。如果你从单独的客户端机器而不是其中一台 Halo 设备访问模型，则还需要第五个端口。

### 软件
<!-- @os:windows -->
<!-- @device:halo,stx,krk,rx7900xt,rx9070xt -->
<!-- @require:driver -->
<!-- @device:end -->
请安装：
- [Git](https://git-scm.com/downloads/win)
- [Python](https://www.python.org/downloads/)
- [Visual Studio Build Tools](https://aka.ms/vs/17/release/vs_community.exe)，并选择**使用 C++ 的桌面开发**工作负载
- [AMD HIP SDK](https://www.amd.com/en/developer/resources/rocm-hub/hip-sdk.html)
<!-- @os:end -->

<!-- @os:linux -->
```bash
sudo apt install git cmake python3 python3-pip
```
<!-- @os:end -->

## 物理硬件设置

> **注意**：请在全部四台机器（机器 1 至机器 4）上完成此步骤。

使用 Cat 7（或更高规格）网线将每台 Ryzen AI Halo 设备连接到以太网交换机。这样即可建立用于节点间高速通信的 10Gbps 链路。
<!-- @os:linux -->
### 1. 确定网络接口

在每台机器上，找出其网络接口的名称并记下来（下文将称之为 `IFNAME`）。运行：

```bash
ip route get 1.1.1.1 | grep -oP 'dev \K\S+'
```

这会直接输出接口名称，例如：

```bash
enp191s0
```

### 2. 验证网络链路速度

通过检查接口的速度，确认链路已激活并以全速运行：

```bash
sudo ethtool <IFNAME> | grep Speed
```

> **注意**：将 `<IFNAME>` 替换为 [1. 确定网络接口](#1-determine-network-interfaces) 中输出的接口名称

你应该会看到速度为 `10000Mb/s`：

```bash
	Speed: 10000Mb/s
```

> **注意**：如果速度低于 `10000Mb/s` 或链路无法建立，请检查网线连接，并确认交换机端口已设置为 10Gbps。某些交换机需要禁用自动协商并手动设置链路速度；请参阅你的交换机文档。

<!-- @os:end -->

<!-- @os:windows -->
### 验证网络链路速度

在每台机器上，检查网络接口的链路速度：

```powershell
Get-NetAdapter | Select-Object Name, Status, LinkSpeed
```

你的以太网接口应处于 `Up` 状态，并以 `10 Gbps` 运行：

```powershell
Name      Status  LinkSpeed
----      ------  ---------
Ethernet  Up      10 Gbps
```

> **注意**：如果速度低于 `10 Gbps` 或链路无法建立，请检查网线连接，并确认交换机端口已设置为 10Gbps。某些交换机需要禁用自动协商并手动设置链路速度；请参阅你的交换机文档。

<!-- @os:end -->

## 安装 llama.cpp

> **注意**：请在全部四台机器（机器 1 至机器 4）上完成此步骤。

有两种安装方式可选：

- [选项 1：Lemonade SDK（推荐）](#option-1-lemonade-sdk-recommended) - 预构建二进制文件，设置最快
- [选项 2：手动源码构建](#option-2-manual-source-build) - 从源码构建，可完全控制构建标志

### 选项 1：Lemonade SDK（推荐）

Lemonade SDK 提供采用 AMD ROCm 7 加速的 llama.cpp 每夜构建版本，面向 gfx1151（Strix Halo / Ryzen AI Max+ 395）等 GPU 以及其他较新的 Radeon 架构。

<!-- @os:windows -->
#### 步骤 1：下载预构建二进制文件

前往最新发布页面，下载与你的平台和 GPU 目标匹配的压缩包：

[https://github.com/lemonade-sdk/llamacpp-rocm/releases/latest/](https://github.com/lemonade-sdk/llamacpp-rocm/releases/latest/)

下载名为 `llama-bxxxx-windows-rocm-gfx1151-x64.zip` 的文件（其中 `xxxx` 为构建号）。

#### 步骤 2：解压二进制文件

解压下载的压缩包：

```bash
llama-bxxxx-windows-rocm-gfx1151-x64.zip
```

此目录现在包含启用了 ROCm 的 `llama-cli.exe`、`llama-server.exe` 和 `ggml-rpc-server.exe` 构建版本，它们已针对你的 Ryzen AI Halo 系统预编译。

#### 步骤 3：验证 GPU 检测

```bash
.\llama-cli.exe --list-devices
```

预期输出：

```bash
ggml_cuda_init: found 1 ROCm devices:
  Device 0: AMD Radeon(TM) Graphics, gfx1151 (0x1151), VMM: no, Wave Size: 32
Available devices:
  ROCm0: AMD Radeon(TM) Graphics (110511 MiB, 110357 MiB free)
```
<!-- @os:end -->

<!-- @os:linux -->
#### 步骤 1：下载预构建的二进制文件

前往最新的发布页面，下载与你的平台和 GPU 目标相匹配的压缩包：

[https://github.com/lemonade-sdk/llamacpp-rocm/releases/latest/](https://github.com/lemonade-sdk/llamacpp-rocm/releases/latest/)

下载名为 `llama-bxxxx-ubuntu-rocm-gfx1151-x64.zip` 的文件（其中 `xxxx` 为构建编号）。

#### 步骤 2：解压并准备二进制文件

```bash
unzip llama-bxxxx-ubuntu-rocm-gfx1151-x64.zip
cd llama-bxxxx-ubuntu-rocm-gfx1151-x64
chmod +x llama-cli llama-server rpc-server
```

该目录现在包含启用了 ROCm 的 `llama-cli`、`llama-server` 和 `rpc-server` 构建版本，它们已针对你的 Ryzen AI Halo 系统预编译。

#### 步骤 3：验证 GPU 检测

```bash
./llama-cli --list-devices
```

预期输出：

```bash
ggml_cuda_init: found 1 ROCm devices:
  Device 0: AMD Radeon Graphics, gfx1151 (0x1151), VMM: no, Wave Size: 32
Available devices:
ggml_backend_cuda_get_available_uma_memory: final available_memory_kb: 127697544
  ROCm0: AMD Radeon Graphics (120000 MiB, 124704 MiB free)
```
<!-- @os:end -->
在每个节点上准备好 llama.cpp 后，继续前往[下载模型](#downloading-the-model)。

### 选项 2：手动从源码构建

<!-- @os:windows -->
#### 步骤 1：构建 llama.cpp

打开 **x64 Native Tools Command Prompt**（随 Visual Studio Build Tools 一同安装）并克隆仓库：

```cmd
git clone https://github.com/ggml-org/llama.cpp
cd llama.cpp
```

将 HIP 添加到你的路径中，并在构建时启用 ROCm 和 RPC 支持：

```cmd
set PATH=%HIP_PATH%\bin;%PATH%
cmake -S . -B rocm -G Ninja -DGGML_HIP=ON -DGGML_RPC=ON -DGPU_TARGETS=gfx1151 -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ -DCMAKE_BUILD_TYPE=Release
cmake --build rocm --config Release
```

| 构建标志 | 用途 |
|-----------|---------|
| `-DGGML_HIP=ON` | 启用 ROCm/HIP 软件栈 |
| `-DGGML_RPC=ON` | 启用 RPC 以进行分布式推理 |
| `-DGPU_TARGETS=gfx1151` | 以 Ryzen AI Halo GPU (Radeon 8060s) 为目标 |
| `-G Ninja` | 使用 Ninja 构建系统 |

#### 步骤 2：验证 GPU 检测

```cmd
cd rocm\bin
.\llama-cli.exe --list-devices
```

预期输出：

```bash
ggml_cuda_init: found 1 ROCm devices:
  Device 0: AMD Radeon(TM) Graphics, gfx1151 (0x1151), VMM: no, Wave Size: 32
Available devices:
  ROCm0: AMD Radeon(TM) Graphics (110511 MiB, 110357 MiB free)
```

#### 步骤 3：将 HIP 添加到你的用户路径

上面的构建步骤仅为当前会话设置了 `%HIP_PATH%\bin`。要让 HIP 库在任何终端（而不仅仅是 x64 Native Tools Command Prompt）中都可用，请将其永久添加到你的用户 `PATH` 中：

```cmd
powershell -Command "[System.Environment]::SetEnvironmentVariable('Path', [System.Environment]::GetEnvironmentVariable('Path', 'User') + ';%HIP_PATH%\bin', 'User')"
```

在每个节点上准备好 llama.cpp 后，继续前往[下载模型](#downloading-the-model)。
<!-- @os:end -->

<!-- @os:linux -->
#### 步骤 1：构建 llama.cpp

克隆仓库：

```bash
git clone https://github.com/ggml-org/llama.cpp
cd llama.cpp
```

在构建时启用 ROCm 和 RPC 支持：

```bash
cmake -B rocm -DGGML_HIP=ON -DGGML_RPC=ON -DAMDGPU_TARGETS="gfx1151"
cmake --build rocm --config Release -j$(nproc)
```

| 构建标志 | 用途 |
|-----------|---------|
| `-DGGML_HIP=ON` | 启用 ROCm 软件栈 |
| `-DGGML_RPC=ON` | 启用 RPC 以进行分布式推理 |
| `-DAMDGPU_TARGETS="gfx1151"` | 以 Ryzen AI Halo GPU (Radeon 8060s) 为目标 |

如需了解更多构建选项，请参阅 [llama.cpp 构建文档](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md)。

#### 步骤 2：验证 GPU 检测

```bash
cd rocm/bin
./llama-cli --list-devices
```

预期输出：

```bash
ggml_cuda_init: found 1 ROCm devices:
  Device 0: AMD Radeon Graphics, gfx1151 (0x1151), VMM: no, Wave Size: 32
Available devices:
ggml_backend_cuda_get_available_uma_memory: final available_memory_kb: 127697544
  ROCm0: AMD Radeon Graphics (120000 MiB, 124704 MiB free)
```

在每个节点上准备好 llama.cpp 后，继续前往[下载模型](#downloading-the-model)。
<!-- @os:end -->

## 下载模型

本操作手册使用 [Kimi K2.6](https://huggingface.co/moonshotai/Kimi-K2.6)，采用来自 [Unsloth](https://huggingface.co/unsloth/Kimi-K2.6-GGUF/tree/main/UD-Q2_K_XL) 的 `UD-Q2_K_XL` 量化版本。该量化版本可以容纳在四个 Ryzen AI Halo 节点的合计 GPU 内存中。

使用 Hugging Face CLI 下载 GGUF 文件：
<!-- @os:linux -->
```bash
pip install huggingface-hub
hf download unsloth/Kimi-K2.6-GGUF --include "UD-Q2_K_XL/*" --local-dir Kimi-K2.6-GGUF
```
<!-- @os:end -->

<!-- @os:windows -->
```cmd
python -m pip install -U huggingface-hub

$hfScripts = python -c "import sysconfig; print(sysconfig.get_path('scripts'))"
$env:Path = "$hfScripts;$env:Path"

hf download unsloth/Kimi-K2.6-GGUF --include "UD-Q2_K_XL/*" --local-dir Kimi-K2.6-GGUF
```
<!-- @os:end -->

> **注意**：模型下载必须在机器 1（控制器）上完成。RPC 工作节点（机器 2、3 和 4）不需要模型文件的本地副本。

## 在集群上启动模型

llama.cpp RPC（远程过程调用）引擎允许单个 llama.cpp 实例通过网络将模型层卸载到远程工作节点。其中一台机器充当**控制器**（机器 1），负责分词、调度和编排。另外三台机器（机器 2、3 和 4）各自运行一个轻量级的 **RPC 服务器**，将其 GPU 内存和算力提供给控制器使用。

在加载时，llama.cpp 会将模型分片到全部四个节点上。加载完成后，推理过程就如同在单个加速器上运行一样。RPC 会在后台处理张量传输和同步。

### 步骤 1：启动 RPC 服务器（机器 2、3 和 4）

在机器 2、3 和 4 上分别启动 RPC 服务器，将其 GPU 资源提供给控制器使用：
<!-- @os:linux -->
```bash
./ggml-rpc-server -p 50053 -c --host <RPC_WORKER_N_IP>
```

> **查找 `<RPC_WORKER_N_IP>`**：在机器 2、3 和 4 上分别运行 `hostname -I | awk '{print $1}'`，以查找其本地 IP 地址。
<!-- @os:end -->

<!-- @os:windows -->
```powershell
.\ggml-rpc-server.exe -p 50053 -c --host <RPC_WORKER_N_IP>
```

> **查找 `<RPC_WORKER_N_IP>`**：在机器 2、3 和 4 上分别在终端 (Powershell) 中运行 `ipconfig | findstr /C:"IPv4"`，以查找其本地 IP 地址。
<!-- @os:end -->

| 标志 | 用途 |
|------|---------|
| `-p` | RPC 服务器对外广播所使用的端口 |
| `-c` | 为大型张量启用本地缓存，避免在模型加载期间重复进行网络传输 |
| `--host` | RPC 服务器要绑定的 IP 地址（每个工作节点自己的集群 IP） |

如需了解更多选项，请参阅 [llama.cpp RPC 文档](https://github.com/ggml-org/llama.cpp/blob/master/tools/rpc/README.md)。

### 步骤 2：启动模型（机器 1）

在机器 2、3 和 4 上的 RPC 服务器运行之后，使用 `llama-cli` 或 `llama-server` 从机器 1 启动推理。

#### llama-cli

`llama-cli` 提供了一个基于终端的界面，用于直接与模型交互。它非常适合基准测试、调试和底层实验。

<!-- @os:linux -->
```bash
./llama-cli \
  -m /path/to/Kimi-K2.6-GGUF/UD-Q2_K_XL/Kimi-K2.6-UD-Q2_K_XL-00001-of-00008.gguf \
  -c 32768 \
  -fa on \
  -ngl 999 \
  -lm none \
  -b 4096 \
  -ub 4096 \
  --rpc <RPC_WORKER_2_IP>:50053,<RPC_WORKER_3_IP>:50053,<RPC_WORKER_4_IP>:50053
```

> **注意**：将 `<RPC_WORKER_2_IP>`、`<RPC_WORKER_3_IP>`、`<RPC_WORKER_4_IP>` 替换为[步骤 1：启动 RPC 服务器](#step-1-start-the-rpc-servers-machines-2-3-and-4)中机器 2、3 和 4 的 IP 地址。
<!-- @os:end -->

<!-- @os:windows -->
> **注意**：请在终端 (Powershell) 中运行此命令。

```powershell
.\llama-cli.exe `
  -m C:\path\to\Kimi-K2.6-GGUF\UD-Q2_K_XL\Kimi-K2.6-UD-Q2_K_XL-00001-of-00008.gguf `
  -c 32768 `
  -fa on `
  -ngl 999 `
  -lm none `
  -b 4096 `
  -ub 4096 `
  --rpc <RPC_WORKER_2_IP>:50053,<RPC_WORKER_3_IP>:50053,<RPC_WORKER_4_IP>:50053
```

> **注意**：将 `<RPC_WORKER_2_IP>`、`<RPC_WORKER_3_IP>`、`<RPC_WORKER_4_IP>` 替换为[步骤 1：启动 RPC 服务器](#step-1-start-the-rpc-servers-machines-2-3-and-4)中机器 2、3 和 4 的 IP 地址。

<!-- @os:end -->

运行后，`llama-cli` 会显示模型加载进度，并进入交互式提示词界面，你可以在其中直接与模型对话：

![llama-cli 在四个节点上运行 Kimi K2.6](assets/llama-cli-example.png)

#### llama-server

`llama-server` 通过一个常驻的服务器进程提供相同的推理引擎，并集成了 web UI 和兼容 OpenAI 的 HTTP API。对于长时间运行的部署、多用户访问以及与外部工具的集成，这是首选接口。

<!-- @os:linux -->
```bash
./llama-server \
  -m /path/to/Kimi-K2.6-GGUF/UD-Q2_K_XL/Kimi-K2.6-UD-Q2_K_XL-00001-of-00008.gguf \
  -c 32768 \
  -fa on \
  -ngl 999 \
  -lm none \
  -b 4096 \
  -ub 4096 \
  --host <HOST_IP> \
  --port 8081 \
  --api-key <API_KEY> \
  --rpc <RPC_WORKER_2_IP>:50053,<RPC_WORKER_3_IP>:50053,<RPC_WORKER_4_IP>:50053
```

> **注意**：请替换上述命令中的占位符：
>
> - `<HOST_IP>`：在机器 1 上运行 `hostname -I | awk '{print $1}'` 以查找其 IP 地址
> - `<RPC_WORKER_2_IP>`、`<RPC_WORKER_3_IP>`、`<RPC_WORKER_4_IP>`：替换为[步骤 1：启动 RPC 服务器](#step-1-start-the-rpc-servers-machines-2-3-and-4)中机器 2、3 和 4 的 IP 地址
> - `<API_KEY>`：你自行选择的密钥（例如 `Secret1234`）。客户端必须发送此密钥才能使用 API，因此请妥善保密
<!-- @os:end -->

<!-- @os:windows -->
> **注意**：请在终端 (Powershell) 中运行此命令。

```powershell
.\llama-server.exe `
  -m C:\path\to\Kimi-K2.6-GGUF\UD-Q2_K_XL\Kimi-K2.6-UD-Q2_K_XL-00001-of-00008.gguf `
  -c 32768 `
  -fa on `
  -ngl 999 `
  -lm none `
  -b 4096 `
  -ub 4096 `
  --host <HOST_IP> `
  --port 8081 `
  --api-key <API_KEY> `
  --rpc <RPC_WORKER_2_IP>:50053,<RPC_WORKER_3_IP>:50053,<RPC_WORKER_4_IP>:50053
```

> **注意**：请替换上述命令中的占位符：
>
> - `<HOST_IP>`：在机器 1 的终端 (Powershell) 中运行 `ipconfig | findstr /C:"IPv4"` 以查找其 IP 地址
> - `<RPC_WORKER_2_IP>`、`<RPC_WORKER_3_IP>`、`<RPC_WORKER_4_IP>`：替换为[步骤 1：启动 RPC 服务器](#step-1-start-the-rpc-servers-machines-2-3-and-4)中机器 2、3 和 4 的 IP 地址
> - `<API_KEY>`：你自行选择的密钥（例如 `Secret1234`）。客户端必须发送此密钥才能使用 API，因此请妥善保密
<!-- @os:end -->

启动后，在浏览器中打开 `http://<HOST_IP>:8081` 即可访问内置的 web UI，并在出现提示时在 web UI 设置中输入你的 API 密钥。这将提供一个基于浏览器的聊天界面，用于与模型交互：

![在四个节点上运行 Kimi K2.6 的 llama-server web UI](assets/llama-server-example.png)

#### 参数参考

| 标志 | 用途 |
|------|---------|
| `-m` | GGUF 模型文件的路径（使用第一个分片 `00001-of-00008`） |
| `-c` | 上下文大小（以 token 为单位）。值越大，占用的内存越多 |
| `-fa on` | 启用 rocWMMA Flash Attention，以提升在 AMD GPU 上的性能 |
| `-ngl 999` | 将所有模型层卸载到 GPU |
| `-lm none` | 将模型加载模式设置为 `none`，禁用内存映射，以便在模型大小超出系统 RAM 但可装入 VRAM 时缩短加载时间 |
| `-b` | 逻辑批大小（以 token 为单位）。设置为 4096 可在各节点间平衡吞吐量和内存占用 |
| `-ub` | 用于提示词处理的物理（微）批大小。与 `-b` 保持一致可避免不必要的分块开销 |
| `--host` | `llama-server` 要绑定的 IP（机器 1 的集群 IP）（仅限 `llama-server`） |
| `--port` | 提供 HTTP API 服务的端口（仅限 `llama-server`） |
| `--api-key` | 客户端访问 API 时必须提供的密钥（仅限 `llama-server`） |
| `--rpc` | 以逗号分隔的 RPC 工作节点端点列表（`IP:port`） |

有关完整的参数用法，请参阅 [llama-cli 文档](https://github.com/ggml-org/llama.cpp/blob/master/tools/main/README.md)和 [llama-server 文档](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)。

## 后续步骤

- **连接第三方应用程序**：`llama-server` 提供兼容 OpenAI 的 API。将任何兼容 OpenAI 的应用程序（例如 Open WebUI）指向 `http://<HOST_IP>:8081/v1`，并使用你在 `--api-key` 中设置的 API 密钥，即可连接到你的集群
- **探索其他模型**：在 [Hugging Face](https://huggingface.co/models?search=gguf) 上浏览量化的 GGUF，查找能够装入集群合计 GPU 内存的模型
- **扩展到四个节点以上**：添加更多 Ryzen AI Halo 系统作为额外的 RPC 工作节点，以运行超过 1 万亿参数规模的模型。以逗号分隔列表的形式将额外的端点传递给 `--rpc`（例如 `--rpc <RPC_WORKER_2_IP>:50053,<RPC_WORKER_3_IP>:50053,<RPC_WORKER_4_IP>:50053,<RPC_WORKER_5_IP>:50053`）