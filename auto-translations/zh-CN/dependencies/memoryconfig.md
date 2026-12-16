<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

<!-- @os:windows -->
### 安装 AMD Software: Adrenalin Edition

从 [amd.com/en/products/software/adrenalin.html](https://www.amd.com/en/products/software/adrenalin.html)
下载并安装最新版 **AMD Software: Adrenalin Edition**。

> **注意:** 安装程序可能不会创建“开始”菜单快捷方式。如果找不到它,
> 请从以下路径手动启动:
> `C:\Program Files\AMD\CNext\CNext\RadeonSoftware.exe`。

<!-- @test:id=adrenalin-installed-windows timeout=60 hidden=True continue_on_error=true -->
```powershell
if (Test-Path "C:\Program Files\AMD\CNext\CNext\RadeonSoftware.exe") {
  Write-Host "OK: AMD Software Adrenalin Edition is installed"
} else {
  Write-Error "RadeonSoftware.exe not found at C:\Program Files\AMD\CNext\CNext"
  exit 1
}
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @os:linux -->
<!-- @test:id=gpu-visible-linux timeout=60 hidden=True continue_on_error=true -->
```bash
if command -v rocminfo >/dev/null 2>&1 && rocminfo | grep -q gfx; then
  echo "OK: GPU visible to ROCm"
else
  echo "GPU not visible via rocminfo" >&2
  exit 1
fi
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @device:halo_box,halo,grgh,stx,krk -->
### 进阶:增加 GPU 内存(可选)

你可能需要增加分配给 GPU 的内存,才能运行某些较大的
模型或更长的上下文。这些设备采用统一内存——GPU 共享
系统 RAM——因此这意味着让 GPU 从该共享池中占用更多内存。请为
操作系统保留大约 20% 的系统 RAM。此步骤为可选;
默认分配足以满足大多数工作负载。

<!-- @os:windows -->
在 Windows 上,在 **AMD Software: Adrenalin Edition** 中调整内存:打开它并
前往 **Performance → Tuning → AMD Variable Graphics Memory**。设置你需要的
值,然后重启使更改生效。

<p align="center">
  <img src="/api/dependencies/assets/memory-config/adrenalin_vram_new.png" alt="AMD Software Adrenalin Edition — AMD Variable Graphics Memory panel" width="600"/>
</p>

> **备用方法(BIOS)。** 如果你的系统在 Adrenalin 中未显示 Variable Graphics
> Memory 选项(部分 OEM 系统会将其隐藏),请改为在系统 BIOS/UEFI 中设置 **UMA Frame
> Buffer Size**:重启,进入设置界面(通常按
> **Del**、**F2** 或 **Esc**),找到 **UMA Frame Buffer Size**——也可能标为
> *Integrated Graphics* 或 *dedicated GPU memory*,通常位于 **Advanced** 或
> **AMD CBS → NBIO Common Options** 下——将其设置为你需要的大小,保存并
> 重启。菜单名称因厂商而异,部分 BIOS 也不提供该选项。
<!-- @os:end -->

<!-- @os:linux -->
<!-- @device:halo_box -->
在 AMD Ryzen™ AI Halo 上,在预装的
**AMD Ryzen™ AI Developer Center** 中调整共享内存:打开它,进入 **Settings** 选项卡,在
**Graphics Performance Settings** 下调高 **Shared Video Memory** 滑块。
点击 **Apply Changes** 并重启使更改生效。

<p align="center">
  <img src="/api/dependencies/assets/memory-config/linux_mem_new.png" alt="AMD Ryzen AI Developer Center — Graphics Performance Settings with Shared Video Memory slider" width="600"/>
</p>
<!-- @device:end -->

<!-- @device:halo,grgh,stx,krk -->
在 Linux 上,调高共享 **GTT/TTM** 池,使 GPU 能够映射更多系统内存。
AMD 建议在 BIOS 中将专用 VRAM 设置为最小值(0.5 GB),以便
将最大容量用作共享内存。

1. 安装 `amd-debug-tools` 辅助工具:

   ```bash
   sudo apt install pipx
   pipx ensurepath
   pipx install amd-debug-tools
   ```

2. 查询当前的共享内存上限:

   ```bash
   amd-ttm
   ```

3. 调高上限(数值以 GB 为单位——选择一个为操作系统留出余量的大小):

   ```bash
   amd-ttm --set <NUM>
   ```

4. 重启使更改生效。

> **注意:** `amd-ttm` 是当前使用的工具;该功能最终将移植到
> `amd-smi`。
<!-- @device:end -->
<!-- @os:end -->

<!-- @device:end -->