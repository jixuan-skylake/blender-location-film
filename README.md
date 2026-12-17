# Blender Location Film · 实景漫游制片

只给地名也能开始。模型主动找实景照片，从不同角度核对建筑，搭出能走进去、能转身看清来路的街区。这个 Skill 涵盖实景建模、飞行轨迹、真实前景转场、字幕、混音和成片验收。**默认先交一条能按原速度播放的线稿，约定如何修改后再进入正式渲染。**

Start from a place name or a photograph. Ask the agent to find public photos, inspect the original pages, then compare the model against the real views in Blender. Preview the actual camera in line art, review the timing and occlusions, then render approved shots. The included tool makes a preview from a trusted scene or a small original demo. Modeling a real place still requires source material, creative decisions and Blender work.

| 01　从街对面看入口 | 02　绕过左门柱 | 03　露出院子和钟塔 |
|:---:|:---:|:---:|
| ![第 1 帧，路灯、围墙和拱门](assets/approach.png) | ![第 165 帧，石柱边缘揭开钟楼](assets/reveal.png) | ![第 225 帧，喷泉和钟塔进入画面](assets/courtyard.png) |

这三帧来自同一段 10 秒的试飞。摄影机沿一条轨道移动，石柱留在原处。[看看第 225 帧是怎样改出来的](references/review.md)。

## 一键安装 · Install

在**目标项目根目录**打开终端。装好 Git 后，按使用的工具选一条命令复制运行。只在当前项目安装。若已有同名目录、链接或安装路径指向项目外，先停下检查。

**Codex / Antigravity**　共用同一份

```sh
git clone --depth 1 --branch v0.1.0-rc.4 https://github.com/jixuan-skylake/blender-location-film.git .agents/skills/blender-location-film
```

**Claude Code**

```sh
git clone --depth 1 --branch v0.1.0-rc.4 https://github.com/jixuan-skylake/blender-location-film.git .claude/skills/blender-location-film
```

