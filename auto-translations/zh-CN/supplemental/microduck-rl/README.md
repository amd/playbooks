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

本教程讲解如何在 AMD ROCm™ 软件上使用近端策略优化（PPO）为 [MicroDuck](https://github.com/pollen-robotics/microduck) 机器人训练全向速度跟踪能力。你将在仿真环境中训练一个行走策略，观察它的动作，并将这个早期策略与一个经过更长时间训练的参考检查点进行比较。

本教程不要求你具备强化学习或机器人学背景。相关概念会先在[背景知识](#background-knowledge)中说明，之后再结合 MicroDuck 任务进行讲解。

如何赋予 MicroDuck 一个期望的速度和方向,并让它自行决定每一时刻 14 个关节应该如何运动？例如,给定“前进 0.3 m/s,向左 0.1 m/s,同时逆时针转向”这样的指令,它应当:

- 尽可能准确地跟踪前后、左右以及偏航（yaw）指令。
- 保持直立，尽量减少摔倒和打滑的情况。
- 产生连续、自然的步态，不出现频繁的自碰撞或关节极限触碰。
- 在传感器噪声、执行延迟、质量变化和外部推力的干扰下依然能够持续行走。

手动编写能够覆盖 14 个关节所有速度组合的控制规则非常困难。强化学习让机器人能够在仿真中尝试各种动作,根据奖励评判结果,并逐步学习出一个从观测到动作的控制策略。

下方片段展示的是一个已充分训练的策略:机器人保持直立,并以连续的步态跟踪其指定速度。你将在[阶段 2](#phase-2-the-pretrained-reference-demo)中渲染出类似的策略效果。

![动画预览：一个经过充分训练的 MicroDuck 保持直立行走，步态稳定](assets/preview.gif)

[下载更高画质的预览视频。](https://raw.githubusercontent.com/rocPAI-Forge/microduck_rl_tutorial/0e515b775273f96af4b45b5eed0db886880d6ccc/notebooks/assets/_phase2.mp4)

## 你将学到什么

- MDP 如何映射到一个 14 关节行走任务：状态、动作、奖励和回合（episode）
- 为什么 PPO 适合连续关节控制以及大量并行仿真场景
- 奖励项、领域随机化和课程学习如何改变机器人的学习结果
- 如何在 ROCm 上从零开始训练一个 MicroDuck 策略，并解读奖励、回合长度和回放视频
- 如何在不混淆指标的前提下，区分一次简短的学生训练与一个规模更大的参考检查点

## 前置条件

### 硬件

请在 Linux 系统上使用以下任一 AMD GPU 运行本教程。

| 教程设备 | 产品 | 架构 |
|---|---|---|
| `r9700` | AMD Radeon™ 9000 系列显卡（AI Pro R9700） | `gfx1201` |
| `rx9070xt` | AMD Radeon™ RX 9070 XT | `gfx1201` |
| `halo` | AMD Ryzen™ AI Max+（Strix Halo） | `gfx1151` |
| `w7900` | AMD Radeon™ PRO W7900 | `gfx1100` |

阶段 1 会同时启动 500 个仿真实例。如果运行过程中出现内存不足的情况，请降低 `algo.num_envs`，并保持相同的任务配置。在开始长时间运行之前，先用冒烟测试确认较小的设置可以正常工作。

### 软件

**ROCm PyTorch 容器。** 本实验在以下镜像中经过验证，该镜像已内置支持 HIP 的 PyTorch 2.10.0：

`rocm/pytorch:rocm7.2.4_ubuntu24.04_py3.12_pytorch_release_2.10.0`

**Docker。** 安装 Docker 并确认它能够识别 GPU。如果该容器已经在运行，可跳过安装步骤。要在不使用 root 权限的情况下使用 Docker：

```bash
sudo usermod -aG docker $USER
newgrp docker
```

确认 Docker 本身已启动：

```bash
docker run hello-world
```

设置脚本随后会检出两个已固定版本的仓库：

| 仓库 | 提交版本 | 提供内容 |
|---|---|---|
| [`microduck_rl_unilab`](https://github.com/rocPAI-Forge/microduck_rl_unilab) | `20fb528fa6c4a9559155b33e5304568668c7b7e2` | 机器人、奖励、任务配置以及 `microduck-train` 命令 |
| [`microduck_rl_tutorial`](https://github.com/rocPAI-Forge/microduck_rl_tutorial) | `0e515b775273f96af4b45b5eed0db886880d6ccc` | 训练封装、环境检查以及 `model_950.pt` |

## 学习路径

请先阅读[背景知识](#background-knowledge)，然后按顺序运行命令。在 GPU 繁忙时，一条较长的训练命令可能会长时间没有任何输出。请等它运行完毕后再执行下一条命令。

| 阶段 | 配置 | 你将完成的操作 |
|---|---|---|
| [环境搭建](#getting-started) | ROCm 容器和实验工作区 | 启动容器、检查 GPU、安装实验环境 |
| [冒烟测试](#smoke-test-4-env--2-iter) | 4 个环境 × 2 次迭代 | 确认技术栈可正常运行，并阅读原始训练日志 |
| [阶段 1](#phase-1-train-from-scratch-500-env--300-iter) | 500 个环境 × 300 次迭代 | 从零开始训练，并渲染一段 10 秒的回放 |
| [阶段 2](#phase-2-the-pretrained-reference-demo) | 提供的参考检查点 | 回放 `model_950.pt` |
| [阶段 3](#phase-3-how-do-you-tell-if-the-policy-got-better) | 比较 | 比较奖励、回合长度、曲线和视频 |

## 背景知识

在开始训练之前，了解这些命令究竟在改变什么会很有帮助。

### 强化学习与 MDP

#### 什么是强化学习？

强化学习（RL）是一种机器学习方法，智能体在环境中采取行动，并利用反馈来改善长期行为。与监督学习不同，这个机器人并不会被告知在每个状态下 14 个关节的正确动作。它只接收奖励，并通过试错来学习更优的动作序列。

![强化学习循环：MuJoCo 向策略发出观测值，策略返回一个动作，环境返回奖励和下一个状态，直到机器人摔倒或回合超时](assets/rl-loop.png)
#### 为什么要在仿真中用强化学习训练机器人？

- 关节之间强耦合。一个动作会持续影响后续状态。
- 目标不止一个。速度、平衡、流畅度、能耗和安全性之间相互权衡。
- 仿真可以并行生成数百万次交互，比在真实硬件上反复试错便宜得多。
- 神经策略可以学习手写难以实现的非线性反馈。

> **注意：** 强化学习并非万能灵药。设计不当的奖励可能被钻空子利用，仿真中的行为未必能迁移到真实硬件上，而且训练过程是随机的。回放、指标、域随机化，以及最终在机器人上的安全检查，都要与训练过程相辅相成。

#### 什么是 MDP？

强化学习通常被表述为马尔可夫决策过程（Markov Decision Process，MDP）。MDP 常写作 `(S, A, P, R, γ)`：

| 符号 | 含义 | MicroDuck 示例 |
|---|---|---|
| `S` 状态 | 世界的真实情况 | 姿态、关节、速度、接触 |
| `A` 动作 | 智能体可以做出的决策 | 14 维关节目标 |
| `P` 转移 | 一个动作如何导向下一个状态 | MuJoCo 动力学、接触、执行器模型 |
| `R` 奖励 | 当前结果有多好 | 跟踪、直立、步态和惩罚项之和 |
| `γ` 折扣因子 | 未来奖励的重视程度 | 越接近 1，表示越看重长期稳定性 |

> **注意：** 给定当前状态和动作，预测下一步并不需要完整历史。真实机器人通常看到的是带噪声、延迟、不完整的观测 `o_t`，因此代码中将状态与观测区分开来。

#### 将 MDP 映射到该任务

- **指令（Command）：** 周期性地采样 `twist = (vx, vy, yaw_rate)`。范围大约为前后 ±0.4 m/s，侧向 ±0.3 m/s，偏航 ±1.0 rad/s。
- **观测（Observation）：** 机体角速度、重力方向、关节位置和速度、上一次动作、速度指令、头部指令以及其他项。actor 使用的是可部署的 61 维观测。
- **动作（Action）：** 策略每 20 ms 输出一次 14 维关节目标。更好的执行器模型（BAM）电压伺服会把它们转化为执行器力矩。
- **频率（Rates）：** 物理仿真以 200 Hz 运行（`sim_dt=0.005 s`），策略以 50 Hz 运行（`ctrl_dt=0.02 s`）。
- **回合（Episode）：** 最长 20 秒，即 1000 个控制步。倾斜超过约 70°、出现 NaN，或超时都会结束该回合。
- **策略（Policy）：** 一个带参数 `θ` 的神经网络 `πθ(a|o)`。训练完成的 `model_*.pt` 存储的是学习到的参数。

### 从常见强化学习算法到 PPO

| 系列 | 示例 | 核心思想 | 典型特点 |
|---|---|---|---|
| 基于价值 | Deep Q-Network（DQN） | 学习动作价值，然后选取最高者 | 经典 DQN 适用于离散动作，而非 14 维连续关节 |
| 策略梯度 | REINFORCE | 直接提高高回报动作的概率 | 简单，但方差高、样本效率低 |
| Actor-Critic | A2C 与 A3C | Actor 选择动作；critic 评估状态与动作 | 同时学习策略与价值；降低策略梯度方差 |
| 同策略 Actor-Critic | **PPO** | 用当前策略刚收集到的数据进行训练，并限制更新幅度 | 稳定，实现成熟，可扩展到大量并行环境 |
| 异策略 Actor-Critic | Soft Actor-Critic（SAC）、Twin Delayed DDPG（TD3） | 复用回放缓冲区中的经验 | 对连续控制而言样本复用率高；在大规模场景下调优成本不同 |

同策略（on-policy）意味着训练主要使用当前策略产生的数据。异策略（off-policy）算法则可以复用由旧策略收集的数据。没有哪种算法对所有任务都是最优的。

#### 为什么 MicroDuck 选择 PPO

MicroDuck 具有 14 维连续动作，而且仿真可以同时运行数百到数千个环境。

1. **适配连续控制。** 策略可以为每个关节输出一个连续分布。
2. **更新更稳定。** PPO 的裁剪机制限制了新策略相对旧策略的变化幅度，因此一次更新不太可能破坏已学到的步态。
3. **并行采样。** 500 或 2048 个环境可以组成一个大规模的同策略批次。
4. **成熟的运动控制方案。** 已有许多经过验证的 PPO 机器人行走方案。
5. **Actor-critic 结构。** actor 学习动作，critic 估计未来回报，因此可以判断某个动作是否好于预期。

PPO 并不是简单地选取奖励最大的动作，而是循环进行：采样、打分、更新、再重复。

![PPO 训练循环：并行采样轨迹，使用广义优势估计计算回报和优势，然后更新 actor 和 critic](assets/ppo-loop.png)

本实验中的 PPO 使用以下几个量：

- **回报（Return）：** 从当前时刻起累积的折扣奖励。
- **价值（Value）：** critic 对未来回报的预测。
- **优势（Advantage）：** 实际结果比 critic 预期好多少。
- **PPO 裁剪：** 如果新策略相对旧策略变化过大，就截断该部分优化增益。
- **熵（Entropy）：** 保留一定探索性，避免策略过早变得完全确定。

该任务使用的是**非对称 actor-critic**。actor 只能看到可部署的、带噪声的 61 维观测。而在训练过程中，critic 还能看到脚部接触、脚部高度以及机体线速度（共 76 维）。额外信息有助于 critic 评估整个 rollout。而部署阶段并不需要这些特权观测。

<details>
<summary><strong>进阶内容：</strong> 本实验所用的 PPO 超参数</summary>

- Actor/Critic 多层感知机（MLP）：`[512, 256, 128]`，使用指数线性单元（ELU）
- PPO 裁剪：`0.2`；折扣因子 `gamma=0.99`；GAE 的 `lambda=0.95`
- 每批 5 个 epoch，划分为 4 个小批次
- 初始动作噪声标准差 `1.0`，熵系数 `0.01`
- 自适应学习率，目标 KL 散度 `0.01`
- 左右对称镜像损失，系数为 `0.5`

这些设置共同影响更新稳定性、探索程度和计算量。不要在一次实验中同时改动太多项。

</details>

#### 每次迭代做什么

1. 每个并行环境运行当前策略 **24 个控制步**。
2. 记录 `(observation, action, reward, terminated, value estimate)`。
3. 收集所有转换数据。在第 1 阶段，每轮为 `500 × 24 = 12,000`。
4. 在 GPU 上计算优势并更新 actor 和 critic。
5. 写日志，如有需要保存检查点，然后开始下一轮。

训练和评估使用 Hydra 参数：

| Hydra 参数 | 含义 |
|---|---|
| `algo.num_envs` | 同时运行的独立仿真数量 |
| `algo.max_iterations` | 采样—更新循环的次数 |
| `algo.save_interval` | 每 N 次迭代保存一次检查点 |
| `training.no_play=true` | 训练后不自动回放 |
| `training.play_steps` | 评估时运行多少个 50 Hz 控制步 |
| `training.log_root` | 日志和检查点的根目录 |

### 奖励、域随机化和课程学习

#### 奖励衡量的是什么

奖励函数把"机器人应该如何表现"在每一步转化为一个标量。策略最大化的是长期回报：

`总奖励 = 任务奖励 + 姿态/步态奖励 − 不安全或抖动行为的代价`

奖励不是人类示范，也不是成功率。值为 94 并不代表 94% 正确。只有在相同任务和相同奖励定义下，数值才具有可比性。

全向行走不能只奖励前进速度，否则机器人可能通过摔倒和滑行来刷分。该任务同时使用多个项：

| 设计目标 | 代表性项 | 权重方向 | 它防止的问题 |
|---|---|---|---|
| 跟踪平面速度 | `tracking_lin_vel` | `+2.0` | 忽略 `(vx, vy)`，或只跟踪一个方向 |
| 跟踪偏航速率 | `tracking_ang_vel` | `+2.0` | 不随偏航指令转向 |
| 保持直立 | `upright` | `+2.0` | 倾斜或躺倒来刷速度 |
| 跟踪头部姿态 | `head_pose_tracking` | `+2.0` | 头部失控地行走 |
| 合理的腿部姿态 | `leg_pose` | `+1.0` | 怪异的关节配置 |
| 合理的腾空时间 | `air_time` | `+3.0` | 拖脚，或没有真实步态 |
| 脚部高度/打滑 | `foot_clearance -2.0`、`foot_swing_height -0.25`、`foot_slip -0.1` | 惩罚 | 摆动过高或过低，触地时滑动 |
| 安全性与平滑性 | 自碰撞 `-1.0`、关节限位 `-1.0`、动作变化 `-0.1` | 惩罚 | 自我碰撞、猛撞限位、抖动 |
| 身体稳定性 | 身体角速度 `-0.05`、角动量 `-0.02` | 惩罚 | 上半身剧烈运动 |

过度追求跟踪可能导致粗暴的步态。过度追求平滑可能导致机器人拒绝移动。要把总奖励、各项奖励、回合长度和回放结合起来一起看。

#### 域随机化

仿真中的质量、摩擦力、传感器和执行器都比硬件上更理想化。域随机化在训练过程中按环境改变这些条件，使策略适用于一整类世界，而不是某一组精确参数。

该任务对以下内容进行随机化：

- 观测噪声和惯性测量单元（IMU）偏差
- 大约 20 毫秒的关节速度延迟
- 电池电压、负载压降、指令延迟和执行器摩擦
- 机器人质量和惯量、质心（CoM）、关节初始化以及脚部摩擦
- 每 3–6 秒的随机推力，使策略练习恢复

目标是增强鲁棒性并缩小仿真到真实的差距。它不会消除模型误差，也不能替代硬件测试、动作限位或紧急停止。

<details>
<summary><strong>进阶内容：</strong>域随机化与课程学习的区别</summary>

- **域随机化**回答的是"每个环境是怎样一个随机世界？"
- **课程学习**回答的是"难度什么时候提高？"

该任务会逐步加强动作变化惩罚、扩大头部指令和质心的随机化范围，并提高静止不动指令所占的比例。课程进度按环境控制步数推进。由于每次 PPO 迭代展开 24 步，配置中的 `12000 steps` 大约对应 `500 iterations`。提高 `num_envs` 会增加每轮的样本数，但它本身并不会推进单个环境的课程进度。

</details>

## 开始使用

克隆此仓库并在 playbook 目录中操作。后续命令在容器内运行，工作目录设置为 `assets/`。

<!-- @os:linux -->

### 启动 ROCm 容器

在宿主机上，从 `playbooks/supplemental/microduck-rl` 目录下：

```bash
docker pull rocm/pytorch:rocm7.2.4_ubuntu24.04_py3.12_pytorch_release_2.10.0
docker run --rm -it --name microduck-lab \
  --device=/dev/kfd --device=/dev/dri --group-add video \
  --ipc=host --shm-size=8g \
  -v "$PWD:/workspace/lab" \
  -w /workspace/lab/assets \
  rocm/pytorch:rocm7.2.4_ubuntu24.04_py3.12_pytorch_release_2.10.0 bash
```

打开的 shell 已经位于 `/workspace/lab/assets` 目录下。之后所有命令都在这里运行。

此命令使用了 `--rm`，因此退出 shell 时容器会被删除。宿主机上的 playbook 目录会保留 `assets/microduck_workspace/`、`assets/runs/` 和 `assets/lab-env.sh`。容器内安装的任何东西都会随容器一起被删除：下面的 apt 库，以及 `prepare_workspace.py` 安装到 `/opt/venv` 中的 Python 包。

再次启动容器后，在执行 `source lab-env.sh` 之前，需要重复执行 apt 命令和 `python3 prepare_workspace.py`。该脚本会保留磁盘上已有的检出内容，并重新安装 Python 包。不要跳过 apt 这一步。渲染需要这些库，训练需要这些 Python 包。

在容器内，安装 MuJoCo 用于离屏渲染所需的库，以及 Git 和虚拟环境：

```bash
apt-get update && apt-get install -y --no-install-recommends \
  git curl ca-certificates ffmpeg python3-venv \
  libosmesa6 libgl1 libgl1-mesa-dri libglfw3 libxcursor1 libxi6 libxinerama1
```

<!-- @test:id=install-lab-packages timeout=900 hidden=true -->
```bash
if [ "$(id -u)" -eq 0 ]; then
  apt-get update && apt-get install -y --no-install-recommends \
    git curl ca-certificates ffmpeg python3-venv \
    libosmesa6 libgl1 libgl1-mesa-dri libglfw3 libxcursor1 libxi6 libxinerama1
else
  sudo apt-get update && sudo apt-get install -y --no-install-recommends \
    git curl ca-certificates ffmpeg python3-venv \
    libosmesa6 libgl1 libgl1-mesa-dri libglfw3 libxcursor1 libxi6 libxinerama1
fi
```
<!-- @test:end -->

### 检查 GPU

在安装实验环境之前，先确认 HIP 可用，并且至少有一块 GPU 可见。

<!-- @test:id=check-rocm timeout=180 -->
```bash
python3 check_rocm.py
```
<!-- @test:end -->

预期结果：表格会显示 ROCm / HIP 版本以及至少一个 GPU 名称。如果 HIP 不可用，说明启动容器时没有带上 `/dev/kfd` 和 `/dev/dri`。
### 准备工作区

[`prepare_workspace.py`](assets/prepare_workspace.py) 会检出两个固定版本的代码仓库,并将 UniLab、MicroDuck 任务以及绘图相关的软件包安装到容器的 ROCm Python 环境中（即上文镜像中的 `/opt/venv`）。它不会重新安装 PyTorch。下载软件包可能需要几分钟时间。

<!-- @test:id=prepare-workspace timeout=2400 -->
```bash
python3 prepare_workspace.py
```
<!-- @test:end -->

<!-- @setup:id=lab-env command="source lab-env.sh" -->

该脚本会写入 `lab-env.sh`。请在之后的每个 shell 中都 source 一下该文件，以确保 `microduck-train` 和任务注册表都在 `PATH` 中：

```bash
source lab-env.sh
```

### 各部分如何协同工作

![软件栈：lab 调用 microduck_rl_unilab 任务包，该任务包将任务注册到 UniLab 中。UniLab 驱动 MuJoCo 进行仿真，并在 ROCm 上运行 PyTorch 来更新策略](assets/stack.png)

| 项目 | 代码仓库 | 在本教程中的作用 |
|---|---|---|
| **UniLab** | [`Motphys/UniLab`](https://github.com/Motphys/UniLab) | 并行环境、PPO、日志记录、检查点和回放 |
| **microduck_rl_unilab** | [`rocPAI-Forge/microduck_rl_unilab`](https://github.com/rocPAI-Forge/microduck_rl_unilab) | MicroDuck 资产、执行器模型、观测、奖励、指令、域随机化，以及 `microduck_velocity_flat` |

这两个项目都使用 Apache-2.0 许可证。UniLab 是通用的训练基础框架。`microduck_rl_unilab` 是这个机器人的任务。`microduck_rl_tutorial` 负责整理教学资源和参考检查点，它不会重新实现 PPO。

有几个容易混淆的角色：

- ROCm 不是一个强化学习框架。它让 PyTorch 能够在 AMD GPU 上运行。
- PyTorch 不包含 MicroDuck 任务。它只负责运行网络和优化器。
- UniLab 不是机器人模型。它负责运行训练和仿真。
- `microduck_rl_unilab` 定义了这个机器人、它的奖励以及任务配置。
- `--sim mujoco` 意味着由 MuJoCo 计算机器人动力学。ROCm 上的 PyTorch 负责运行策略和 PPO 更新。

| 组件 | 容器内的位置 |
|---|---|
| 教程脚本 | `/workspace/lab/assets` |
| ROCm Python | 官方镜像中的 `/opt/venv` |
| MicroDuck 任务 | `/workspace/lab/assets/microduck_workspace/microduck_rl_unilab` |
| 参考检查点和辅助脚本 | `/workspace/lab/assets/microduck_workspace/microduck_rl_tutorial` |
| 训练和评估输出 | `/workspace/lab/assets/runs` |

### 两个策略，两套指标

第一阶段从零开始训练一个学生策略。第二阶段加载一个预训练的参考策略。二者的评分采用不同的度量方式。

| | 第一阶段：你自己的学生训练 | 第二阶段：提供的参考策略 |
|---|---|---|
| 检查点 | `model_299.pt`，由本教程生成 | `model_950.pt`，来自固定版本的教程代码仓库 |
| 训练预算 | 500 个环境 × 300 次更新 | 2048 个环境 × 951 次更新，包含方向性微调 |
| 每次迭代的样本数 | 12,000 | 49,152 |
| 检查点处的环境步数 | 约 360 万 | **46,743,552** |
| 衡量内容 | PPO 奖励、回合长度和回放视频 | 固定指令六方向选择得分 **81.9 / 100**（随机种子 123）和回放视频 |

`model_950.pt` 中的 `950` 是一个从零开始计数的检查点索引。第 0 到第 950 次更新，一共是 **951 次更新**。每次更新在 2048 个环境中各采集 24 步，因此 `2048 × 24 × 951 = 46,743,552` 个环境步。

两个阶段的策略接口是相同的：actor 观测为 **61 维**，critic 观测为 **76 维**，动作为 **14 维**。在你自己的运行中提高 `algo.num_envs` 和 `algo.max_iterations`，可以展示更大的样本预算会带来怎样的效果。但仅凭这两项设置并不能复现参考方案的完整配方。

### 环境检查

[`check_env.sh`](https://github.com/rocPAI-Forge/microduck_rl_tutorial/blob/0e515b775273f96af4b45b5eed0db886880d6ccc/scripts/check_env.sh) 会打印本次训练所使用的 Python、PyTorch、HIP 及软件包版本。请确认 HIP 存在，并且 `microduck_rl_unilab` 已正确安装。

<!-- @test:id=check-env timeout=180 setup=lab-env -->
```bash
source lab-env.sh
bash "$LAB_ROOT/scripts/check_env.sh"
```
<!-- @test:end -->

## 冒烟测试（4 个环境 × 2 次迭代）

冒烟测试只运行 2 次迭代。它用于检查 ROCm 上的 PyTorch、任务注册、MuJoCo 模型、采样、一次 PPO 更新以及检查点写入是否正常。这个时长不足以学会一种步态。完整日志会保留在屏幕上，以便查看各个字段的名称。

需要关注的内容：

- `Learning iteration 0/2`：当前训练轮次
- `Mean reward`：近期回合的平均累计奖励。训练初期数值较低是正常现象。
- `Mean episode length`：平均存活的控制步数。长度非常短通常意味着频繁摔倒。
- `Collection time` / `Learning time`：采样耗时与网络更新耗时
- `ETA`：按当前速度估算的剩余时间

<!-- @test:id=smoke-train timeout=1200 setup=lab-env -->
```bash
source lab-env.sh
cd "$MICRODUCK_ROOT"
microduck-train --algo ppo --task microduck_velocity_flat --sim mujoco \
  algo.num_envs=4 algo.max_iterations=2 training.no_play=true \
  training.logger=tensorboard training.log_root="$LAB_LOG_ROOT"
```
<!-- @test:end -->

成功的标志是迭代 `1/2` 完成、`ETA` 显示为 `0:00:00`，并且在 `assets/runs/MicroduckVelocityFlat/` 下生成了新的运行目录。

## 第一阶段 从零开始训练（500 个环境 × 300 次迭代）

完成一次中等规模的 PPO 训练，观察一个正在学习但尚未训练完成的策略。

| 参数 | 值 | 含义 |
|---|---|---|
| `algo.num_envs` | 500 | 同时运行 500 个独立的 MicroDuck 仿真 |
| `algo.max_iterations` | 300 | 进行 300 轮“采集 24 步，然后更新网络”的循环 |
| `algo.save_interval` | 50 | 每 50 次迭代保存一次，避免因程序崩溃而丢失训练进度 |
| `LAB_LOG_EVERY` | 10 | 每 10 次迭代打印一行摘要信息 |

完整日志会写入 `assets/runs/logs/phase1_500x300.log`。请关注奖励和回合长度的变化趋势，这些指标并不是每一行都会上升。当日志达到计划的迭代次数且 `ETA` 为 `0:00:00` 时，就说明训练已完成。

```bash
source lab-env.sh
export LAB_TRAIN_LOG="${LAB_LOG_ROOT}/logs/phase1_500x300.log"
export LAB_LOG_EVERY=10
bash "${LAB_ROOT}/scripts/run_train.sh" \
  --algo ppo --task microduck_velocity_flat --sim mujoco \
  algo.num_envs=500 algo.max_iterations=300 algo.save_interval=50 \
  training.no_play=true training.logger=tensorboard training.log_root="${LAB_LOG_ROOT}"
```

### 如何解读单行日志

示例行：

```text
[train] iter  299/300 | reward    4.59 | ep  78.59 |  0:03:59 | ETA  0:00:00 | 0.80s/iter
```

| 字段 | 含义 | 如何解读该示例 |
|---|---|---|
| `iter 299/300` | PPO 迭代从 0 开始计数。`299` 表示第 300 次采样和更新 | 计划的 300 次迭代已完成 |
| `reward 4.59` | 最近完成的回合的平均累计奖励 | 仅在相同任务和奖励下进行比较 |
| `ep 78.59` | 平均回合长度（以控制步数计） | 在 50 Hz 下为 `78.59 / 50 ≈ 1.57 s`，说明回合仍然提前结束 |
| `0:03:59` | 训练器打印的已用时间 | 本次运行的进度，而非硬件评分 |
| `ETA 0:00:00` | 按最近速度估算的剩余时间 | 本次运行已完成 |
| `0.80s/iter` | 每次 PPO 迭代的平均耗时 | 这是训练器的计数指标，不是策略质量评分 |

该示例中的已用时间是在一块规格大得多的 GPU 上测得的。你在 AI Pro R9700 或 Ryzen AI Max+ 上运行会耗时更长。请以你自己的奖励和回合长度为准。

#### 奖励上升还不够

长期趋势上升是一个好迹象。单次波动或一小段带噪声的区间并不能证明策略真的改善了。PPO 采用随机采样，因此奖励并非单调上升。当课程难度提升时，奖励也可能下降；或者因为奖励欺骗（reward hacking）而显得偏高。

请同时结合以下三项来评判本次运行：

- **奖励趋势**：看几十次迭代的走势，而不是最后一个点
- **回合长度**：是否逐渐接近 1000 步上限（约 20 秒）
- **评估视频**：是否保持直立、能跟踪指令、没有明显打滑、抖动或航向偏差

在该示例中，`reward=4.59` 和 `ep=78.59` 说明这个经过 300 次迭代的策略已经学到了一些东西，而回合仍在约 1.57 秒后结束。请使用你自己的数据和回放来判断。第 2 阶段中的参考策略就是为了让你看到更强健的步态。

> 快速检查：如果下一次运行报告 `ep=750`，先换算成秒（`750 / 50 = 15 s`），然后结合奖励曲线和视频来判断跟踪是否真正有所改善。

### 渲染一段 10 秒的回放

训练过程会进行探索并更新参数。评估（eval）会加载一个检查点，运行该策略，并写出一段视频。它不会进行学习。

渲染使用 CPU 上的 OSMesa。在视频写入期间，GPU 利用率可能保持为 0。请等到脚本打印出视频路径为止。

| 参数 | 含义 |
|---|---|
| `--load-run -1` | 该任务最新的训练运行 |
| `training.play_steps=500` | 50 Hz，因此为 `500 × 0.02 s = 10 s` 的回放 |
| `training.play_env_num=1` | 一个机器人，特写视角 |
| `training.cam_distance=0.9`、`training.cam_tracking=true` | 使机器人保持较大且居中 |

[`eval_phase1.py`](assets/eval_phase1.py) 会在运行目录下写出 `play_video.mp4`。训练摘要涵盖所有环境，而这段片段只是其中一个采样环境，因此你可以从中观察姿态、步态、脚部打滑以及摔倒情况。

```bash
source lab-env.sh
python3 eval_phase1.py
```

请在宿主机上播放该回放，而不是在容器内。容器没有显示设备。请在宿主机上的 playbook 目录下，使用以下任一命令。

`ffplay` 在所有机器上都是同一个播放器。按 `q` 关闭窗口。它随 `ffmpeg` 软件包一起提供。如果命令缺失，请运行 `sudo apt install ffmpeg`。

`xdg-open` 会将文件交给桌面环境的默认应用程序，因此不同机器上打开的播放器可能不同。该命令会立即返回，并保留打开的窗口。它随 `xdg-utils` 软件包一起提供。

```bash
RUN_DIR=$(ls -td assets/runs/MicroduckVelocityFlat/*_mujoco | head -1)
ls -lh "$RUN_DIR/play_video.mp4"
ffplay -loglevel error "$RUN_DIR/play_video.mp4"
```

```bash
RUN_DIR=$(ls -td assets/runs/MicroduckVelocityFlat/*_mujoco | head -1)
xdg-open "$RUN_DIR/play_video.mp4"
```

然后打印检查点指标：

```bash
source lab-env.sh
python3 read_phase1_summary.py
```

### 如何解读该回放

该视频展示的是使用你那个经过 300 次迭代的策略所运行的一个环境。其初始状态和速度指令由任务采样生成。在这 10 秒内，机器人可能会摔倒、重置，并收到新的指令。

请区分以下两种情况：

- 如果目标速度接近 0，那么原地站立或保持平衡就是正确的响应。
- 如果存在明确的运动指令，而机器人保持静止、只是原地踏步或很快摔倒，说明该策略尚未形成稳定的步态。

10 秒指的是该片段的长度，而不是每个回合的实际时长。机器人在视频中可能会多次重置。一个经过 300 次迭代的策略并不总是弱的。请以你自己运行得到的奖励、回合长度和回放为准。

## 第 2 阶段：预训练参考演示

加载选定的参考检查点，观看一个经过大得多训练预算训练出的策略。

- 该检查点为固定版本教程检出目录下的 `examples/velocity_flat_demo/model_950.pt`。
- 它使用了 2048 个并行环境以及 46,743,552 次环境步，其中包括方向性微调。
- 选择过程使用了 32 次试验 × 10 秒的固定指令。前进、后退、左移、右移均通过。偏航（Yaw）有所改善，但仍是较弱的方向。
- 具体方案以及六个方向的数据位于检查点旁的 `run_summary.json` 和 `cardinal_eval*.json` 中。

| 参考指标 | 数值 | 如何解读 |
|---|---|---|
| 线性方向 | 4 / 4 通过 | 综合考虑稳定性、符号、误差和跨轴漂移 |
| seed-123 平均得分 | 约 81.9 / 100 | 六方向综合得分，并非 PPO 奖励 |
| seed-123 最差方向 | 约 59.4 / 100 | 当前的瓶颈在于偏航（yaw） |
| 偏航存活率 | 100% | 10 秒内未摔倒，但这不代表偏航速率准确 |
| 检查点 | `model_950.pt` | 由检查点扫描筛选得出，并非“最后保存的文件” |

### 阅读参考摘要

[`read_reference_summary.py`](assets/read_reference_summary.py) 会打印出选择记录。该得分满分为 100，并非第 1 阶段中的 PPO 奖励，两者不在同一尺度上。

<!-- @test:id=read-reference timeout=120 setup=lab-env -->
```bash
source lab-env.sh
python3 read_reference_summary.py
```
<!-- @test:end -->
### 渲染参考策略

[`eval_reference.py`](assets/eval_reference.py) 会加载 `model_950.pt` 并渲染 16 个模拟。每个机器人使用相同的策略，以及各自采样得到的前进、侧向和偏航指令。该视频片段展示了多种行为，但并不保证每个方向都会出现。

| 参数 | 含义 |
|---|---|
| `--load-run examples/velocity_flat_demo` | 提供的参考检查点 |
| `training.play_steps=200` | 50 Hz，因此为 `200 × 0.02 s = 4 s` |
| `training.play_env_num=16` | 16 个机器人，每个都有各自的指令 |
| 默认总览相机 | 整个群组。每个机器人看起来都比第 1 阶段的特写画面要小 |

画面在 CPU 上渲染。该脚本可能需要几分钟时间，期间 GPU 活动很少，直到它打印出视频路径为止。

<!-- @test:id=eval-reference timeout=1800 setup=lab-env -->
```bash
source lab-env.sh
python3 eval_reference.py
```
<!-- @test:end -->

打开打印出来的 `play_video.mp4`。将其与第 1 阶段的特写画面进行比较：姿态是否直立、指令方向是否在运动中有所体现，以及是否出现打滑或步态抖动。

在主机上，从 playbook 目录执行以下任一命令。按 `q` 关闭 `ffplay`。这两个命令之间的区别已在第 1 阶段回放部分说明过。

```bash
ls -lh assets/microduck_workspace/microduck_rl_tutorial/examples/velocity_flat_demo/play_video.mp4
ffplay -loglevel error assets/microduck_workspace/microduck_rl_tutorial/examples/velocity_flat_demo/play_video.mp4
```

```bash
xdg-open assets/microduck_workspace/microduck_rl_tutorial/examples/velocity_flat_demo/play_video.mp4
```

<!-- @os:end -->

## 第 3 阶段：如何判断策略是否变得更好？

不要仅凭单一的奖励数值下结论。按以下顺序比较第 1 阶段和第 2 阶段：

1. **先看回合长度。** 最大值为 1000 步，约 20 秒。回合过短通常意味着摔倒。
2. **回放视频。** 是否直立、是否跟随所下达的速度指令、是否存在明显打滑、抖动或单侧步态。
3. **奖励曲线。** 长期上升趋势、较大的震荡，或出现倒退。存在噪声是正常的。
4. **训练规模。** 第 1 阶段约为 360 万环境步数。`model_950.pt` 则是在 951 次更新中累计了 4670 万步。环境数量和迭代次数都发生了变化，因此这体现的是整体规模的不同，而不是针对某一个变量的严格对照实验。

| 维度 | 第 1 阶段学生模型 `model_299.pt` | 第 2 阶段参考模型 `model_950.pt` |
|---|---|---|
| 来源 | 在本 playbook 中训练得到 | 固定版本的上游检查点 |
| 并行环境数 | 500 | 2048 |
| 训练更新次数 | 300 | 951 次，包含方向性微调 |
| 环境步数 | 约 360 万 | 46,743,552 |
| 行为表现 | 早期策略。请参考你自己的视频 | 四个线性方向通过了固定指令测试 |
| 指标 | PPO 奖励与回合长度 | 六方向得分约为 81.9/100，而非 PPO 奖励 |

[`compare_runs.py`](assets/compare_runs.py) 会打印这两条记录，并将第 1 阶段的奖励和回合长度曲线保存到 `assets/runs/phase1_curves.png`。请在第 1 阶段完成后运行该脚本。

```bash
source lab-env.sh
python3 compare_runs.py
```

在主机上，从 playbook 目录打开保存的曲线图，可使用以下任一命令。按 `q` 关闭 `ffplay`。

```bash
ls -lh assets/runs/phase1_curves.png
ffplay -loglevel error assets/runs/phase1_curves.png
```

```bash
xdg-open assets/runs/phase1_curves.png
```

如果文件缺失，请在第 1 阶段完成后，在容器内重新运行 `compare_runs.py`。

### 反思问题

1. 更长的回合长度是否总是意味着更准确的速度跟踪？为什么？
2. 如果你只增加生存奖励，机器人可能学到什么样的投机取巧行为？
3. 第 2 阶段使用的并行环境数比第 1 阶段多。为什么更高的 `num_envs` 本身并不能证明步态更好？
4. 要严格比较 `num_envs`，你应该保持哪些变量不变，又该如何使用随机种子？
5. 哪些视频中出现的症状可能指向奖励函数或域随机化配置的问题？

<details>
<summary>答案。先自己思考，然后再打开这里。</summary>

**1. 更长的回合是否总是意味着更好的跟踪效果？**

不是。它只意味着机器人在被终止之前坚持了更长时间。它可能是站着不动，或者迈着极小的步子以避免摔倒。需要同时查看速度跟踪项、回合长度以及评估视频。

**2. 仅使用生存奖励可能产生什么投机取巧行为？**

策略可能会僵住不动、蹲伏、僵硬站立，或保持极小的步伐，因为这些行为无需真正行走就能存活下来。这就是奖励作弊：优化的是所设定的分数，而非预期的行为本身。

**3. 为什么更高的 `num_envs` 不是步态评分？**

它只会改变每次更新所见到的转移样本数量。步态质量仍然必须从奖励各项、回合长度以及视频中去判断。

**4. 如何公平地比较 `num_envs`？**

固定任务配置、网络结构、PPO 超参数、硬件以及总环境步数。当你提高 `num_envs` 时，相应降低迭代次数，使两组都能看到相同的样本预算。使用相同的随机种子，报告均值与离散程度，并比较奖励、回合长度以及视频表现。

**5. 哪些视频症状提示配置可能存在问题？**

- 持续向一侧倾斜：对称性、指令跟踪或随机化可能存在不足。
- 明显的脚部打滑：脚部打滑惩罚项、摩擦力或接触模型可能存在问题。
- 高频抖动：动作平滑性惩罚项力度不足，或延迟与噪声覆盖范围不够。
- 只是站立不动：生存奖励相对于任务奖励来说过强。
- 指令改变后立刻摔倒：课程推进得太快，或指令覆盖范围过窄。
- 极小的仿真变化就导致失败：随机化范围过窄。如果训练始终无法收敛，则范围可能过宽。

这些只是推测。在修改配置之前，请先检查各奖励分项并重复评估。

</details>

## 总结

你使用 PPO 从零开始训练了一个 MicroDuck 行走策略,通过指标和回放对其进行了评估,并将其与一个在更大规模下训练的参考策略进行了比较。

- 强化学习通过模拟试错来学习控制策略。它不需要为每个状态提供标注的关节动作。
- PPO 是一种具有有限更新幅度的演员-评论家(actor-critic)方法。它适合连续动作和大规模并行采样。它并不是适用于每个任务的工具。
- 奖励定义了“好”的含义。它必须涵盖任务、稳定性、步态、安全性和平滑性,并且你需要警惕奖励投机(reward hacking)。
- `num_envs` 设定每轮采集的数据量。`max_iterations` 设定运行多少轮采样-更新循环。训练规模并非仅由其中任一数字决定。
- 域随机化(domain randomization)和课程学习(curriculum)是不同的。前者改变的是环境世界,后者随时间改变难度。
- 即便在仿真中获得了稳定的步态,在真实机器人上运行之前仍需要动作限制、跌倒保护和紧急停止机制。

### 检验你的理解

1. 4 个环境、2 次迭代的冒烟测试(smoke test)验证了什么?
2. 在第一阶段中,`num_envs=500` 和 `max_iterations=300` 分别控制什么?
3. 在 50 Hz 下,`play_steps=500` 的评估时长是多少?
4. 为什么第二阶段加载的是 `model_950.pt`,而不是在这里训练出该检查点?

<details>
<summary>答案</summary>

1. 它检查 ROCm、任务注册、MuJoCo、一次 PPO 更新以及检查点写入。它太短了,无法学习出稳定的步态。
2. 它们设定了 500 个并行仿真环境，以及 300 轮“rollout（采集轨迹）并更新”的迭代。
3. `500 × 0.02 秒 = 10 秒`的回放时长。单个回合(episode)可能会更早结束并重置。
4. 参考模型使用了更大的样本预算和方向性微调。加载它可以让你在本实践手册中比较行为,而无需重复整个训练过程。

</details>

## 后续步骤

`microduck_velocity_flat` 是全向速度跟踪任务。同一个检出代码中还包含其他任务:

| 任务 | 训练内容 |
|---|---|
| `microduck_velocity_flat` | 本实践手册:前向、横向和偏航速度 |
| `microduck_sprint_flat` | 主要是前向行走,横向和偏航指令范围更窄 |
| `microduck_velstand_flat` | 行走,以及跌倒后的恢复 |
| `microduck_standup_flat` | 从坐姿、俯卧和仰卧姿势站起,然后进行身体姿态跟踪 |

[任务包 README](https://github.com/rocPAI-Forge/microduck_rl_unilab#readme) 列出了其余任务。每个任务的速度指令、奖励和课程学习设置都位于:

`assets/microduck_workspace/microduck_rl_unilab/src/microduck_rl_unilab/conf/ppo/task/<task>/base.yaml`

一次只改变一项内容,然后与本实践手册中的运行结果进行比较:

- `commands.twist.ranges` 下的 `lin_vel_x`、`lin_vel_y` 和 `ang_vel_z`
- `reward` 下的一个 `weight`
- 域随机化或课程学习中的一个取值范围

在提高 `num_envs` 和 `max_iterations` 之前,先用同样的 4 × 2 冒烟测试确认新配置可行。再用多个随机种子重复测试。即便在仿真中获得了稳定的步态,在真实机器人上运行之前仍需要动作限制、跌倒保护和紧急停止机制。

## 故障排查

| 现象 | 处理方法 |
|---|---|
| 训练命令长时间没有输出 | 检查 `assets/runs/` 下是否出现了新目录。在容器内运行 `rocm-smi` 以确认 GPU 处于忙碌状态 |
| 评估完成后没有生成 `play_video.mp4` | 确认 `--load-run` 指向的目录中包含 `model_*.pt`,然后重新运行评估脚本 |
| `check_rocm.py` 报告 `HIP not available` 或找不到 GPU | 使用 `--device=/dev/kfd --device=/dev/dri --group-add video` 重新启动容器 |
| 启动新容器后出现 `No module named 'unilab'`,或缺少 `ffmpeg` | 之前的容器已被 `--rm` 移除。再次运行 apt 命令和 `python3 prepare_workspace.py`,然后执行 `source lab-env.sh` |
| 提示 `microduck-train: command not found` | 在该终端中执行 `source lab-env.sh`。该文件由 `prepare_workspace.py` 创建 |
| 第一阶段运行时内存不足 | 降低 `algo.num_envs`,重新运行冒烟测试,然后重新开始第一阶段 |
| 参考摘要脚本找不到 `run_summary.json` | 再次运行 `prepare_workspace.py`。参考文件来自固定版本的教程检出代码 |

## 术语表

| 术语 | 在本实践手册中的含义 |
|---|---|
| 智能体(Agent) | 学习者。此处指策略网络 |
| 环境(Environment) | 接收动作并返回下一个观测值和奖励的模拟世界 |
| 观测(Observation) | 策略能够读取的信息。可能带噪声、有延迟且不完整 |
| 动作(Action) | 发送给控制器的指令。此处指 14 维关节目标值 |
| 策略 / 演员(Policy / actor) | 将观测映射为动作 |
| 评论家 / 价值(Critic / value) | 预测未来回报,以便演员可以学习 |
| 奖励(Reward) | 每一步的即时反馈。并非成功率 |
| 回报(Return) | 从某一步开始的折扣累计奖励 |
| 回合(Episode) | 从重置开始到跌倒或超时结束的一次交互 |
| 轨迹采集(Rollout) | 使用当前策略采集的一段转移序列 |
| 转移(Transition) | 一条 `(observation, action, reward, next observation, done)` 记录 |
| 迭代(Iteration) | 一轮轨迹采集加一次 PPO 更新 |
| 检查点(Checkpoint) | 训练中保存的模型参数 |
| 域随机化(Domain randomization) | 随机化仿真条件,使策略更不易脆弱 |
| 课程学习(Curriculum) | 在训练过程中改变任务或随机化的难度 |
| 从仿真到现实(Sim-to-real) | 将仿真中学到的策略迁移到真实机器人上 |

<details>
<summary>可进一步探索的想法</summary>

- **GAE。** 根据多步奖励和评论家来估计优势(advantage),在偏差与方差之间进行权衡。
- **PPO 截断(clip)。** 限制新策略与旧策略概率比值带来的增益,使单次更新不会跳跃过大。
- **镜像损失(Mirror loss)。** 利用左右对称性,使步态不偏向某一侧。
- **课程学习。** 在训练过程中改变奖励权重、指令范围或随机化程度,而不是从一开始就启用所有随机化。

</details>