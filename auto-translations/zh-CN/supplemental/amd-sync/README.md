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

# 使用 AMD Sync 进行远程开发

## 概述

**AMD Sync** 可将你的笔记本电脑变成 AMD Ryzen™ AI Halo 的远程驾驶舱。无需手动配置 SSH、密钥和 IDE — 只要安装 AMD Sync，即可一键访问 Ryzen AI Halo 上的远程终端、VS Code、JupyterLab 以及实时 GPU/CPU/内存仪表板。

你的本地机器保持熟悉的使用体验；所有命令、笔记本和模型都在 Ryzen AI Halo 上运行。

> **提示**：本页面将包含 AMDSync 的所有最新更新。 

## 你将学到什么

- 在 Ryzen AI Halo 上启用 SSH，并通过 AMD Sync 连接到它
- 一键启动连接到 Ryzen AI Halo 的 VS Code、终端、JupyterLab 和实时指标
- 使用 AMD Sync 的托管项目文件夹来组织远程工作

---

## 核心概念

AMD Sync 分为两端：**客户端**（你的笔记本电脑，运行 AMD Sync 应用）和**服务器**（Ryzen AI Halo，运行 SSH 服务器，AMD Sync 通过隧道与其连接）。你从 AMD Sync 启动的所有内容 — VS Code、终端、笔记本 — 都在本地打开，但在 Ryzen AI Halo 上执行。

> **支持的客户端：**Windows 11 和 Linux。不支持 macOS。

---

## 步骤 1 — 在 Ryzen AI Halo 上启用 SSH


> **注意：**在 Windows 上，Ryzen AI Halo 出厂时 SSH 服务器*默认关闭*。在 Linux 上，SSH 服务器*默认开启*。

1. 在 Ryzen AI Halo 上，打开 **AMD Ryzen™ AI Developer Center**。
2. 转到**远程**选项卡。
3. 将 **SSH 服务器**切换为开启状态。
4. 记下**服务器信息**下显示的 **IP 地址**、**端口**和**用户名** — 你需要将它们粘贴到 AMD Sync 中。

<div align="center" style="max-width: 450px; margin: 1.5rem auto;">
  <img src="assets/halobox_remote_tab.png" alt="AMD Ryzen AI Developer Center Remote tab showing SSH Server toggle and Server Information"/>
</div>

> **注意：**这是适用于 Windows 的 AMD Developer Center。Linux 版本的界面可能有所不同，但远程功能类似。

> **提示：**AMD Sync 要求输入的是该用户的**操作系统登录密码**，而不是 Developer Center 中的密码。

---

## 步骤 2 — 在客户端上安装 AMD Sync

AMD Sync 可在 Windows 11 和 Linux 上运行。下载适用于你的操作系统的安装程序，然后按照以下步骤操作。安装完成后，在**开始使用**界面上点击**接受并安装** — 完成后 AMD Sync 会自动启动。

### Windows

