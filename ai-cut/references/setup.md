# 首次配置

先定位 [AI Cut](../SKILL.md) 所在目录。这里只有一套剪辑环境，每个项目共用。先讨论、写分镜、做定稿复盘，都无需初始化。

## 只读检查

令 `SKILL` 为本技能目录的绝对路径。引导脚本优先复用已建的环境，系统里有可用的 Python 时也可以直接执行 `python -X utf8 -B "$SKILL/cut" setup --plan --json`。下文的 `cut` 代指同一入口，保留参数、引号与当前工作目录。

macOS 上用原生 Apple Silicon 终端。

```sh
sh "$SKILL/scripts/start.sh" setup --plan --json
```

Windows x64 上用 PowerShell。

```powershell
& "$SKILL\scripts\start.ps1" setup --plan --json
```

- 检测不创建环境、不下载。读 `host`、`found`、`models`、`recommended`、`model`、`blender`、`ready`。已就绪直接开工，复用上次的选择。每次不必重复跑完整试渲染。
- 机器没有可用的 Python 时，引导脚本会提示并以 2 退出。先向用户说明需要下载私有 uv 和 Python 3.11。接受后用同一脚本运行 `setup` 进入终端向导；在无终端的会话中先取得选择，再执行带具体参数的 `setup --yes`。不要用管理员权限或改变系统执行策略。
- 当前自动安装覆盖 macOS arm64、Windows x64。架构不符先确认进程是否在模拟运行。已有环境能完成的局部工作可以继续，说明无法验证的能力。

## 让用户选一次

在对话中简短说清会复用什么、补齐什么、空间余量、推荐理由和模型下载量。显示可选项，提供直接接受推荐、另选模型和稍后再装的空间。Blender 档位独立选择，做产品布光、白模、真实空间镜头时建议启用。说明默认会补齐缺失的转写、编码、字体、Remotion、Three.js 和渲染浏览器。若用户已明确同意某个方案，直接照办。用户暂缓时保留现状。

| Whisper | 权重约 | 适用场景 |
| --- | ---: | --- |
| tiny | 76 MB | 试通流程 |
| base | 145 MB | 资源紧张，粗听 |
| small | 484 MB | 日常转写，兼顾占用 |
| medium | 1.53 GB | 多语言素材 |
| large-v3-turbo | 1.62 GB | 中文口播优先考虑 |
| large-v3 | 3.09 GB | 接受更高占用与耗时，精校复杂素材 |

推荐依据是内存和剩余空间。表中仅含单个模型，依赖、安装临时文件和代理另占空间。空间明显不足时先换到空间充足的专用目录，再执行。只取选中模型，数字、专名仍须核听。已有官方同名权重可通过 `--weights "/路径/base.pt"` 指定或复用本地 Whisper 缓存，校验匹配才使用。

## 安装与进度

交互终端用 `cut setup`。对话环境根据刚才的选择运行，例如以下两种互斥的组合只执行其中一种。

```sh
sh "$SKILL/scripts/start.sh" setup --yes --model large-v3-turbo --blender install
```

```powershell
& "$SKILL\scripts\start.ps1" setup --yes --model small --blender skip
```

Windows 的 `--torch auto` 尝试适配 NVIDIA 驱动，未匹配可用 `--torch cpu`。Mac 的原生着色器使用 Metal 和 Apple 命令行开发工具，Blender Cycles 独立选择可用设备。两端都能使用相同的剪辑单、Remotion 和 Blender 入口。第三方渲染工具按各自许可使用，参阅 [Remotion 许可](https://www.remotion.dev/license)。

跟随六步输出，报告实际所处阶段、复用项、已传字节、总量或子进程完成的包数。未知总量时只报告已完成部分。不要把单个下载的百分比当整套进度。中断后用相同命令重试，保留已核对文件和可续传部分。不要取消校验。下载时无需上传任何素材。

安装结束会试编码、回读、检查中文字形与响度、短输入转写并渲染检查帧。自动选择的 Blender 设备未通过时，再用 CPU 实际试渲。若 CPU 可用，记住这次回退并明确告诉用户。仅在所选能力通过后保存选择。按实际结果说明已通过项和未测项。用 `cut doctor --smoke` 复测全部已选能力，用 `cut doctor --need remotion --smoke` 等定位单项故障。自检只运行随包检查片段。项目中的脚本、表达式和前端入口需要先检查再执行。

## 换模型、修复或迁移

- 用 `cut setup --plan --model small` 预览。选定后运行 `cut setup --yes --model small`，沿用之前的 Blender 选择。单用 `--blender install` 或 `--blender skip` 也会沿用原模型。切换时保留旧权重。
- 默认用户目录为 macOS 的 `~/Library/Application Support/AI Cut` 或 Windows 的 `%LOCALAPPDATA%\AI-Cut`。用 `AICUT_HOME` 指定技能和素材目录之外的专用绝对路径。不要指向项目根、系统 Python 或家目录。换设备后重新安装依赖，不要直接搬运虚拟环境。
- 找不到浏览器可指定 `REMOTION_BROWSER_EXECUTABLE`，Blender 用 `AICUT_BLENDER` 指向具体可执行文件。前端模块损坏时在已选的安装命令后加 `--repair` 重建私有依赖。用 `--plan` 复核。若受网络或设备限制，保留诊断和可继续的部分，不虚报渲染成功。
