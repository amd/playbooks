<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

### 安装 uv

[uv](https://docs.astral.sh/uv/) 是一个快速的 Python 包/环境管理工具。它提供了一个托管的 Python 解释器，并负责安装依赖项。

<!-- @os:linux -->
使用官方脚本安装 uv：

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

`uv` 会安装到 `~/.local/bin`；请确保该目录已加入你的 `PATH`。

<!-- @test:id=uv-installed-linux timeout=120 hidden=True -->
```bash
export PATH="$HOME/.local/bin:$PATH"
uv --version
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:windows -->
使用官方脚本安装 uv：

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Windows 默认禁用脚本执行，因此需要使用 `-ExecutionPolicy ByPass`。

打开一个新终端以使更新后的 `PATH` 生效，或者在当前会话中刷新它：

```powershell
$env:Path = [System.Environment]::GetEnvironmentVariable('Path','User') + ';' + [System.Environment]::GetEnvironmentVariable('Path','Machine')
```

<!-- @test:id=uv-installed-windows timeout=120 hidden=True -->
```powershell
uv --version
```
<!-- @test:end -->
<!-- @os:end -->