[下载 AMDSyncInstaller.exe](https://drivers.amd.com/drivers/amd-sync/windows/amdsyncinstaller.exe)

1. 双击 `AMDSyncInstaller.exe`。
2. 点击**接受并安装**。

> 如果 Windows 防火墙弹出提示，请允许 AMD Sync 访问网络，以便它能够通过 SSH 连接到 Ryzen AI Halo。

### Linux

点击链接下载你偏好的格式：

| 格式 | 下载 | 安装命令 |
|--------|----------|-----------------|
| `.deb` | [AMDSyncInstaller.deb](https://drivers.amd.com/drivers/amd-sync/linux/amdsyncinstaller.deb) | `sudo apt install ./amdsyncinstaller.deb` |
| `.rpm` | [AMDSyncInstaller.rpm](https://drivers.amd.com/drivers/amd-sync/linux/amdsyncinstaller.rpm) | `sudo rpm -i ./amdsyncinstaller.rpm` |
| `.AppImage` | [AMDSyncInstaller.AppImage](https://drivers.amd.com/drivers/amd-sync/linux/amdsyncinstaller.AppImage) | `chmod +x ./amdsyncinstaller.AppImage && ./amdsyncinstaller.AppImage` |

> **注意：**Ubuntu App Center 可能会将本地打开的 `.deb` 标记为*“可能不安全”。*这是针对任何第三方本地安装程序的标准警告。如果双击 `.deb` 失败，请使用上面的终端命令。

---

## 步骤 3 — 连接到你的 Ryzen AI Halo

首次启动时，AMD Sync 会显示**添加远程设备**表单。使用 Developer Center 的**远程**选项卡中的值填写该表单。

<div align="center" style="max-width: 450px; margin: 1.5rem auto;">
  <img src="assets/connect_device.png" alt="AMD Sync Add a Remote Device form"/>
</div>

| 字段 | 说明 |
|-------|-------|
| **设备名称***（可选）* | 一个易于识别的标签，例如 `Ryzen AI Halo`。默认为 `Device 1`、`Device 2`…… |
| **主机名或 IP** | 来自“远程”选项卡 |
| **SSH 端口** | 来自“远程”选项卡（仅限数字） |
| **用户名** | 你在 Ryzen AI Halo 上的操作系统账户名 |
| **密码** | 你的操作系统登录密码 — 输入时会以掩码显示 |

点击**添加设备**。短暂的加载界面之后，你将看到**“连接成功”**并进入主视图，主视图常驻于你的系统托盘中。点击窗口以外的区域即可将其关闭；AMD Sync 会保持运行，只需点击一下即可再次打开。

> **如果连接失败，**AMD Sync 会返回表单并保留你填写的值。常见原因包括 Ryzen AI Halo 上的 SSH 被禁用、密码错误，或两台设备处于不同的网络中。

---

## 步骤 4 — 启动你的第一个远程工具

主视图提供五个一键式组件 — 无论客户端和 Ryzen AI Halo 运行的是哪种操作系统，这些组件均可使用。

<div align="center" style="max-width: 450px; margin: 1.5rem auto;">
  <img src="assets/homepage_after_connect.png" alt="AMD Sync home view with Directory dropdown and launchers"/>
</div>

| 组件 | 功能 |
|-----------|--------------|
| **目录** | 选择 Ryzen AI Halo 上的文件夹，VS Code、终端和 JupyterLab 将在该文件夹中打开。默认为托管的 `Documents/AMD_Sync` 工作区。 |
| **VS Code** | 在本地打开 VS Code，并通过 SSH 隧道连接到所选文件夹。 |
| **终端** | 打开一个通过 SSH 连接到 Ryzen AI Halo 的本地终端，并位于所选文件夹中。 |
| **JupyterLab** | 启动一个通过 SSH 连接到 Ryzen AI Halo 的笔记本项目，范围限定在所选文件夹内。 |
| **实时指标** | 实时查看 Ryzen AI Halo 上的 GPU、内存和 CPU 使用率。 |

### 试用 VS Code

首次启动时，请试试 **VS Code**。以下说明适用于 Linux，但 Windows 上的体验类似。

1. 将**目录**保留为默认的 `~/Documents/AMD_Sync`。
2. 点击 **VS Code**。
3. AMD Sync 会在 Ryzen AI Halo 上创建 `Documents/AMD_Sync/Project_1`，并在本地打开 VS Code，通过隧道连接到该文件夹。

现在，你正在使用本地的 VS Code 配置编辑位于 Ryzen AI Halo 上的文件。创建 `helloworld.py`，添加 `print("hello world")`，打开集成终端（`` Ctrl + ` ``），然后运行它：

<div align="center" style="max-width: 620px; margin: 1.5rem auto;">
  <img src="assets/vscode.png" alt="VS Code SSH-tunneled into Project_1 on the Ryzen AI Halo, running helloworld.py"/>
</div>

状态栏显示 **SSH: Linux** — 这证明你的代码运行在 Ryzen AI Halo 上，而不是你的笔记本电脑上。

### 试用终端

点击 **终端**，无需离开键盘即可通过 SSH 进入同一文件夹。

<div align="center" style="max-width: 620px; margin: 1.5rem auto;">
  <img src="assets/terminal.png" alt="Local terminal SSH-connected to the Ryzen AI Halo in ~/Documents/AMD_Sync"/>
</div>

在 Windows 上，默认终端是 **PowerShell** — 如果你愿意，可以从设置菜单切换到 **Windows 命令提示符**。在 Linux 上，AMD Sync 使用你的默认系统终端。

---

## 目录的工作原理

**目录** 下拉菜单是 AMD Sync 中最重要的控件 — 它决定了你启动的每个工具在 Ryzen AI Halo 上的落脚位置。

- **`~/Documents/AMD_Sync`（默认）** — 从这里启动 VS Code 或 JupyterLab 会自动创建一个全新的项目文件夹（VS Code 为 `Project_1`、`Project_2`……；JupyterLab 为 `Notebook_Project_1`、`Notebook_Project_2`……）。
- **现有项目文件夹** — `AMD_Sync` 的任何直接子文件夹（包括你在 Ryzen AI Halo 上手动创建的文件夹）都会出现在下拉菜单中。你上次使用的文件夹会成为下次的默认选项。
- **自定义路径** — 输入任意绝对路径，即可打开 Ryzen AI Halo 上其他位置的文件夹。AMD Sync 只会*打开*它 — 不会在 `AMD_Sync` 之外创建文件夹，并且自定义路径不会在会话之间保存。

如果自定义路径无法使用，AMD Sync 会告诉你原因：语法无效、文件夹不存在，或者路径指向的是文件。

---

## 实时指标和 JupyterLab

- **实时指标** — 实时显示 GPU、内存和 CPU 使用情况的仪表板。这是确认远程训练任务确实在使用硬件的最快方式。
- **JupyterLab** — 一个通过 SSH 连接到 Ryzen AI Halo 的完整笔记本项目，自带集成终端，无需离开界面即可混合使用笔记本单元格和 shell 命令。

---

## 设置和多台设备

**设置** 菜单有三个选项卡：

| 选项卡 | 涵盖内容 |
|-----|----------------|
| **设备** | 列出你成功连接过的每一台 Ryzen AI Halo。可重新连接、编辑凭据或添加新设备。 |
| **信息** | 文档和论坛支持的链接。 |
| **自定义** | 调整应用在桌面上的位置、切换终端类型（仅限 Windows），以及检查 AMD Sync 更新。 |

<div align="center" style="max-width: 450px; margin: 1.5rem auto;">
  <img src="assets/customize_tab.png" alt="AMD Sync Settings menu Customize tab"/>
</div>


- **终端类型（Windows）** — 在 **PowerShell**（默认）和 **Windows 命令提示符** 之间选择。
- **终端类型（Linux）** — 仅可使用默认系统终端。
- **应用更新** — 你可以在此选项卡中直接从界面内检查并安装新版 AMD Sync；无需单独的更新程序。

> 设备只有在首次连接成功后才会出现在 **设备** 下，因此失败的尝试不会让列表变得杂乱。

---

## 故障排除

- **连接立即失败** — 确认已在开发者中心的 Ryzen AI Halo **远程** 选项卡中启用 SSH 服务器。
- **密码错误提示** — 请使用你在 Ryzen AI Halo 上的 **操作系统登录密码**，而不是从开发者中心获取的密码。
- **VS Code 按钮没有反应** — 从 [code.visualstudio.com](https://code.visualstudio.com) 在你的客户端计算机上安装 VS Code。
- **AMD Sync 托盘图标缺失（Linux/GNOME）** — 安装并启用 AppIndicator 扩展。
- **`.deb` 无法从文件管理器打开** — 在终端中使用 `sudo apt install ./AMDSyncInstaller.deb`。
- **每次启动都重新出现设置向导（Linux）**：解锁你的登录密钥环，或使用 `--password-store=gnome-libsecret` 启动，然后重新完成一次设置。

---