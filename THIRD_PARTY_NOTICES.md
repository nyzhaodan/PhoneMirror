# 第三方组件声明

本程序分发时捆绑了下列第三方组件，其版权归各自作者所有。

## scrcpy

- 项目：https://github.com/Genymobile/scrcpy
- 许可：Apache License 2.0
- 用途：安卓屏幕采集、H.264/H.265 编码、输入注入、窗口渲染
- 文件：`tools/scrcpy/scrcpy.exe`、`tools/scrcpy/scrcpy-server`、`tools/scrcpy/SDL3.dll` 等

## Android SDK Platform Tools（adb）

- 项目：https://developer.android.com/tools/releases/platform-tools
- 许可：Apache License 2.0
- 用途：设备发现、USB/无线连接、ADB 命令执行
- 文件：`tools/scrcpy/adb.exe`、`adbwinapi.dll`、`adbwinusbapi.dll`

## Qt for Python（PySide6）

- 项目：https://doc.qt.io/qtforpython/
- 许可：LGPL v3（打包时采用动态链接形式）
- 用途：界面框架

## Python

- 项目：https://www.python.org/
- 许可：PSF License
- 用途：运行时（由 PyInstaller 打包进 exe）

Apache License 2.0 全文见 https://www.apache.org/licenses/LICENSE-2.0
LGPL v3 全文见 https://www.gnu.org/licenses/lgpl-3.0.txt

