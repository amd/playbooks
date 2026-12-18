<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

### Node.js

<!-- @os:windows -->

1. 从 [nodejs.org](https://nodejs.org/en/download/) 下载 Windows 64-bit Installer
2. 运行安装程序并按照提示操作
3. 验证安装：
```cmd
node --version
npm --version
```

> **请确认你的工具支持的版本范围。** nodejs.org 上的当前版本往往比某个工具支持的版本范围更新，
> 安装超出该范围的版本可能会因原生构建或 `EBADPLATFORM` 错误而失败。请使用
> [nvm-windows](https://github.com/coreybutler/nvm-windows) 安装并选择特定版本：
>
> ```cmd
> nvm install 24.10.0
> nvm use 24.10.0
> ```

<!-- @os:end -->

<!-- @os:linux -->

```bash
# Download and install Homebrew
curl -o- https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh | bash

# Download and install Node.js:
brew install node@22

# Verify the Node.js version:
node -v # Should print "v22.22.1".

# Verify npm version:
npm -v # Should print "10.9.4".
```

<!-- @os:end -->

> **注意**：有关更多安装选项和平台，请参阅 [Node.js Downloads](https://nodejs.org/en/download/)。
