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

# 使用 RCCL 将两台 Ryzen™ AI Halo 组成集群

## 概述

你的 Ryzen™ AI Halo 已经能够在本地运行大语言模型。集群则更进一步，通过本地网络将多台系统的 GPU 内存组合起来，让你能够使用更大的模型，获得更强的推理能力、更好的代码生成效果和更深入的多语言理解，而这一切完全在你自己的硬件上完成。

本 playbook 将教你如何使用 RCCL (ROCm Communication Collectives Library) 配合 vLLM 将两台 Ryzen AI Halo 系统组成集群，并借助 ROCm 加速在两台机器上运行 Qwen3.5-397B 这一 397B 参数的模型。

## 你将学到什么

- 如何在 Ryzen AI Halo 系统上扩展 VRAM 分配
- 启动支持 ROCm 的 vLLM
- 配置 RCCL，以在两台 Ryzen AI Halo 系统之间进行多节点张量并行推理
- 在两台联网的 Ryzen AI Halo 系统上运行 397B 参数的模型

## 前提条件

### 硬件

本 playbook 需要两台 Ryzen AI Halo 设备和一台以太网交换机，采用星型拓扑连接，每台设备都直接连接到交换机。

| 组件 | 数量 | 说明 |
|-----------|----------|-------------|
| Ryzen AI Halo | 2 | 组成集群的计算节点 |
| 10Gbps 以太网交换机 | 1 | 用于实现多节点 Ryzen AI Halo 通信的中心交换机（至少 2 个端口） |
| 以太网线缆 | 2 | 将每台 Halo 设备连接到交换机（建议使用 Cat 7 或更高规格） |

> **注意**：连接两台 Ryzen AI Halo 设备需要占用两个以太网交换机端口。如果你从单独的客户端机器（而不是其中一台 Halo 设备）访问模型，则还需要第三个端口。

### 软件
<!-- @os:linux -->
```bash
sudo apt install curl
```
<!-- @os:end -->

## 物理硬件设置

> **注意**：请在 Machine 1 和 Machine 2 上都完成此步骤。

使用 Cat 7（或更高规格）线缆将每台 Ryzen AI Halo 设备连接到以太网交换机。这将建立用于节点间高速通信的 10Gbps 链路。

### 1. 确定网络接口

在每台机器上，找到其网络接口的名称并记录下来（在后续说明中将称之为 `IFNAME`）。运行：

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