重新打开项目会话，在技能列表查找 `blender-location-film`。文件就位与工具已经加载是两步。命令获取固定版本，Git 提示 `detached HEAD` 属正常现象。若项目也用 Git，安装目录是一个嵌套仓库，不要误提交或删除里面的 `.git`。希望只放文件时，改用[发行页](https://github.com/jixuan-skylake/blender-location-film/releases/tag/v0.1.0-rc.4)的 Skill ZIP，按下方宿主目录解压。小院示例包可选。

### 让 AI 安装 · Ask your agent to install

将任一段交给能使用项目终端的 AI。安装时无需启动 Blender、搜图或渲染。

**中文**

```text
请为当前项目安装 Blender 实景漫游制片 Skill，版本 v0.1.0-rc.4。
仓库 https://github.com/jixuan-skylake/blender-location-film.git
确认项目根目录和当前宿主。Codex 或 Antigravity 用 .agents/skills，
Claude Code 用 .claude/skills。只选择当前宿主，无法判断时再问我。
在所选目录下安装到 blender-location-film 子目录。先检查已有版本和符号链接，
路径不安全、存在同名版本或目标已存在时停止并告诉我，不覆盖、不删除、不改全局设置。
用 git clone --depth 1 --branch v0.1.0-rc.4 加上仓库地址和目标路径。
核实远端、标签指向的提交与 HEAD，检查 SKILL.md 名称、scripts/line_preview.py、
references/scene.md 和 assets/production.md。不要运行脚本、渲染或提交文件。
报告安装路径、提交号和宿主加载状态；无法验证加载时告诉我如何重新打开会话检查。
```

**English**

```text
Install the Blender Location Film skill in this project only, at tag v0.1.0-rc.4.
Repository https://github.com/jixuan-skylake/blender-location-film.git
Identify the project root and the current host. Use .agents/skills for Codex or
Antigravity, or .claude/skills for Claude Code. Ask only if the host is unclear.
Use blender-location-film under the chosen directory. Check for existing installs
and symlinks first. Stop for an unsafe path, an existing copy or a conflicting destination.
Do not overwrite, delete, change global settings, run scripts, render, or commit.
Use git clone --depth 1 --branch v0.1.0-rc.4 with the repository and destination.
Verify the origin and that HEAD matches the tag. Check the name in SKILL.md,
scripts/line_preview.py, references/scene.md, and assets/production.md.
Report the path, commit, and whether the host loaded the skill. If loading is
unverified, explain how to reopen the project session and check the skill list.
```

## 直接试一次 · Quick start

**从地名开始。** 给能联网和看图的 AI 一个地名、年代或出发方向。它会查原始图片页面、地图和地方资料，说明建筑的哪一部分有依据，哪些角度还缺图。改模后用相同机位复拍，对照改前和改后。[查看怎么查证与复拍](references/scene.md)。使用离线工具时明确列出缺口。下方 Blender 脚本只做预演。

**直接运行示例。** 以下命令假定已将 ZIP 中的 `blender-location-film` 文件夹解压到当前项目根目录。使用上面一键安装的版本时，按所选宿主调整脚本路径。先查看脚本，只用可信的文件。样例与工具可在本机运行，无需注册云账号。

- 使用带 Cycles 的 Blender，核验过的版本为 5.3.0。找不到 `blender` 时，将它换成带引号的可执行文件完整路径。macOS 常见路径为 `"/Applications/Blender.app/Contents/MacOS/Blender"`。
- 合成 MP4 需要带 libx264 的 FFmpeg。让 `ffmpeg` 和 `ffprobe` 在同一终端可用，后者用于复核影片。只出线稿序列可以去掉 `--mp4`。
- 如果已按下文安装到宿主目录，把 `--python` 后的脚本路径改成实际位置，例如 `.agents/skills/blender-location-film/scripts/line_preview.py`。`--out` 始终指向项目中尚未创建的新目录，避免覆盖前一版。

**只看遮挡 · Quick check**

先用 12 帧验证安装。打开输出的 `frames` 文件夹，看砌石边缘怎样向左移，窗户怎样从右边露出。这里的 1–12 张对应源帧 149–160。这半秒适合看门柱边缘。要判断遮挡是否完整和全程节奏，请看下一段。

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python blender-location-film/scripts/line_preview.py -- --demo --start 149 --end 160 --width 320 --out line-check-01
```

**看完整的 10 秒 · Try the built-in scene**

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python blender-location-film/scripts/line_preview.py -- --demo --out line-demo-01 --width 640 --mp4 --review-srt
```

打开 `line-demo-01/preview.mp4` 看运动，`demo.blend` 可继续编辑。`frames.csv` 用来找到源帧和摄影机。`preview.json` 中查看范围和警告。任何 `INCOMPLETE` 标记都表示不能交片。也可以把 PNG 序列按原帧率放进剪辑台。示例为虚构的钟塔小院，全程由同一台相机穿过真实门洞。

要给修改意见，在播放器里加载 `review-frames.srt`。`F` 是本次导出的帧号，`SRC` 是 Blender 源帧。字幕可以关闭，画面文件里不烧字。需要逐帧精确定位时查 `frames.csv`。不需要审片字幕，去掉 `--review-srt` 即可。

**已有工程 · Try a shot from your own scene**

将下面的路径和帧段改成真实值。检查场景、摄影机、开关、驱动、可见性和帧率。禁用自动运行不能保证未知文件安全，也可能使依赖脚本的运动失效。

```sh
blender -b --factory-startup --disable-autoexec "scenes/shot.blend" --python-exit-code 1 --python blender-location-film/scripts/line_preview.py -- --start 101 --end 148 --width 640 --out shot-test-01 --mp4
```

工具预演三维场景。多镜剪辑、变速、遮幅和标题需按最终时间线重组。详见[工具说明](references/preview.md)和[手工预演与审片](references/review.md)。

## 作为技能使用 · Use with an agent

将完整的 `blender-location-film` 文件夹放入目标项目的技能目录。确保里面直接有 `SKILL.md`，避免多套一层压缩包目录。检查并保留已安装的同名版本。打开目标项目后用宿主的技能菜单核实加载，必要时按宿主说明重新打开会话。

| 宿主使用说明 | 项目内的入口文件 |
|---|---|
| [Codex](https://developers.openai.com/codex/skills/) 和 [Antigravity](https://antigravity.google/docs/skills/) | `.agents/skills/blender-location-film/SKILL.md` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `.claude/skills/blender-location-film/SKILL.md` |

以下提示词用 Codex 的 `$blender-location-film` 写法。其他宿主可从技能菜单选择，或用它们支持的调用方式。换成自己的地点、时长或文件。其他兼容 [Agent Skills](https://agentskills.io/specification) 的工具可按各自说明安装。也可直接阅读 [SKILL.md](SKILL.md) 按步骤做。

> 请用 $blender-location-film 重建威斯康星大学麦迪逊分校 Bascom Hall 东门廊，从林肯像向上看。只有地点，没有参考图。先告诉我哪些细节查到了依据。做完第一版后，同一机位拍改前和改后的图给我看。

> 请用 $blender-location-film 从我给的老车站参考照向湖边扩建一段可以绕行的街区。保留正式入口和旧雨棚，做横屏的连续飞行。先交从广场到拱廊的动态线稿，看到我确认再出正式片。

> 请用 $blender-location-film 检查现有场景第 101–268 帧。镜头过门太快，想看清两翼和门楣。不要移动建筑，比较两条机位路线，标出建议改动的帧，先只出预演。

> Use $blender-location-film to plan a slow cable-camera move through my station, then reveal the lake past a real column. Keep the original frame rate. Show a line preview and wait for my notes before rendering.

## 选用材料

[建模方法](references/scene.md) · [运动与转场](references/motion.md) · [制片工作单](assets/production.md) · [镜头表](assets/shots.tsv) · [配套双语字幕](assets/guide.srt) · [出片与验收](references/finish.md) · [麦迪逊实战复盘](references/field-notes.md)

`guide.srt` 是 18 秒排片练习的地名字幕。`review-frames.srt` 由工具按当前场景和选段生成，适用于自己的镜头或 10 秒小院练习。麦迪逊案例采用另一条时间线，帧号彼此独立。

## 开源范围 · License

原创 Skill 说明、模板和脚本依 [MIT](LICENSE) 发布。随包线稿图片、独立分发的原创示范画面和示范场景采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)（[许可全文](LICENSES/CC-BY-4.0.txt)），署名 `Blender Location Film · jixuan-skylake`，保留许可链接并注明修改。此约定不替用户作品选许可。Blender、FFmpeg、实际项目的地图、照片、字体、标志或音乐等另循各自条款，不随本技能分发。
