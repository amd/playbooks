<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

### LM Studio

<!-- @os:windows -->

<!-- @device:halo_box -->
LM Studio 可以从 **AMD Ryzen™ AI Developer Center** 安装。前往 **Updates** 选项卡，如果尚未安装 LM Studio，请进行安装。

如果你的系统带有预装模型，请前往 Settings > General > Models Directory，然后将路径更改为 `C:\Users\Public\models`

<p align="center">
  <img src="/api/dependencies/assets/lmstudio_windows_directory.png" alt="Adding pre-installed models to LM Studio" width="600"/>
</p>
<!-- @device:end -->

<!-- @device:halo,grgh,stx,krk,rx7900xt,rx9070xt,r9700 -->
1. 从这里下载安装程序：[https://lmstudio.ai/download](https://lmstudio.ai/download)
2. 安装。 
<!-- @device:end -->

> **模型：** 如果你的系统出厂时已预装本实战手册所用的模型，请将 LM Studio 指向上述预装模型目录以使用该模型。否则，请先从 LM Studio 的 **Discover** 选项卡（搜索图标）下载模型，然后再继续。

> 提示：安装完成后，请启动一次 LM Studio 以初始化 CLI（`lms`）。

<!-- @test:id=lmstudio-cli-windows timeout=60 hidden=True -->
```powershell
lms --help
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux -->
> 注意：你可以选择安装 .deb 或 AppImage。 
1. 从这里下载 AppImage：[https://lmstudio.ai/download?os=linux](https://lmstudio.ai/download?os=linux)
2. 运行 `sudo apt install libfuse2`  
3. 运行 `cd ~/Downloads`  
4. 运行 `chmod +x LM-Studio-*.AppImage`  
5. 运行 `./LM-Studio-*.AppImage`  
> 提示：安装完成后，请启动一次 LM Studio 以初始化 CLI（`lms`）。

<!-- @device:halo_box -->
如果你的系统带有预装模型，请前往 Settings > General > Models Directory，然后将路径更改为 `/var/cache/models`。

<p align="center">
  <img src="/api/dependencies/assets/lmstudio_linux_directory.png" alt="Adding pre-installed models to LM Studio" width="600"/>
</p>
<!-- @device:end -->

> **模型：** 如果你的系统出厂时已预装本实战手册所用的模型，请将 LM Studio 指向上述预装模型目录以使用该模型。否则，请先从 LM Studio 的 **Discover** 选项卡（搜索图标）下载模型，然后再继续。

<!-- @test:id=lmstudio-cli-linux timeout=60 hidden=True -->
```bash
lms --help
```
<!-- @test:end --> 
<!-- @os:end -->