> **注意**：请将 `<IFNAME>` 替换为 [1. 确定网络接口](#1-determine-network-interfaces) 中输出的接口名称

你应该会看到速度为 `10000Mb/s`：

```bash
	Speed: 10000Mb/s
```

> **注意**：如果速度低于 `10000Mb/s` 或链路无法建立，请检查线缆连接，并确认交换机端口已设置为 10Gbps。某些交换机需要禁用自动协商并手动设置链路速度；请参阅你的交换机文档。

## 扩展 VRAM 分配

> **注意**：请在 **Machine 1 和 Machine 2 上都**完成此步骤。

在集群上运行大型模型需要分配大量 GPU 内存，
因此此步骤在这里是必需的（而非可选）。请按照下方的内存配置
进行操作，并将每台机器上的分配设置为至少 **96 GB**（Linux：
`amd-ttm --set 120`）。

<!-- @require:memory-config -->

## vLLM 容器初始化

> **注意**：请在 Machine 1 和 Machine 2 上都完成此步骤。

你的 Ryzen AI Halo 出厂时已将 vLLM 打包在预构建的容器镜像中，你可以使用 Podman 这一免费开源的容器工具来运行它。

### 1. 创建模型下载目录

当你在本 playbook 中部署 Qwen3.5-397B 模型时，vLLM 会自动将模型权重下载到你的系统中。为确保可以从容器内部访问这些权重，请先创建一个可供容器挂载的 models 目录：

```bash
mkdir -p ~/.local/share/vLLM/models
```

### 2. 启动 vLLM 容器

下面的命令会启动容器并让你进入交互式 shell。它会挂载你刚刚创建的 models 目录，并将你的 `IFNAME` 传递给 `NCCL_SOCKET_IFNAME` 和 `GLOO_SOCKET_IFNAME`，以告知 RCCL（vLLM 用于在集群中协调 GPU 的库）使用哪个接口。

使用以下命令启动容器：

```bash
sudo podman run -it --name vllm_cluster --replace --pull missing --network=host --device /dev/kfd --device /dev/dri -v ~/.local/share/vLLM/models:/opt/vLLM/models --env HF_HOME=/opt/vLLM/models --entrypoint="bin/bash" --shm-size=64g --pids-limit=-1 -e NCCL_SOCKET_IFNAME=<IFNAME> -e GLOO_SOCKET_IFNAME=<IFNAME> oci-registry.ryai.dev/ryai-vllm:latest
```

> **注意**：请将 `<IFNAME>` 替换为 [1. 确定网络接口](#1-determine-network-interfaces) 中输出的接口名称

## 在集群上运行模型

vLLM 使用 Ray 来编排集群，并使用 RCCL 来处理跨节点的 GPU 到 GPU 通信。其中一台机器充当**头节点**（Machine 1），负责协调推理。另一台机器作为**工作节点**（Machine 2）加入，贡献其 GPU 内存和算力。

> **注意**：Ray 是 vLLM 的可选依赖项，仅在预配置的 Podman 容器内可用。 

启动时，vLLM 会使用张量并行将模型分片到两个节点上。加载完成后，推理过程就如同在单个加速器上运行一样。

#### 防止 Ray OOM 错误

默认情况下，Ray 会监控每个节点上的主机内存，并在内存使用率超过 95% 时终止占用内存最多的进程。在你的 Ryzen™ AI Halo 上，GPU 和主机共享同一个内存池，因此加载模型可能会触发 `ray.exceptions.OutOfMemoryError` 并终止工作进程。

为防止出现这种情况，我们将在启动和加入集群之前，在每台机器上导出 `RAY_memory_monitor_refresh_ms=0`。 

### 步骤 1：启动 Ray 头节点（Machine 1）

在 Machine 1 上，启动 Ray 头节点以初始化集群：

```bash
export RAY_memory_monitor_refresh_ms=0
ray start --head --port=6379 --node-ip-address=<MACHINE_1_IP> --num-gpus=1
```

> **查找 `<MACHINE_1_IP>`**：在 Machine 1 上，运行 `hostname -I | awk '{print $1}'` 以查找其本地 IP 地址。

### 步骤 2：加入集群（Machine 2）

在 Machine 2 上，连接到头节点以组成集群：

```bash
export RAY_memory_monitor_refresh_ms=0
ray start --address=<MACHINE_1_IP>:6379 --node-ip-address=<MACHINE_2_IP> --num-gpus=1
```

> **查找 `<MACHINE_2_IP>`**：在 Machine 2 上，运行 `hostname -I | awk '{print $1}'` 以查找其本地 IP 地址。

### 步骤 3：部署模型（Machine 1）

在 Machine 1 上，启动 vLLM 服务器。这将自动下载模型并开始在两个节点上提供服务：

```bash
vllm serve Qwen/Qwen3.5-397B-A17B-GPTQ-Int4 \
  --port 7000 \
  --host 0.0.0.0 \
  --max-model-len 32768 \
  --gpu-memory-utilization 0.9 \
  --dtype float16 \
  --tensor-parallel-size 2 \
  --distributed-executor-backend ray \
  --enforce-eager \
  --language-model-only \
  --reasoning-parser qwen3
```

#### 参数参考

| 参数 | 用途 |
|------|---------|
| `--port` | 提供 HTTP API 服务的端口 |
| `--host` | 服务器绑定的 IP 地址（`0.0.0.0` 表示所有网络接口） |
| `--max-model-len` | 最大上下文长度（以 token 为单位） |
| `--gpu-memory-utilization` | 要分配的 GPU 内存比例（0.0–1.0） |
| `--dtype` | 模型权重的数据类型 |
| `--tensor-parallel-size` | 用于分片模型的 GPU 数量（设置为集群中的 GPU 总数） |
| `--distributed-executor-backend` | 多节点执行的后端（集群部署使用 `ray`） |
| `--enforce-eager` | 禁用 CUDA 图编译以提高兼容性 |
| `--language-model-only` | 跳过加载辅助模型组件（例如视觉编码器） |
| `--reasoning-parser` | 为模型启用结构化推理输出解析 |

有关完整的参数用法，请参阅 [vLLM 文档](https://docs.vllm.ai/en/latest/configuration/engine_args/)。

## 访问模型

vLLM 提供与 OpenAI 兼容的 API，因此你可以将任何兼容的客户端或界面连接到你的集群。一个常用的选择是 [Open WebUI](https://github.com/open-webui/open-webui)，它提供基于浏览器的聊天界面。

要将 Open WebUI 连接到你的 vLLM 端点：

1. 打开 **设置** > **管理员面板** > **连接**
2. 点击 **管理 OpenAI API 连接** 上的 **+**
3. 将 **连接类型** 设置为 **外部**
4. 将 **URL** 设置为 `http://<MACHINE_1_IP>:7000/v1`
5. 在 **认证** 下，从下拉菜单中选择 **无**
6. 将 **模型 ID** 留空，以自动发现该端点上的所有模型

> **查找 `<MACHINE_1_IP>`**：在机器 1 上运行 `hostname -I | awk '{print $1}'` 以查找其本地 IP 地址。如果是从机器 1 本机访问 Open WebUI，你可以使用 `http://localhost:7000/v1`。

![用于 vLLM 端点的 Open WebUI 连接设置](assets/openwebui-connection.png)

连接成功后，在 Open WebUI 的模型下拉菜单中选择该模型即可开始聊天。现在，模型正在你的两个 Ryzen AI Halo 节点上运行：

![在 Open WebUI 中与 Qwen3.5-397B 聊天](assets/openwebui-chat.png)

## 后续步骤

- **探索其他模型**：在 [Hugging Face](https://huggingface.co/models?&sort=trending) 上发现适合你集群 GPU 内存总量的新模型
- **扩展到四个节点**：再添加两台 Ryzen AI Halo 系统作为额外的 Ray 工作节点，将模型分片到更多 GPU 上。这需要一台至少有四个端口的以太网交换机，每个节点占用一个端口。在每个新增的工作节点上按照[步骤 2：加入集群](#step-2-join-the-cluster-machine-2)操作，并相应增大 `--tensor-parallel-size`
- **尝试其他并行策略**：vLLM 支持适用于混合专家模型的[专家并行](https://docs.vllm.ai/en/latest/serving/expert_parallel_deployment/)，以及可实现更高吞吐量的[数据并行](https://docs.vllm.ai/en/latest/serving/data_parallel_deployment/)。尝试使用 `--enable-expert-parallel` 和 `--data-parallel-size`，为你的工作负载找到最佳配置