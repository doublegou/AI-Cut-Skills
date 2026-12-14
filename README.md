# AI Cut

一个为中文口播、录屏教程和产品实测设计的 [Agent Skill](https://agentskills.io/specification)。让 Codex 从原片里挑出自然的一遍，安排观众先看到什么，再把录屏、原创镜头、旁白和字幕剪到同一条时间线上。

**第一次用可以直接说**

> 用 $ai-cut 先粗剪这期口播。原片在当前目录，重录挑最自然的一遍，第一句之后给演示留四秒。先让我听节奏。

也可以只讨论分镜、只审片，或只改几个指定的镜头。原片只读，工作文件和成片放在当期目录。不会自动发布。

## 安装

仓库中只有 [ai-cut/](ai-cut/SKILL.md) 是可安装的技能。安装后在 Codex 里输入 `$ai-cut`。已安装就直接使用，无需每集重新装一次。

**从当前仓库安装**　已装 Node.js 时，在仓库根目录运行一条 [skills CLI](https://github.com/vercel-labs/skills) 命令。macOS 和 Windows 相同。

```sh
npx -y skills add . -g -a codex --skill ai-cut --copy -y
```

从 GitHub 安装时，把命令里的 `.` 换成 `doublegou/AI-Cut-Skills`。仓库为私有时需要有读取权限。也可请 Codex 的 `$skill-installer` 安装该仓库中的 `ai-cut` 子目录。安装入口遵循 [Codex 的技能发现方式](https://developers.openai.com/codex/skills/)。

**从发行包安装**　解压 `ai-cut-版本号.zip`，把里面的 `ai-cut` 文件夹放进用户目录的 `.agents/skills/`。最终路径是 `~/.agents/skills/ai-cut/SKILL.md`，Windows 对应 `%USERPROFILE%\.agents\skills\ai-cut\SKILL.md`。这种方式可以在没有 Node.js 的电脑上使用。若当前会话未发现技能，重启 Codex。已有本机改动时先比对并保留改过的 references，避免用新版本覆盖个人偏好。

## 第一次剪辑

> 用 $ai-cut 检查这台电脑的环境，推荐一个适合中文口播的模型。我选好后再配齐，先不剪片。

1. **查看配置。** 先查系统、架构、内存、图形设备、可用磁盘和现有工具，不下载。能用的工具会复用。
2. **选模型和 Blender。** 只下载选中的一个 Whisper 模型，显示各档体积和推荐理由。做空间运镜、白模、材质或布光时可以启用 Blender。Mac 和 Windows 都可以选。
3. **补齐依赖。** 同一份 [requirements.txt](ai-cut/requirements.txt) 管理两端的 Python 依赖。引导程序按平台准备 Python 3.11、FFmpeg、ffprobe 和中文字体，用 npm 锁文件安装 Remotion、React、Three.js，必要时补齐浏览器。分阶段显示进度。直接下载的权重和工具按 SHA-256 核验。
4. **试运行。** 实际转写、渲染、核对像素、试编码并回读声画。通过后记住选择。下一次可以直接剪辑。

安装技能只复制轻量文件。第一次补齐运行环境需要联网并使用数 GB 磁盘，具体取决于已有工具、模型和渲染设备。模型、应用程序、浏览器与 `node_modules` 均留在本机。系统与模型选择、命令行、恢复中断和切换模型见 [首次配置](ai-cut/references/setup.md)。

| 系统 | 本机环境 | 渲染 |
| --- | --- | --- |
| macOS · Apple Silicon | `~/Library/Application Support/AI Cut` | 原生 Metal 着色器、Remotion、Blender Cycles |
| Windows · x64 | `%LOCALAPPDATA%\AI-Cut` | Remotion、Blender Cycles，可用时选择兼容 GPU，也可使用 CPU |

Mac 原生着色器需要可用的 Metal 设备与 Apple 命令行开发工具。两端共用内置合成器和剪辑单。第三方工具按各自许可使用，特别留意 [Remotion 的使用条件](https://www.remotion.dev/license)。

## 怎么剪

| 阶段 | 先解决的问题 |
| --- | --- |
| 01–02 [接片与粗剪](ai-cut/references/editorial.md) | Cap、MOV、MP4 或混合轨道里，哪条人声、哪一次操作和哪个画面该对齐？ |
| 03 [导演构思](ai-cut/references/direction.md) | 观众需要亲眼看见哪个变化？最难的一段先做带声样片。 |
| 04 [取材与原创](ai-cut/references/assets.md) | 哪些地方必须用实证，哪些地方适合原创图、交互动效、程序化镜头或三维？ |
| 05 [镜头与合成](ai-cut/references/camera.md) | 运镜如何接住视线？怎样留出读字时间，用光和[色彩与排字](ai-cut/references/finish.md) 引导焦点？ |
| 06 [声音与字幕](ai-cut/references/sound.md) | 哪些动作需要声音？口播默认保持人声清楚，给作品本身留出声场。 |
| 07–08 [审片、返修与交付](ai-cut/references/review.md) | 实看实听，定位切点、隐私、结果帧和字幕问题。局部改动核对未授权变动。 |

工具用法与剪辑单格式见 [本地工具与剪辑单](ai-cut/references/engine.md)。自动检查提供可定位的证据，创作选择仍要看真实成片。只运行自己编写或已审阅的前端入口与 Blender 脚本。

**经验怎么留下来**　先交片。用户明确确认整期定稿之后，再对照目标、反馈、历次修改和最终画面做一次整体复盘。剔除已有规则与单期特例，把有新价值的观察、适用边界、建议措辞和修改位置给用户选择。仅将获准的条目合并到本机对应主题的指南中。不建逐期档案，不带入项目隐私。

## 维护与发行

- `ai-cut/` 可单独复制。只有它随技能安装。`tests/` 存放测试和打包脚本，测试使用现场生成的短素材。
- 配置好环境后，用该环境中的 Python 3.11 运行 `python -B -X utf8 -m unittest discover -s tests -v`。确保能在 PATH 中找到配套的 ffmpeg 和 ffprobe。
- 运行 `python -B tests/package_skill.py`，在 `dist/` 生成一个 ZIP 与对应的 SHA-256 文件。打包只收录审核过的文本源文件。版本取自 [SKILL.md](ai-cut/SKILL.md)。
- 运行 `python -B tests/accept_release.py dist/ai-cut-1.0.0.zip` 可在独立临时目录验证对应版本，会联网安装 tiny 和 Blender，完成检查后清理临时环境。Windows 验收脚本使用 PowerShell 7。
- [双系统验证配置](.github/validate.yml) 暂未启用。使用有工作流写入权限的账号将文件移至 `.github/workflows/validate.yml` 并推送即可启用。工作流只构建一次，在 macOS arm64 和 Windows x64 上检查同一份压缩包。两边通过后生成 `ai-cut-mac-windows` 产物。仅在手动选择匹配的版本标签并勾选 `draft` 时创建 GitHub Release 草稿。发布仍由维护者决定。
