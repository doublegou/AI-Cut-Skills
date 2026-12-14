# 本地工具与剪辑单

按需读 [开工](#开工)、[声画节奏](#声画节奏)、[人声和源时间](#人声和源时间)、[剪辑单](#剪辑单)、[预演与交付](#预演与交付) 和 [原创镜头](#原创镜头)。主流程见 [AI Cut](../SKILL.md)。以下在**当期项目目录**执行。`CUT` 是技能目录里的可执行文件，勿调用系统的同名文本命令。传本地文件名，空格和中文用引号保护。每个子命令带 `--help`。

## 开工

```sh
CUT="/path/to/ai-cut/cut"  # 换为实际位置。Windows 用 python 调用同一文件
"$CUT" doctor --need edit qc --target "$PWD" --smoke
"$CUT" probe "src/口播.mov" "src/补录.cap" "src/作品.mp4" -o inventory.json
```

- 新安装时先用 `cut setup --plan --json`，按 [首次配置](setup.md) 完成准备。环境和项目互相独立。以下命令假设当前工作目录是当期目录，使用 `cut` 的绝对路径。Windows PowerShell 用 `python -X utf8 "$CUT" <命令>` 或对应的启动脚本。
- `doctor` 默认按已验收的环境检查。用 `--need edit qc` 等参数缩小故障定位范围。查看 `requiredIssues` 和各项详情，按当期素材、代理、中间层与完整编码估算所需空间。`--smoke` 试编码并回读 BT.709 标签、中文字体、黑场、综合响度与真峰值。对 `asr` 核验权重并做一次短输入推理，可用 `--model 本地.pt` 指定。对 `metal`、`remotion`、`blender` 实际渲染并核对像素。`--project 其他前端路径` 只查模块版本及浏览器，不执行外部项目。
- `probe` 接多个文件或目录。目录递归，跳过隐藏项、符号链接、代码和若干文档类型。优先识别含 `recording-meta.json` 的工程分段，再盘点其媒体。核对 `bundles`、`assets`、`sidecars_or_projects`、`warnings`。开头包时间仅提示可能的 VFR，不能代替完整解码。未知工程、网络地址、播放列表、嵌套项目先处理成可用的本地素材。
- 输出清单可能含本机绝对路径、对白和光标位置。放在当期私有工作目录，勿直接公开。原件只读。`probe`、`voice`、`align`、`study`、`qc` 可刷新同类 JSON，所以编辑过的转写要另存。

## 声画节奏

```sh
"$CUT" study src/参考.mp4 --start 3 --length 12 --hz 30 -o audit/参考.json
"$CUT" study out/film.mp4 --report out/film.cut.json --chart audit/节奏.jpg -o audit/节奏.json
```

`study` 可分析获准使用的本地参考、粗剪或成片。仅给分析图使用已脱敏素材。图中抽帧、颜色分布、画面变化和声音共用一条时间轴。带同版 `--report` 时同时画出工程边界。画面切点可能在一个工程镜头内部，声音也可能跨切点。看 `possible_cuts`、`possible_flash` 后回放确认。缓慢叠化、相似背景或强运动会漏报或误报。变化值无法推断摄影机速度，声音峰值不等于语言重音。用 `--track` 选声轨，`--region 0.22 0.05 0.75 0.72` 可单测指定归一化区域，**图中取样仍是全幅**。长片分段做，记录起止秒数。

## 人声和源时间

```sh
"$CUT" sync src/camera.mov src/mic.wav --guess 0 --search 4 --points 9
"$CUT" voice src/mic.wav --language zh --terms "Codex，Remotion" -o takes.json
"$CUT" voice src/mic.wav --srt src/核听.srt -o timed.json
"$CUT" voice src/camera.mov --pauses-only -o pauses.json
```

三种 `voice` 用法按需选一种。`--start`、`--length` 单位为秒，输出的时间仍对应原件。`--track 0` 指文件内第一个音频流。自动转写用配置时选中的模型。单次可用 `--model` 指定匹配官方摘要的本地权重。Windows 有可用的 CUDA 构建、驱动和显卡时自动使用 CUDA，其余用 CPU。显存不足可用 `--device cpu`，或选择小一档模型。Mac 上 Metal 动画和转写是独立能力。导入 SRT 要和音源同一时钟。`lines[].words` 是源起秒、止秒、词、置信度。结合 `listen`、`possible_retake`、`possible_restart`、`long_word_over_gap`、`pause_candidates` 核听。`--threshold` 为 dBFS，`--min-pause` 默认 0.95 秒。`proposed_remove_sec` 已留两侧呼吸，仍需按语意修订。

有稿子时，可把独立转写与稿子对照。UTF-8 正文或 Markdown 按意群断句，标题单独一行以井号起头。也可比对 SRT。

```sh
"$CUT" align takes.json src/口播稿.md -o map.json
# 成片后，用最后的人声分轨独立转写。只有相同时钟才能加 --timed
"$CUT" voice out/film.voice.wav --language zh -o heard.json
"$CUT" align heard.json out/film.srt --timed -o last-check.json
```

使用 `rows[].candidates` 回听多个重录、未覆盖行和语句差异。时间来自词级识别或整句，文字距离不代表语义和表演，不能直接当作剪口。确认 `review`、`differences`、`listen` 和 `unmatched_lines`。注意限定、数字和否定。禁止把同一份 SRT 导入再当成独立证据。

`sync` 需要共同录音。默认两边各取第一个音频流，可用 `--track`、`--mic-track` 指定。估算值满足**相机秒数 = 麦克风秒数 + mic_lag**。检查各窗口、`usable` 和 `drift_ms`。无共同声音、周期声、偏移漂移等无法可靠估算时返回 2。重录起点要分段处理。麦克风在相机之后才开则偏移为正。正负方向和声画同步以核听为准。

```sh
"$CUT" rough timed.json --picture src/camera.mov --mic-lag 0.22 \
  --mirror --size 1920x1080 --fps 30 --subs -o rough.json
```

数字仅作示例。内录同源偏移通常填 0。`--gain` 单位 dB。核听后追加 `--accept p0002 p0006` 只删所选停顿，或多次 `--remove 6.24 7.51` 按**画面源秒数**删区间。无 `--picture` 时生成黑底核听版。录屏选 `--kind screen`，补齐 `mask` 再过检查。若 `review_crossings` 非空，回听并在保留两侧重断字幕，处理后再移除此项。核对原声尾音和最后一行。粗剪单可以复制成精剪单继续修改，媒体路径相对剪辑单所在目录。片头按 0 秒起删时，删除段只在音画共同区间内生效，完全在外、重叠或不足一帧会报错。`review_crossings` 中的 `audio_sec` 属于声音源时钟，`retained_frames` 是本镜保留下来的局部帧区间。按实际保留词句补好 `subs` 后才清掉对应提示，不要为了通过检查直接丢弃。

## 剪辑单

UTF-8 JSON。单个画面镜头可含多个声音剪口，一个 `scene` 也可容纳连续运动中需要重叠的画面。相邻 scene 顺接。所有区间**起点含、终点不含**，第一帧是 0。`n` 为帧数，`at` 是镜头内起始帧，默认从 0 到该镜头结束。`in` 是文件的**源秒数**。位置以最终画面左上角为原点，向右、向下为正。颜色用六位 RRGGBB，不带井号。

最小可改例，假定同目录有至少两秒且带声音的 `camera.mov`。仅用于说明结构，字幕以核听为准。

```json
{
  "size": [1920, 1080], "fps": 30,
  "media": {"a": {"path": "camera.mov", "kind": "camera", "mirror": true}},
  "scenes": [{
    "id": "intro", "n": 60, "intent": "让观众听清提出的问题",
    "layers": [{"src": "a", "in": 0}],
    "sound": [{"src": "a", "in": 0, "role": "voice"}],
    "subs": [[2, 56, "先看一次结果"]]
  }]
}
```

### 根与媒体

- `size` 两个偶数，64 至 8192。`fps` 可用 24、25、30、48、50、60，源可以不同。源按显示时间重采样，不支持强行将 HDR 当 SDR。先处理 HDR 映射、非直角旋转、特殊通道与时钟。若需原生分数帧率或 HDR 交付，使用合适的原工程或其他链路。
- 可选 `name`、`treatment`、`look`。`look` 支持 `bg font captionSize captionWeight captionColor captionPlate captionX captionY captionWidth`。`captionX` 是中心，`captionY` 是最末行基线，其余尺寸也是像素。`captionPlate` 为布尔值。字体填本机字体族名。`keep`、`avoid` 是必含、不得含的原样字符串数组，只检查字幕和设计标题。重复确认语音、实录和图像内文字。
- `media` 中每个 ID 指向 `{path,kind}`。相对路径以剪辑单目录为准。可加 `note`。类别有 `camera screen footage original external still audio`。只给独立 `camera` 用 `mirror:true`。`screen` 必填 `mask`，用一组原显示画面归一化矩形 `[[x,y,w,h],…]`，如 `[[0,0,1,0.104]]`。先做不透明遮挡再合成，跟踪移动内容须按时间拆分。核实没有需遮区域才填 `[]`。
- 恢复未烧录的真实鼠标时，`screen.cursor` 填 JSON 路径。内容如 `{"moves":[{"time_ms":0,"x":0.5,"y":0.6}],"clicks":[{"time_ms":945,"down":true}]}`。位置按原始窗口归一化，时间为该段显示轨毫秒。校准裁切、设备缩放与开录偏移。若鼠标已在画面中，不再叠加。
- `external` 必填原页面 `source` 和使用依据 `rights`，用途另可写 `note`。`reference`、`unknown`、`blocked` 只能留作参考。依据要真实，工具不能代为判断授权。始终按 [取材决策](assets.md) 维护来源。

### 镜头

- `scenes` 内每项必备唯一 `id`、正整数 `n`、非空 `intent`。可选 `chapter note bg layers titles subs checks sound`。图层从下到上，随后是设计标题、最后是对白字幕。可用 `[起帧,止帧,"文本"]` 表示一条字幕，`subs` 是这些条目的数组。用 `\n` 手工分两行，同一时刻不能重叠。若某句已由主画面完整表达，且用户允许撤掉重复的普通字幕，在该镜头填写 `"srtOnly":[23,84]`，数字为所选字幕的**本镜起始帧**，不得重复。成片仍导出全量 SRT，`srt_only_frames` 记全片相应帧号，对照 `caption_preview` 时单独检查这几句的画面。
- `layers` 每项填写 `src`，可设 `at n in speed freeze`。`speed` 为正的画面速度，独立声音不变速。静图用 `kind:still`，视频定格用 `freeze:true`。`box` 是输出像素 `[x,y,w,h]`。`crop` 是源画面归一化矩形。默认 `fit:contain` 完整等比放进 box，`cover` 等比填满并以 `focus:[x,y]` 在裁切区中定位，中心默认为 `[0.5,0.5]`。不拉伸。上、下、右等距 b 时，录屏宽设为 `(H−2b)×源宽/源高`，左边位置取 `W−b−录屏宽`，检查是否越界。
- 动态属性有 `box opacity yaw pitch roll radius shadow blur`。旋转单位为度，俯仰及左右倾角绝对值小于 84。圆角与模糊为像素，模糊最高 80。阴影和不透明度 0–1。可设静态 `border` 色、`shade` 底部全幅渐暗量、`shutter` 图层变换的帧内采样跨度 0–1。`pointer` 为指针倍数，大于 0 且最多 6，`pointerEnd` 是图层内结束帧。`keys` 的 `f` 是**图层内**帧序，严格递增。每个属性从自己的上个值插值。`ease` 设在终点，可选 `smooth smoother linear in out`。例如 `"keys":[{"f":0,"yaw":-9},{"f":16,"yaw":0,"ease":"smoother"}]`。相邻画面叠化可在同一镜头重叠两层，上层从 0 变到 1，底层保持不透明。
- 弧线移动在**终点**的 `box` 旁指定 `via:[cx,cy]`。上一个 `box` 和当前 `box` 的中心为端点，`via` 为二次贝塞尔控制点，输出像素坐标。它决定弧线切向，路径通常不经过它。宽高、圆角、角度仍独立缓动。小窗过渡见 [镜头与合成](camera.md)。图层 `inside:true` 会逐帧核对投影四角，超过半像素时报错，包括快门采样区间的首尾。默认对起止都在画内、中途越界的相机与录屏给复查提示。它只管画框，保留源窗口全貌还要设 `fit:contain`、不裁切并确认遮挡。
- `titles` 每项必填 `text xy size`，`xy` 是锚点和基线。单层单行。`anchor` 取 `left center right`。可设 `at n font weight italic tracking color shadow effect enter exit`。字距为像素，`enter exit` 为帧数，`effect` 取 `hold fade reveal track rise`。需要字形交错、遮挡、曲面或镜头穿越时改做有透明度的预合成或三维场景。
- `sound` 必须单独编写，放视频不会自动混入它的声音。每项 `role` 为 `voice ambience film music fx` 之一。用 `src stream in at n db pan fadeIn fadeOut`。音频流从 0 起，声像 -1 到 1，淡入淡出为秒，默认 0.004 / 0.005。跨视觉切口的连续声可保持同一片段，或按采样点对齐、将内接处淡变设为 0。`fx` 可用 `cue` 替换 `src`，提供 `focus detent air sub glass paper lock` 等合成点声。按实际声场选用。可给同一声音段写 `"gainKeys":[[0,0],[6,-12],[46,-12],[57,0]]`。每点为声音段内帧号与相对 `db` 的增量，第一点为第 0 帧，末点最大为段长。两点之间在 dB 上平滑变化，逐样本施加，末点后保持。淡入与淡出另算。见 [声音处理](sound.md)。
- `checks` 给实际动作登记局部时间。比如 `{"name":"选中","layer":0,"click":3,"visible":12,"verdict":16,"hold":18,"end":40,"sourceTime":0.6,"roi":[0.47,0.38,0.13,0.16]}`，对应 30 fps、1.5 倍速、从 0 秒开始。`layer` 从 0 起，`visible` 是结果可辨帧，`verdict` 是评价起点，`hold` 是要求的最短可见帧数，`end` 是不含的末界，`sourceTime` 为可辨状态的原片秒数，`roi` 在完整原始显示画面内归一化。拿真实帧和声音标，不要为过检查虚填。无 ROI 时仅做相应时序校验。

## 预演与交付

```sh
"$CUT" check plan.json --typeset
"$CUT" board plan.json -o board.jpg --width 432
"$CUT" board plan.json -o values.jpg --values --sequence
"$CUT" render plan.json --only intro -o audit/part.mp4
"$CUT" render plan.json --stems --jobs 2 -o out/film.mp4
"$CUT" qc out/film.mp4 --report out/film.cut.json --plan plan.json -o out/film.qc.json
"$CUT" sheet out/film.mp4 --report out/film.cut.json -o audit/film.jpg
"$CUT" sheet out/film.mp4 --at 0.5 1.5 --scopes -o audit/match.jpg
"$CUT" sheet out/film.mp4 --cuts --report out/film.cut.json -o audit/cuts.jpg
"$CUT" compare before.cut.json out/film.cut.json --allow intro --frame-diff --lock-times --lock-audio --lock-subs
```

1. `check --typeset` 校验来源、时间、镜头、字形、版心、用户指定文本及操作区。逐帧检查内置标题动效中墨迹框之间、与字幕之间的相交或越界，复看所有 `flags`。`board` 用真实素材和最终字号渲染首中末或首次登记的点击、可见、评价三帧。`--sequence` 强制首中末。`--values` 显示暗中亮三档。`--only` 可分批。分镜不能代替动态校样。
2. `render` 是 SDR、H.264、BT.709、AAC 48 kHz 立体声。默认烧录字幕，`--clean` 仅去除普通字幕。始终写同名 SRT 和 `.cut.json`。`--stems` 增加 PCM 24 位母带与各实际声部的浮点 WAV。`--only` 按原顺序选镜头，`--crf` 10–28，`--jobs` 1–6，内存紧张先降并行度。缓存默认在输出旁 `.ai-cut-cache`，可用 `--cache` 指向当期内部目录。仅在用户允许原路径更新、且旧附件能同步更新时加 `--replace`。交付只要一条视频时先在项目里完成验证，再复制 MP4 并核对摘要。
3. `qc` 对实际文件解码。`--report` 验证同版文件、帧数、时长和字幕。`--plan` 在此基础上逐帧对照标记 ROI 的独立来源图层与成片，检查被别的层挡住的情况。`--srt` 可另指定字幕。`--target` 是本次响度目标，`--hold` 是检测定格的秒数，`--allow-silent` 只用于本就无声的画面。`--skip-similarity` 跳过重复检测。`signal_pass` 只指已测硬性项目，`review`、`result_regions` 等仍要核查。带普通烧录字幕且配齐报告与剪辑单时，`caption_preview` 在缩至 480 像素宽的解码画面上逐帧量字迹与近邻差异，标出疑似读不清的帧。透明字效、画面内自带文字、花字和外置字幕另查。`sheet` 可改选 `--at 1 1.15 1.2` 或 `--every 3` 取秒数。按 [审片流程](review.md) 回看和核听。
4. `compare` 输入两次导出的清单。不加 `--allow` 只列变化。加它只允许指定 ID 发生变化，空列表要求完全相同。`--lock-times` 同时锁定其他镜头起点。指定允许列表后会检查其余镜头相对顺序。`--lock-audio` 与 `--lock-picture` 分别读取同版成片编码包和时间戳，`--lock-subs` 对照两份同名 SRT、烧录开关和仅导出 SRT 的字幕选择。锁定整轨的要求在允许改的镜头中也有效。标题及字幕样式要另看画面。默认成片在各自的清单目录，可用 `--movies 前版.mp4 本版.mp4` 明确指定，实际文件的 SHA-256 必须与相应清单一致。返回 2 表示计划外变化，文件缺失或版本不符返回 1。受影响镜头连前后文重看。

`compare --frame-diff` 逐帧解码两版成片，以镜头 ID 和镜头内相对帧对齐。顶层 `changed` 是渲染依据和中间文件的差异，工具版本变化也会引起它变化。`frame_diff.identical` 是像素逐帧相同的镜头。`frame_diff.changed` 列出两版各自的成片区间 `before`、`after`，以及实际不同或只有一版存在的镜头内区间 `local_ranges`，一律左闭右开。例子是某镜头从第 670 帧开始，`[141,199)` 对应成片第 811 到 868 帧。删除整镜后其他镜头平移不会被当成画面改变，镜头内剪短则从改变的帧往后对照。`--allow` 同时检查两类差异。像素比较会捕捉轻微压缩变化，无法断定人眼一定看得出，也不比较音轨和显示元数据。

`.cut.json` 的 `cuts[].uses` 记每层的素材 ID、层序、用途、全片帧区间、理论源时间区间和速度。音轨另记流序，定格和静图速度为 0，起止源秒相同。`credits` 保存被使用的外部资料依据。`color` 是从编码文件回读的标记。`source_hashes` 可复核媒体身份。

`sheet --cuts` 从实际视频取前镜尾帧与后镜首帧，叠看橙青轮廓，同时列出较早和较晚的画面。加 `--report` 读工程边界，或用 `--frames 135 381 670` 指定后镜首帧，最多 12 处。两者同用时按指定帧取图并核对成片身份。`--span 5` 表示每侧最远取五帧内的画面，可设 2–48。编号依照解码显示顺序从 0 开始，不把 VFR 的平均帧率当成时间尺。连拍中可在动作相位上取样，不能把预合成的内切点和剪辑单边界等同。见 [镜头与合成](camera.md)。

`sheet --sync` 在同一时间轴对齐连续画面、波形和频谱。用 `--at` 指定 1–8 个画面时刻，单位为秒。每行 13 格，每格始于图示时间。`--hz` 可选 12–120，检查可变帧率片使用关注区间的节奏，再核对实际时间戳。默认同片首音轨，也可用 `--mic`、`--track`、`--mic-lag` 对照独立麦与偏移。`--region` 指显示画面归一化选区，至少 8×8 像素。图中各行单独缩放，不能拿高度比较响度。先查原片，再查实际成片。不要重复应用已经写进剪辑单的补偿。

```sh
"$CUT" sheet src/camera.mov --sync --at 8.333333 19.2 --region .47 .52 .11 .14 --hz 30 -o sync.jpg
"$CUT" sheet src/camera.mov --sync --at 8.333333 19.2 --region .47 .52 .11 .14 --hz 30 --mic src/mic.wav --mic-lag .1 -o shifted.jpg
```

`sheet --scopes` 生成固定版式的亮度波形和 RGB 分量图。用 `--at` 指定最多 12 个时刻。`--region x y w h` 在显示画面上做归一化选区。按等比最长边最多 1920 采样，有效选区每边至少 8 像素。图仅供诊断，不作脱敏。所有 `sheet` 图都要保管在私有工作目录。详见 [对色与排字](finish.md)。

## 原创镜头

先检查输入。JSX、TSX 和 bpy 脚本会实际执行，只运行自己写的或已审阅的可信代码。外部 .blend 另查关联文件、插件和输出节点，启动时关闭自动执行脚本。三个入口都保留工程外的独立镜头，已有输出拒绝覆盖。试帧与正式渲染给出一致的尺寸、帧率和时间区间。

### Remotion 和 Three.js

```sh
"$CUT" motion shots/intro.jsx Intro --still 12 -o audit/intro.png
"$CUT" motion shots/intro.jsx Intro --public shots/public -o layers/intro.mov
```

把单文件入口写在当期项目中，用 `registerRoot` 注册合成。入口在私有依赖目录暂存并自动清除，可导入 React、Remotion 和 Three.js。外部文件用只含本镜素材的 `--public` 目录和 `staticFile()`，不要依赖入口相邻的相对模块或联网素材。由 `useCurrentFrame()` 控制时间，锁定随机种子。Three.js 的机位和灯光随帧号求值，等异步资源就绪再出帧。先看首中末和加速帧，再渲完整段。试帧从 0 计，成片时长取自合成，MOV 用 ProRes 4444 保留透明，MP4 为 H.264。单路渲染，声音另混。需要原工程配置时直接在可信工程里用它自己的 CLI。

### Blender

```sh
"$CUT" blender shots/lens.py --size 960x540 --fps 30 --frames 120 --still 45 --samples 4 -o audit/lens.png
"$CUT" blender shots/lens.blend --size 1920x1080 --fps 30 --frames 120 --samples 32 -o layers/lens.mp4
```

支持带相机的 .blend 或创建场景的单个 bpy 脚本。后者只建模、布光和安排动作，不在脚本里自行启动渲染。使用绝对素材路径。驱动器在建场后设置 Cycles、画幅、采样和帧范围。默认首帧为 1，可用 `--first 0` 改变。`--still` 指源时间线帧号，需落在设定范围内。默认尝试可见的计算设备，Mac 优先 Metal，Windows 尝试 OptiX、CUDA、HIP 或 oneAPI，无设备用 CPU。Mac 上默认仅为该子进程关闭 Cycles 的 Metal 二进制缓存，仍启用 Metal 渲染。安装时如果自动设备试帧失败，另试 CPU，像素通过才记住回退。工作镜头出现设备问题时先检查日志，再显式指定 `--device cpu` 复试。模拟镜头先烘焙缓存，检查真实时间和碰撞。逐帧 PNG 会暂占磁盘，先估足空间。MP4 交实底，MOV 为透明背景的 ProRes 4444。不要将 alpha 误作黑底。

### Metal

- Mac 可用 `"$CUT" metal shot.metal --size 1920x1080 --fps 30 --frames 180 --samples 8 -o shot.mov`。只编译已审过的本地代码。定义 `float3 shade(float2 p, Frame f)`，左上原点，返回 0–1 显示色。`f.w h index total time fps exposure pad` 依次为宽、高、帧、总帧、采样时刻秒数、帧率、曝光长度和样本序号。传 `--texture ink.png` 时加第三参数 `Atlas ink`。`--still 75 -o look.png` 可试单帧。`.mov` 用 ProRes HQ，`.mp4` 用 H.264，无音轨。输入计算是 RGBA8，不能当作 HDR 或原生高位深母版。
- 其他渲染器用等长视频和独立 WAV 接入。先检查首尾、预乘、线性与显示色、色域、真实帧率与透明边缘。结合 [镜头设计](camera.md) 比对转场首尾的真实空间与遮挡。
