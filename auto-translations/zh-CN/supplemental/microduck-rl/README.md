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

本手册讲解如何在 AMD ROCm™ 软件上使用近端策略优化（PPO）为 [MicroDuck](https://github.com/pollen-robotics/microduck) 机器人实现全向速度跟踪。你将在仿真中训练一个行走策略，观察它的运动，并将这个早期策略与训练时间更长的参考检查点进行比较。

本手册不要求你具备强化学习或机器人学背景。相关概念会在[背景知识](#background-knowledge)中讲解，并结合 MicroDuck 任务再次说明。

如何给 MicroDuck 一个期望的速度和方向，让它自行决定全部 14 个关节在每一时刻该如何运动？例如，给定“向前 0.3 m/s、向左 0.1 m/s，同时逆时针转向”，它应当：

- 尽可能准确地跟踪前进/后退、左移/右移和偏航指令。
- 保持直立，尽量少摔倒、少打滑。
- 产生连续、自然的步态，不频繁发生自碰撞或触及关节限位。
- 在存在传感器噪声、执行延迟、质量变化和外部推力的情况下仍能持续行走。

为 14 个关节手工编写能覆盖所有速度组合的控制规则非常困难。强化学习让机器人在仿真中尝试动作，根据奖励判断结果，并逐步学会一个从观测到动作的控制策略。

下面的片段展示的是一个充分训练的策略：机器人保持直立，并以连续的步态跟踪指令速度。你将在[阶段 2](#phase-2-the-pretrained-reference-demo) 中渲染一个这样的策略。

![动画预览：一个充分训练的 MicroDuck 以稳定的步态直立行走](assets/preview.gif)

[下载更高画质的预览视频。](https://raw.githubusercontent.com/rocPAI-Forge/microduck_rl_tutorial/0e515b775273f96af4b45b5eed0db886880d6ccc/notebooks/assets/_phase2.mp4)

## 你将学到什么

- MDP 如何映射到一个 14 关节的行走任务：状态、动作、奖励和回合
- 为什么 PPO 适合连续关节控制和大量并行仿真
- 奖励项、域随机化和课程学习如何改变机器人学到的内容
- 如何在 ROCm 上从零开始训练 MicroDuck 策略，并解读奖励、回合长度和回放视频
- 如何区分一次短时间的学习者训练和一个更大规模的参考检查点，而不混淆两者的指标

## 前提条件

### 硬件

请在 Linux 上使用以下 AMD GPU 之一运行本手册。

| 手册设备 | 产品 | 架构 |
|---|---|---|
| `r9700` | AMD Radeon™ 9000 系列显卡 (AI Pro R9700) | `gfx1201` |
| `rx9070xt` | AMD Radeon™ RX 9070 XT | `gfx1201` |
| `halo` | AMD Ryzen™ AI Max+ (Strix Halo) | `gfx1151` |
| `w7900` | AMD Radeon™ PRO W7900 | `gfx1100` |

阶段 1 会同时启动 500 个仿真。如果运行时内存不足，请调低 `algo.num_envs` 并保持任务不变。在开始长时间运行之前，先用冒烟测试确认这个较小的设置可用。

### 软件

**ROCm PyTorch 容器。** 本实验已在以下镜像中验证，该镜像已包含支持 HIP 的 PyTorch 2.10.0：

`rocm/pytorch:rocm7.2.4_ubuntu24.04_py3.12_pytorch_release_2.10.0`

**Docker。** 安装 Docker 并确认它能识别 GPU。如果该容器已在运行，请跳过安装步骤。要在不使用 root 的情况下使用 Docker：

```bash
sudo usermod -aG docker $USER
newgrp docker
```

确认 Docker 本身可以启动：

```bash
docker run hello-world
```

随后，设置脚本会检出两个固定版本的仓库：

| 仓库 | 提交 | 提供的内容 |
|---|---|---|
| [`microduck_rl_unilab`](https://github.com/rocPAI-Forge/microduck_rl_unilab) | `20fb528fa6c4a9559155b33e5304568668c7b7e2` | 机器人、奖励、任务配置以及 `microduck-train` 命令 |
| [`microduck_rl_tutorial`](https://github.com/rocPAI-Forge/microduck_rl_tutorial) | `0e515b775273f96af4b45b5eed0db886880d6ccc` | 训练封装脚本、环境检查以及 `model_950.pt` |

## 学习路径

先阅读[背景知识](#background-knowledge)，然后按顺序运行命令。长时间的训练命令在 GPU 忙碌时可能会停留很久而不输出任何内容。请等它运行结束后再执行下一条命令。

| 阶段 | 配置 | 你要做的事 |
|---|---|---|
| [环境设置](#getting-started) | ROCm 容器和实验工作区 | 启动容器、检查 GPU、安装实验环境 |
| [冒烟测试](#smoke-test-4-env--2-iter) | 4 env × 2 iter | 确认整套软件栈可以运行，并阅读原始训练日志 |
| [1](#phase-1-train-from-scratch-500-env--300-iter) | 500 env × 300 iter | 从零开始训练并渲染一段 10 秒的回放 |
| [2](#phase-2-the-pretrained-reference-demo) | 提供的参考检查点 | 回放 `model_950.pt` |
| [3](#phase-3-how-do-you-tell-if-the-policy-got-better) | 比较 | 比较奖励、回合长度、曲线和视频 |

## 背景知识

在训练之前，了解这些命令会改变什么将很有帮助。

### 强化学习与 MDP

#### 什么是强化学习？

强化学习（RL）是一种机器学习方法，其中智能体在环境中采取动作，并利用反馈来改进长期行为。与监督学习不同，这个机器人不会被告知每个状态下正确的 14 关节动作。它获得奖励，并通过试错学会更好的动作序列。

![强化学习循环：MuJoCo 向策略发出观测，策略返回动作，环境返回奖励和下一个状态，直到机器人摔倒或回合超时](assets/rl-loop.png)

#### 为什么要在仿真中用 RL 训练机器人？

- 关节之间强耦合。一个动作会持续影响后续状态。
- 目标不止一个。速度、平衡、平滑性、能耗和安全性之间需要相互权衡。
- 仿真可以并行生成数百万次交互，成本远低于在硬件上反复试错。
- 神经网络策略可以学到难以手写的非线性反馈。

> **注意：** RL 并非万能灵药。设计不当的奖励可能被钻空子，仿真中的行为未必能迁移到真实硬件，而且训练具有随机性。回放、指标、域随机化以及最终在机器人上的安全检查，都需要与训练过程配合进行。

#### 什么是 MDP？

RL 通常被表述为马尔可夫决策过程（Markov Decision Process，MDP）。MDP 通常写作 `(S, A, P, R, γ)`：

| 符号 | 含义 | MicroDuck 示例 |
|---|---|---|
| `S` 状态 | 世界的真实情况 | 位姿、关节、速度、接触 |
| `A` 动作 | 智能体可以做出的决策 | 14 维关节目标 |
| `P` 转移 | 动作如何导致下一个状态 | MuJoCo 动力学、接触、执行器模型 |
| `R` 奖励 | 当前结果有多好 | 跟踪、直立、步态和惩罚项之和 |
| `γ` 折扣 | 对未来奖励的重视程度 | 越接近 1，越重视长时域稳定性 |

> **注意：** 给定当前状态和动作，预测下一步并不需要完整的历史。真实机器人通常看到的是带噪声、有延迟、不完整的观测 `o_t`，因此代码中会区分状态和观测。

#### 将 MDP 映射到本任务

- **指令：** 周期性采样 `twist = (vx, vy, yaw_rate)`。范围约为前进/后退 ±0.4 m/s、横向 ±0.3 m/s、偏航 ±1.0 rad/s。
- **观测：** 机身角速度、重力方向、关节位置和速度、上一个动作、速度指令、头部指令以及其他项。Actor 使用 61 维的可部署观测。
- **动作：** 策略每 20 ms 输出 14 维关节目标。更优执行器模型（BAM）电压舵机将其转换为执行器出力。
- **频率：** 物理仿真为 200 Hz（`sim_dt=0.005 s`），策略为 50 Hz（`ctrl_dt=0.02 s`）。
- **回合：** 最长 20 s，即 1000 个控制步。倾斜超过约 70°、出现 NaN 或超时都会结束回合。
- **策略：** 一个参数为 `θ` 的神经网络 `πθ(a|o)`。训练完成的 `model_*.pt` 保存了学到的参数。

### 从常见 RL 算法到 PPO

| 类别 | 示例 | 思路 | 典型特点 |
|---|---|---|---|
| 基于价值 | 深度 Q 网络（DQN） | 学习动作价值，然后选择价值最高的动作 | 经典 DQN 适合离散动作，不适合 14 维连续关节 |
| 策略梯度 | REINFORCE | 直接提高高回报动作的概率 | 简单，但方差高、样本效率低 |
| Actor-Critic | A2C 和 A3C | Actor 选择动作；Critic 评估状态和动作 | 同时学习策略和价值；降低策略梯度的方差 |
| 同策略 Actor-Critic | **PPO** | 使用当前策略刚采集的数据进行训练，并限制更新幅度 | 稳定、实现成熟，可扩展到大量并行环境 |
| 异策略 Actor-Critic | Soft Actor-Critic（SAC）、Twin Delayed DDPG（TD3） | 复用回放缓冲区中的经验 | 连续控制中样本复用率高；大规模下调参成本不同 |

同策略（on-policy）指训练主要使用来自当前策略的数据。异策略（off-policy）算法可以复用旧策略采集的数据。没有哪种算法对所有任务都是最优的。

#### 为什么 MicroDuck 选用 PPO

MicroDuck 拥有 14 维连续动作，而仿真可以同时运行数百到数千个环境。

1. **适合连续控制。** 策略可以为每个关节输出一个连续分布。
2. **更新更稳定。** PPO 裁剪限制了新策略可以移动的幅度，因此单次更新不太可能破坏已学到的步态。
3. **并行采样。** 500 或 2048 个环境可构成一个大的同策略批次。
4. **成熟的运动控制方案。** 机器人行走已有许多经过验证的 PPO 配置。
5. **Actor-Critic 结构。** Actor 学习动作。Critic 估计未来回报，因此你可以判断某个动作是否好于预期。

PPO 并不是简单地选择奖励最大的动作。它循环执行：采样、评分、更新、重复。

![PPO 训练循环：并行采样轨迹，用广义优势估计计算回报和优势，然后更新 Actor 和 Critic](assets/ppo-loop.png)

本实验中的 PPO 使用以下几个量：

- **回报：** 从当前时刻起累积的折扣奖励。
- **价值：** Critic 对未来回报的预测。
- **优势：** 结果比 Critic 的预期好多少。
- **PPO 裁剪：** 如果新策略相对旧策略变化过大，则截断这部分优化收益。
- **熵：** 保留一定的探索，使策略不会过早变得完全确定。

本任务使用**非对称 Actor-Critic**。Actor 只能看到可部署的 61 维带噪声观测。训练期间，Critic 还能看到足部接触、足部高度和机身线速度（共 76 维）。额外信息有助于 Critic 评判采样轨迹。部署时不需要这些特权观测。

<details>
<summary><strong>进阶：</strong>此处使用的 PPO 超参数</summary>

- Actor/Critic 多层感知机（MLP）：`[512, 256, 128]`，指数线性单元（ELU）
- PPO 裁剪：`0.2`；折扣 `gamma=0.99`；GAE `lambda=0.95`
- 每个批次训练 5 个 epoch，划分为 4 个小批次
- 初始动作噪声标准差 `1.0`，熵系数 `0.01`
- 自适应学习率，目标 KL 散度 `0.01`
- 左右对称镜像损失，系数 `0.5`

这些参数共同影响更新稳定性、探索和计算量。不要在一次实验中同时改动其中多项。

</details>

#### 一次迭代做了什么

1. 每个并行环境用当前策略运行 **24 个控制步**。
2. 记录 `(observation, action, reward, terminated, value estimate)`。
3. 收集所有转移样本。在第 1 阶段，每轮为 `500 × 24 = 12,000` 条。
4. 计算优势，并在 GPU 上更新 actor 和 critic。
5. 写入日志，必要时保存检查点，然后开始下一轮。

训练和评估使用 Hydra 参数：

| Hydra 参数 | 含义 |
|---|---|
| `algo.num_envs` | 同时运行的独立仿真数量 |
| `algo.max_iterations` | 采样并更新的循环次数 |
| `algo.save_interval` | 每 N 次迭代保存一个检查点 |
| `training.no_play=true` | 训练结束后不自动回放 |
| `training.play_steps` | 评估时运行多少个 50 Hz 控制步 |
| `training.log_root` | 日志和检查点的根目录 |

### 奖励、域随机化与课程

#### 奖励衡量的是什么

奖励函数把“机器人应该如何表现”转化为每一步的一个标量。策略最大化的是长时域回报：

`total reward = task reward + posture/gait reward − cost of unsafe or jerky behavior`

奖励不是人类示范，也不是成功率。数值 94 并不代表 94% 正确。只有在相同任务和相同奖励定义下，数值才具有可比性。

全向行走不能只奖励前进速度，否则机器人可以靠摔倒后滑行来得分。本任务同时使用多个奖励项：

| 设计目标 | 代表性奖励项 | 权重方向 | 防止的问题 |
|---|---|---|---|
| 跟踪平面速度 | `tracking_lin_vel` | `+2.0` | 忽略 `(vx, vy)`，或只跟踪一个方向 |
| 跟踪偏航角速度 | `tracking_ang_vel` | `+2.0` | 不随偏航指令转向 |
| 保持直立 | `upright` | `+2.0` | 靠倾斜或躺倒来刷速度 |
| 跟踪头部姿态 | `head_pose_tracking` | `+2.0` | 行走时头部不受控 |
| 合理的腿部姿态 | `leg_pose` | `+1.0` | 怪异的关节构型 |
| 合理的腾空时间 | `air_time` | `+3.0` | 拖脚，或没有真正的步态 |
| 足部高度 / 打滑 | `foot_clearance -2.0`, `foot_swing_height -0.25`, `foot_slip -0.1` | 惩罚 | 摆动过高或过低，触地时滑动 |
| 安全与平滑 | 自碰撞 `-1.0`、关节限位 `-1.0`、动作变化 `-0.1` | 惩罚 | 撞到自身、猛撞限位、抖动 |
| 身体稳定性 | 身体角速度 `-0.05`、角动量 `-0.02` | 惩罚 | 上半身剧烈运动 |

跟踪权重过大可能导致步态粗暴。平滑权重过大可能让机器人拒绝移动。要把总奖励、各项奖励、回合长度和回放结合起来看。

#### 域随机化

仿真中的质量、摩擦、传感器和执行器都比真实硬件更理想。域随机化在训练期间为每个环境改变这些条件，使策略适用于一族世界，而不是某一组精确的参数。

本任务随机化以下内容：

- 观测噪声和惯性测量单元（IMU）偏置
- 约 20 ms 的关节速度延迟
- 电池电压、负载压降、指令延迟和执行器摩擦
- 机器人质量和惯量、质心（CoM）、关节初始化以及足部摩擦
- 每 3–6 s 一次的随机推力，让策略练习恢复

目标是提高鲁棒性并缩小仿真到现实的差距。它不能消除模型误差，也不能替代硬件测试、动作限制或急停。

<details>
<summary><strong>进阶：</strong>域随机化与课程的区别</summary>

- **域随机化**回答的是“每个环境是怎样的随机世界？”
- **课程学习**回答的是“难度何时增加？”

本任务会逐步加强动作变化惩罚，扩大头部指令和 CoM 的随机化范围，并提高静止站立指令的比例。课程按环境控制步推进。由于每次 PPO 迭代展开 24 步，配置中的 `12000 steps` 大约相当于 `500 iterations`。提高 `num_envs` 会增加每轮的样本数。但它本身并不会推进单个环境的课程。

</details>

## 快速入门

克隆此仓库，并在 playbook 目录中操作。后续命令在容器内运行，工作目录设为 `assets/`。

<!-- @os:linux -->

### 启动 ROCm 容器

在主机上，从 `playbooks/supplemental/microduck-rl` 运行：

```bash
docker pull rocm/pytorch:rocm7.2.4_ubuntu24.04_py3.12_pytorch_release_2.10.0
docker run --rm -it --name microduck-lab \
  --device=/dev/kfd --device=/dev/dri --group-add video \
  --ipc=host --shm-size=8g \
  -v "$PWD:/workspace/lab" \
  -w /workspace/lab/assets \
  rocm/pytorch:rocm7.2.4_ubuntu24.04_py3.12_pytorch_release_2.10.0 bash
```

打开的 shell 已经位于 `/workspace/lab/assets`。后续所有命令都在这里运行。

此命令使用了 `--rm`，因此退出 shell 时容器会被删除。主机上的 playbook 目录会保留 `assets/microduck_workspace/`、`assets/runs/` 和 `assets/lab-env.sh`。容器内安装的所有内容都会随之删除：下面的 apt 库，以及 `prepare_workspace.py` 安装到 `/opt/venv` 中的 Python 包。

重新启动容器，然后在 `source lab-env.sh` 之前重复执行 apt 命令和 `python3 prepare_workspace.py`。该脚本会保留磁盘上已有的检出内容，并重新安装 Python 包。不要跳过 apt。渲染需要这些库，训练需要这些 Python 包。

在容器内，安装 MuJoCo 用于离屏渲染的库，以及 Git 和虚拟环境：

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

在安装 lab 之前，确认 HIP 可用且至少能看到一个 GPU。

<!-- @test:id=check-rocm timeout=180 -->
```bash
python3 check_rocm.py
```
<!-- @test:end -->

预期结果：表格显示 ROCm / HIP 版本以及至少一个 GPU 名称。如果 HIP 不可用，说明启动容器时没有带上 `/dev/kfd` 和 `/dev/dri`。

### 准备工作区

[`prepare_workspace.py`](assets/prepare_workspace.py) 会检出两个固定版本的仓库，并将 UniLab、MicroDuck 任务和绘图软件包安装到容器的 ROCm Python 中（即上述镜像中的 `/opt/venv`）。它不会重新安装 PyTorch。下载软件包可能需要几分钟。

<!-- @test:id=prepare-workspace timeout=2400 -->
```bash
python3 prepare_workspace.py
```
<!-- @test:end -->

<!-- @setup:id=lab-env command="source lab-env.sh" -->

该脚本会写入 `lab-env.sh`。在之后的每个 shell 中都要 source 它，这样 `microduck-train` 和任务注册表才会在 `PATH` 中：

```bash
source lab-env.sh
```

### 各部分如何协同工作

![软件栈：实验调用 microduck_rl_unilab 任务包，该任务包将任务注册到 UniLab 中。UniLab 驱动 MuJoCo 进行仿真，并驱动 ROCm 上的 PyTorch 进行策略更新](assets/stack.png)

| 项目 | 仓库 | 在本手册中的作用 |
|---|---|---|
| **UniLab** | [`Motphys/UniLab`](https://github.com/Motphys/UniLab) | 并行环境、PPO、日志记录、检查点和回放 |
| **microduck_rl_unilab** | [`rocPAI-Forge/microduck_rl_unilab`](https://github.com/rocPAI-Forge/microduck_rl_unilab) | MicroDuck 资产、执行器模型、观测、奖励、指令、域随机化以及 `microduck_velocity_flat` |

两个项目均采用 Apache-2.0 许可证。UniLab 是通用的训练基座。`microduck_rl_unilab` 是这款机器人的任务。`microduck_rl_tutorial` 负责组织教学资产和参考检查点。它不会重新实现 PPO。

有几个角色容易混淆：

- ROCm 不是 RL 框架。它让 PyTorch 能够在 AMD GPU 上运行。
- PyTorch 不包含 MicroDuck 任务。它负责运行网络和优化器。
- UniLab 不是机器人模型。它负责运行训练和仿真。
- `microduck_rl_unilab` 定义了这款机器人、它的奖励以及任务配置。
- `--sim mujoco` 表示由 MuJoCo 计算机器人动力学。ROCm 上的 PyTorch 负责运行策略和 PPO 更新。

| 组件 | 在容器内的位置 |
|---|---|
| 手册脚本 | `/workspace/lab/assets` |
| ROCm Python | 官方镜像中的 `/opt/venv` |
| MicroDuck 任务 | `/workspace/lab/assets/microduck_workspace/microduck_rl_unilab` |
| 参考检查点和辅助脚本 | `/workspace/lab/assets/microduck_workspace/microduck_rl_tutorial` |
| 训练和评估输出 | `/workspace/lab/assets/runs` |

### 两个策略，两种指标

阶段 1 从零开始训练一个学生策略。阶段 2 加载一个预训练的参考策略。它们的得分采用不同的衡量方式。

| | 阶段 1：你的学生训练 | 阶段 2：提供的参考策略 |
|---|---|---|
| 检查点 | `model_299.pt`，由本手册生成 | `model_950.pt`，来自固定版本的教程仓库 |
| 训练预算 | 500 个环境 × 300 次更新 | 2048 个环境 × 951 次更新，包括方向微调 |
| 每次迭代的样本数 | 12,000 | 49,152 |
| 检查点处的环境步数 | 约 360 万 | **46,743,552** |
| 衡量内容 | PPO 奖励、回合长度和回放视频 | 固定指令六方向选择得分 **81.9 / 100**（seed 123）和回放视频 |

`model_950.pt` 中的 `950` 是从零开始计数的检查点索引。第 0 到第 950 次更新共 **951 次更新**。每次更新在 2048 个环境中各采集 24 步，因此环境步数为 `2048 × 24 × 951 = 46,743,552`。

两者的策略接口相同：actor 观测 **61 维**，critic 观测 **76 维**，动作 **14 维**。在你自己的训练中提高 `algo.num_envs` 和 `algo.max_iterations`，可以看到更大的样本预算会带来什么效果。仅靠这两项设置并不能复现参考配方。

### 环境检查

[`check_env.sh`](https://github.com/rocPAI-Forge/microduck_rl_tutorial/blob/0e515b775273f96af4b45b5eed0db886880d6ccc/scripts/check_env.sh) 会打印实验训练时将使用的 Python、PyTorch、HIP 和软件包版本。请确认 HIP 存在且 `microduck_rl_unilab` 已安装。

<!-- @test:id=check-env timeout=180 setup=lab-env -->
```bash
source lab-env.sh
bash "$LAB_ROOT/scripts/check_env.sh"
```
<!-- @test:end -->

## 冒烟测试（4 个环境 × 2 次迭代）

冒烟测试只运行 2 次迭代。它会检查 ROCm PyTorch、任务注册、MuJoCo 模型、采样、一次 PPO 更新以及检查点写入。它太短，无法学会步态。完整日志会保留在屏幕上，方便你看到各字段名称。

需要关注：

- `Learning iteration 0/2`：当前的训练轮次
- `Mean reward`：近期回合的平均累计奖励。这么早的阶段数值较低是正常的。
- `Mean episode length`：平均存活的控制步数。长度很短通常意味着频繁摔倒。
- `Collection time` / `Learning time`：采样耗时与网络更新耗时的对比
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

成功的标志是：迭代 `1/2` 完成，`ETA` 为 `0:00:00`，并且 `assets/runs/MicroduckVelocityFlat/` 下出现一个新的运行目录。

## 阶段 1 从零开始训练（500 个环境 × 300 次迭代）

完成一次中等规模的 PPO 训练，观察一个正在学习但尚未完成的策略。

| 参数 | 值 | 含义 |
|---|---|---|
| `algo.num_envs` | 500 | 同时运行 500 个独立的 MicroDuck 仿真 |
| `algo.max_iterations` | 300 | 300 轮“采样 24 步，然后更新网络” |
| `algo.save_interval` | 50 | 每 50 次迭代保存一次，这样崩溃也不会让整次训练前功尽弃 |
| `LAB_LOG_EVERY` | 10 | 每 10 次迭代打印一行摘要 |

完整日志会写入 `assets/runs/logs/phase1_500x300.log`。请关注奖励和回合长度的变化趋势。这些指标不会每一行都上升。当日志达到计划的迭代次数且 `ETA` 为 `0:00:00` 时，训练即告完成。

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

一行示例：

```text
[train] iter  299/300 | reward    4.59 | ep  78.59 |  0:03:59 | ETA  0:00:00 | 0.80s/iter
```

| 字段 | 含义 | 如何解读此示例 |
|---|---|---|
| `iter 299/300` | PPO 迭代从 0 开始计数。`299` 是第 300 次采样和更新 | 计划的 300 次迭代已完成 |
| `reward 4.59` | 最近结束的回合的平均累计奖励 | 只能在相同任务和相同奖励下比较 |
| `ep 78.59` | 以控制步数计的平均回合长度 | 在 50 Hz 下即 `78.59 / 50 ≈ 1.57 s`，说明回合仍然提前结束 |
| `0:03:59` | 训练器打印的已用时间 | 本次运行的进度，不是硬件评分 |
| `ETA 0:00:00` | 按最近速度估算的剩余时间 | 运行已结束 |
| `0.80s/iter` | 每次 PPO 迭代的平均耗时 | 训练器的计数器，不是策略质量评分 |

该示例中的已用时间是在一块大得多的 GPU 上测得的。你的 AI Pro R9700 或 Ryzen AI Max+ 运行会花更长时间。请查看你自己的奖励和回合长度。

#### 奖励上升还不够

长期趋势上升是个好兆头。一次凸起或一小段带噪声的波动，并不能证明策略有所改进。PPO 是随机采样的，因此奖励不是单调的。当课程变难时，奖励也可能下降；也可能因为奖励作弊而显得偏高。

请结合以下三项来判断这次运行：

- **奖励趋势**：看几十次迭代的走势，而不是最后一个点
- **回合长度**：以及它是否朝 1000 步的上限（约 20 s）靠近
- **评估视频**：保持直立、跟踪指令，没有明显的打滑、抖动或航向误差

在该示例中，`reward=4.59` 和 `ep=78.59` 表示 300 次迭代的策略学到了一些东西，但回合仍在约 1.57 s 后结束。请使用你自己的数值和你自己的回放。阶段 2 中的参考策略是为了让你看到更强的步态。

> 快速检查：如果下一次运行报告 `ep=750`，先把它换算成秒（`750 / 50 = 15 s`），然后再用奖励曲线和视频来判断跟踪是否真的有所改进。

### 渲染 10 秒回放

训练会进行探索并更新参数。评估会加载检查点、运行策略并写出视频。它不会学习。

渲染在 CPU 上使用 OSMesa。写入视频期间，GPU 利用率可能一直为 0。请等到脚本打印出视频路径。

| 参数 | 含义 |
|---|---|
| `--load-run -1` | 此任务最近一次的训练运行 |
| `training.play_steps=500` | 50 Hz，因此回放时长为 `500 × 0.02 s = 10 s` |
| `training.play_env_num=1` | 一个机器人，近景视角 |
| `training.cam_distance=0.9`, `training.cam_tracking=true` | 让机器人在画面中保持较大且居中 |

[`eval_phase1.py`](assets/eval_phase1.py) 会在运行目录下写入 `play_video.mp4`。训练摘要涵盖所有环境。这段视频是采样得到的一个环境，因此你可以看到姿态、步态、足部打滑和摔倒。

```bash
source lab-env.sh
python3 eval_phase1.py
```

请在主机上播放回放，而不是在容器内。容器没有显示器。在主机上的 playbook 目录中，使用以下任一命令。

`ffplay` 在每台机器上都是同一个播放器。按 `q` 关闭窗口。它随 `ffmpeg` 软件包提供。如果找不到该命令，请运行 `sudo apt install ffmpeg`。

`xdg-open` 会把文件交给桌面的默认应用程序，因此不同机器上的播放器可能不同。该命令会立即返回，并让那个窗口保持打开。它随 `xdg-utils` 软件包提供。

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

### 如何解读这段回放

视频跟随的是使用你的 300 次迭代策略的一个环境。它的初始状态和速度指令由任务采样得到。在这 10 秒内，机器人可能会摔倒、重置并收到另一条指令。

请区分两种情况：

- 如果目标速度接近 0，原地站立或保持平衡可能就是正确的响应。
- 如果有明确的运动指令，而机器人保持不动、只是原地踏步或很快摔倒，说明策略尚未形成可靠的步态。

十秒是这段视频的长度，而不是每个回合的持续时间。机器人可能在视频中重置好几次。300 次迭代的策略并不一定弱。请使用你自己运行得到的奖励、回合长度和回放。

## 阶段 2 预训练参考演示

加载选定的参考检查点，观看一个训练预算大得多的策略。

- 检查点是固定版本的教程检出目录中的 `examples/velocity_flat_demo/model_950.pt`。
- 它使用了 2048 个并行环境和 46,743,552 个环境步，其中包括方向性微调。
- 选择时使用了 32 次试验 × 10 s 的固定指令。前、后、左、右均通过。偏航有所改善，但仍是薄弱方向。
- 训练配方和六个方向的数值位于检查点旁边的 `run_summary.json` 和 `cardinal_eval*.json` 中。

| 参考指标 | 数值 | 如何解读 |
|---|---|---|
| 线性方向 | 4 / 4 通过 | 综合考虑稳定性、符号、误差和跨轴漂移 |
| seed-123 平均得分 | 约 81.9 / 100 | 六方向综合得分，不是 PPO 奖励 |
| seed-123 最差方向 | 约 59.4 / 100 | 当前的瓶颈是偏航 |
| 偏航存活率 | 100% | 10 s 内没有摔倒。这并不意味着偏航角速度准确 |
| 检查点 | `model_950.pt` | 通过检查点扫描选出，而不是“最后保存的文件” |

### 读取参考摘要

[`read_reference_summary.py`](assets/read_reference_summary.py) 会打印选择记录。得分满分为 100。它不是阶段 1 中的 PPO 奖励，这两个数值不在同一尺度上。

<!-- @test:id=read-reference timeout=120 setup=lab-env -->
```bash
source lab-env.sh
python3 read_reference_summary.py
```
<!-- @test:end -->

### 渲染参考策略

[`eval_reference.py`](assets/eval_reference.py) 会加载 `model_950.pt` 并渲染 16 个仿真。每个机器人使用相同的策略，并各自采样前向、侧向和偏航指令。这段视频展示了多种行为。它并不保证每个方向都会出现。

| 参数 | 含义 |
|---|---|
| `--load-run examples/velocity_flat_demo` | 提供的参考检查点 |
| `training.play_steps=200` | 50 Hz，因此 `200 × 0.02 s = 4 s` |
| `training.play_env_num=16` | 16 个机器人，每个都有自己的指令 |
| 默认全景相机 | 拍摄整个群体。每个机器人看起来都比阶段 1 特写中的小 |

帧在 CPU 上渲染。脚本可能需要运行几分钟，期间 GPU 几乎没有活动，直到打印出视频路径。

<!-- @test:id=eval-reference timeout=1800 setup=lab-env -->
```bash
source lab-env.sh
python3 eval_reference.py
```
<!-- @test:end -->

打开打印出的 `play_video.mp4`。将它与阶段 1 的特写进行对比：姿态是否直立，指令方向是否体现在运动中，以及脚是否打滑或步态是否抖动。

在主机上，从 playbook 目录中使用任意一条命令。按 `q` 关闭 `ffplay`。两条命令的区别已在阶段 1 回放部分说明。

```bash
ls -lh assets/microduck_workspace/microduck_rl_tutorial/examples/velocity_flat_demo/play_video.mp4
ffplay -loglevel error assets/microduck_workspace/microduck_rl_tutorial/examples/velocity_flat_demo/play_video.mp4
```

```bash
xdg-open assets/microduck_workspace/microduck_rl_tutorial/examples/velocity_flat_demo/play_video.mp4
```

<!-- @os:end -->

## 阶段 3 如何判断策略是否变好了？

不要仅凭单个奖励数值下结论。请按以下顺序比较阶段 1 和阶段 2：

1. **先看回合长度。** 最大值为 1000 步，约 20 s。回合过短通常意味着摔倒。
2. **回放视频。** 姿态直立，跟随指令速度，没有明显的打滑、抖动或单侧步态。
3. **奖励曲线。** 长期上升、大幅振荡还是出现回退。有噪声是正常的。
4. **训练规模。** 阶段 1 约为 360 万环境步。`model_950.pt` 经过 951 次更新，共 4670 万步。环境数量和迭代次数都发生了变化，因此这体现的是整体规模，而不是针对其中任何一个调节项的严格对照实验。

| 维度 | 阶段 1 学生 `model_299.pt` | 阶段 2 参考 `model_950.pt` |
|---|---|---|
| 来源 | 在本 playbook 中训练 | 固定版本的上游检查点 |
| 并行环境 | 500 | 2048 |
| 训练更新次数 | 300 | 951，包含方向性微调 |
| 环境步数 | 约 360 万 | 46,743,552 |
| 行为 | 早期策略。请使用你自己的视频 | 四个直线方向通过固定指令关卡 |
| 指标 | PPO 奖励和回合长度 | 六方向评分约 81.9/100，不是 PPO 奖励 |

[`compare_runs.py`](assets/compare_runs.py) 会打印这两条记录，并将阶段 1 的奖励曲线和回合长度曲线保存到 `assets/runs/phase1_curves.png`。请在阶段 1 之后运行它。

```bash
source lab-env.sh
python3 compare_runs.py
```

在主机上，从 playbook 目录中使用任意一条命令打开保存的曲线。按 `q` 关闭 `ffplay`。

```bash
ls -lh assets/runs/phase1_curves.png
ffplay -loglevel error assets/runs/phase1_curves.png
```

```bash
xdg-open assets/runs/phase1_curves.png
```

如果文件缺失，请在阶段 1 完成后，在容器内重新运行 `compare_runs.py`。

### 思考题

1. 回合长度越长，是否一定意味着速度跟踪越准确？为什么？
2. 如果只增加存活奖励，机器人可能学会什么作弊行为？
3. 阶段 2 使用的并行环境比阶段 1 多。为什么更高的 `num_envs` 本身并不能证明步态更好？
4. 要严谨地比较 `num_envs`，你会保持哪些条件不变，又会如何使用随机种子？
5. 视频中的哪些症状可能指向奖励或域随机化配置的问题？

<details>
<summary>答案。请先思考，再打开查看。</summary>

**1. 回合越长是否一定意味着跟踪越好？**

不是。它只说明机器人在终止前坚持得更久。它可能站着不动，或者迈很小的步子来避免摔倒。请结合速度跟踪项、回合长度和评估视频一起检查。

**2. 仅有存活奖励会产生什么作弊行为？**

策略可能会僵住不动、蹲伏、僵硬站立或一直迈小碎步，因为这些行为不用行走也能存活。这就是奖励投机（reward hacking）：优化的是指定的分数，而不是预期的行为。

**3. 为什么更高的 `num_envs` 不等于步态得分？**

它只改变每次更新能看到多少个转移样本。步态质量仍然需要从奖励项、回合长度和视频中判断。

**4. 如何公平地比较 `num_envs`？**

固定任务配置、网络、PPO 超参数、硬件和总环境步数。提高 `num_envs` 时，要减少迭代次数，使两组获得相同的样本预算。使用相同的随机种子，报告均值和离散程度，并比较奖励、回合长度和视频。

**5. 视频中的哪些症状表明配置有问题？**

- 持续向一侧倾斜：对称性、指令跟踪或随机化可能偏弱。
- 明显的脚部打滑：脚部打滑惩罚、摩擦或接触模型可能设置不当。
- 高频抖动：动作平滑性惩罚偏弱，或者延迟和噪声的覆盖不足。
- 只会站立：存活奖励相对于任务奖励过强。
- 指令变化后立即摔倒：课程提升得太快，或者指令覆盖范围太窄。
- 微小的仿真变化就让它失效：随机化范围太窄。如果训练始终无法稳定，则范围可能太宽。

这些都只是假设。在修改配置之前，请检查各项奖励并重复评估。

</details>

## 总结

你使用 PPO 从零开始训练了一个 MicroDuck 行走策略，通过指标和回放对它进行了评判，并将它与一个以更大规模训练的参考策略进行了比较。

- RL 通过仿真中的试错来学习控制策略。它不需要为每个状态提供带标签的关节动作。
- PPO 是一种限制更新幅度的 actor-critic 方法。它适合连续动作和大规模并行采样。它并不是适用于所有任务的工具。
- 奖励定义了什么是“好”。它必须涵盖任务、稳定性、步态、安全性和平滑性，你还要提防奖励作弊（reward hacking）。
- `num_envs` 决定每一轮收集多少数据。`max_iterations` 决定运行多少次采样加更新的循环。训练规模并不单由其中任何一个数字决定。
- 域随机化和课程是两回事。前者改变的是世界，后者是随时间改变难度。
- 在仿真中稳定的步态，仍然需要动作限幅、跌倒保护和急停，才能用到真实机器人上。

### 检查你的理解

1. 4 个环境、2 次迭代的冒烟测试验证了什么？
2. 在阶段 1 中，`num_envs=500` 和 `max_iterations=300` 分别控制什么？
3. 在 50 Hz 下，`play_steps=500` 的一次评估有多长？
4. 为什么阶段 2 加载 `model_950.pt`，而不是在这里训练出这个检查点？

<details>
<summary>答案</summary>

1. 它检查 ROCm、任务注册、MuJoCo、一次 PPO 更新以及检查点写入。它太短了，学不出稳定的步态。
2. 它们设定了 500 个并行仿真和 300 轮 rollout 加更新。
3. `500 × 0.02 s = 10 s` 的回放。单个回合可能会更早结束并重置。
4. 参考模型使用了更大的采样预算和方向性微调。加载它可以让你在本手册内比较行为，而不必重复整个训练过程。

</details>

## 后续步骤

`microduck_velocity_flat` 是全向速度跟踪。同一个检出中还包含其他任务：

| 任务 | 训练内容 |
|---|---|
| `microduck_velocity_flat` | 本手册：前向、侧向和偏航速度 |
| `microduck_sprint_flat` | 以前向行走为主，侧向和偏航指令范围更窄 |
| `microduck_velstand_flat` | 行走，以及跌倒后的恢复 |
| `microduck_standup_flat` | 从坐姿、俯卧和仰卧起身，然后进行身体姿态跟踪 |

[任务包 README](https://github.com/rocPAI-Forge/microduck_rl_unilab#readme) 列出了其余任务。每个任务的速度指令、奖励和课程位于：

`assets/microduck_workspace/microduck_rl_unilab/src/microduck_rl_unilab/conf/ppo/task/<task>/base.yaml`

每次只改动一项，然后与本手册中的那次运行进行比较：

- `commands.twist.ranges` 下的 `lin_vel_x`、`lin_vel_y` 和 `ang_vel_z`
- `reward` 下的某一个 `weight`
- 域随机化或课程中的某一个范围

在提高 `num_envs` 和 `max_iterations` 之前，先用同样的 4 × 2 冒烟测试确认新配置。用不止一个随机种子重复实验。在仿真中稳定的步态，仍然需要动作限幅、跌倒保护和急停，才能用到真实机器人上。

## 故障排除

| 现象 | 处理方法 |
|---|---|
| 训练命令长时间没有输出 | 检查 `assets/runs/` 下是否出现了新目录。在容器内运行 `rocm-smi`，确认 GPU 正在工作 |
| 评估结束后没有 `play_video.mp4` | 确认 `--load-run` 指向一个包含 `model_*.pt` 的目录，然后重新运行评估脚本 |
| `check_rocm.py` 中出现 `HIP not available` 或没有 GPU | 使用 `--device=/dev/kfd --device=/dev/dri --group-add video` 重启容器 |
| 启动新容器后出现 `No module named 'unilab'`，或缺少 `ffmpeg` | 之前的容器已被 `--rm` 删除。重新运行 apt 命令和 `python3 prepare_workspace.py`，然后执行 `source lab-env.sh` |
| `microduck-train: command not found` | 在当前 shell 中执行 `source lab-env.sh`。该文件由 `prepare_workspace.py` 创建 |
| 阶段 1 内存不足 | 调低 `algo.num_envs`，重新运行冒烟测试，然后再次启动阶段 1 |
| 参考摘要脚本找不到 `run_summary.json` | 重新运行 `prepare_workspace.py`。参考文件来自固定版本的教程检出 |

## 术语表

| 术语 | 在本手册中的含义 |
|---|---|
| 智能体 | 学习者。在这里指策略网络 |
| 环境 | 接收动作并返回下一个观测和奖励的仿真世界 |
| 观测 | 策略能够读取的信息。它可能带有噪声、存在延迟且不完整 |
| 动作 | 发送给控制器的指令。在这里指 14 维关节目标 |
| 策略 / actor | 将观测映射为动作 |
| critic / 价值 | 预测未来回报，使 actor 能够学习 |
| 奖励 | 每一步的即时反馈。不是成功率 |
| 回报 | 从某一步开始的折扣累积奖励 |
| 回合 | 从重置到跌倒或超时的一次交互 |
| rollout | 用当前策略收集的一段转移 |
| 转移 | 一条 `(observation, action, reward, next observation, done)` 记录 |
| 迭代 | 一轮 rollout 采样加一次 PPO 更新 |
| 检查点 | 训练过程中保存的模型参数 |
| 域随机化 | 随机化仿真条件，使策略不那么脆弱 |
| 课程 | 在训练过程中改变任务或随机化的难度 |
| 仿真到现实 | 将在仿真中学到的策略迁移到真实机器人上 |

<details>
<summary>更多值得探索的思路</summary>

- **GAE。** 根据多步奖励和 critic 估计优势，在偏差与方差之间权衡。
- **PPO 裁剪。** 限制新策略 / 旧策略概率比带来的增益，使单次更新不会跳得太远。
- **镜像损失。** 利用左右对称性，使步态不偏向某一侧。
- **课程。** 在训练过程中改变奖励权重、指令范围或随机化，而不是从第一天起就启用所有随机化。

</details>