# OmniCAD-Skill 1.5.0 安装、验证与回滚

从 [1.5.0 发布页](https://github.com/Haruhi764/OmniCAD-Skill/releases/tag/v1.5.0) 下载安装 ZIP 和 `SHA256SUMS.txt`。保留原来的 Skill 目录与 Python 环境。本版的 `publish` 生成供复核的图纸，工程放行仍需独立审批。

## 在独立环境中安装

使用新建的本地工作目录，不要在旧环境中覆盖安装。先验证来自可信传递途径的 SHA-256 清单，若摘要不一致则停止。摘要相等能识别文件损坏，不能证明签署者身份。此包没有生产签名。可在源码目录用独立 Python 环境运行。以下相对路径均从解压后的项目根目录开始。

```powershell
py -3.12 -m venv .venv-research
.venv-research/Scripts/python.exe -m pip install ".[intake,autocad]"
.venv-research/Scripts/python.exe -m pip check
.venv-research/Scripts/python.exe -m omnicad doctor --workspace .
```

Linux 或 macOS 使用 `python3 -m venv .venv-research`、`.venv-research/bin/python` 和 `.[intake]`。Python 最低版本来自包声明，实际测试环境见[兼容性说明](engineering-compatibility.md)。只有原生作业需要本机 CAD。给 Agent 的 Skill 目录应指向含 `SKILL.md` 的完整项目，Python 和 Skill 必须来自同一代。先在独立工作区运行，未确认前请勿切换默认登记。

**轻量安装 ZIP** 内含完整 Skill 和项目自身的 wheel。依赖由可用的 Python 包源提供。隔离安装不修改现有的全局登记。解压到新目录，在根目录操作。给 Agent 的 Skill 路径为解压后的 `skill` 子目录。

```powershell
py -3.12 -m venv .trial
.trial/Scripts/python.exe -m pip install "wheelhouse/omnicad_skill-1.5.0-py3-none-any.whl[intake,autocad]"
.trial/Scripts/python.exe -m pip check
.trial/Scripts/python.exe -m omnicad doctor --workspace .
```

如单位已有可信的本地依赖目录，可使用 `--no-index --find-links 目录`。应用自身的 wheel 不能替代第三方依赖。运行下列示例时进入 `skill` 目录，使用试验环境的解释器。安装 ZIP 未携带 AutoCAD、绘图仪、字体或第三方 wheel。

如需撤回，停止使用试验解释器，重新指向原环境。上述步骤不会切换 Codex 全局登记，不会改写旧的解释器或原有图纸。已存在的目录、失败现场和原生断路记录不能当成可覆盖的输出目录。托管更新另见[更新中心](update-center.md)，本版安装 ZIP 不适用于托管在线安装，生产签名验证保持启用。

## 三个可复核的小实验

下文的 `python` 指刚验证过的独立解释器。每个流程都使用新输出目录。使用中文图样需要相应中文字体。实际文件与配套报告分开放置。

**一条容易误读的尺寸链**。以下示例含 16 个相邻跨度，32 个见证点。原始图把标注放在不同高度。求解器只对任务明确开放的位置尝试移动，独立比较读取保存后的 DXF，检查每个跨度和标高变化次数。查看 `comparison.json` 及两张 DXF。示例总长 652 mm。

```text
python -m examples.engineering.alignment chain
python -m omnicad inspect-engineering chain/balanced.dxf --job chain/balanced.json --reflow --views --report chain-check.json
```

**从已有图纸确定修改影响**。生成样本后，先读回已有图形。第一份报告核对建筑开口候选、文字轮廓和视口。第二份检查同一零件的三处视口。`--tolerance-mm` 是本次分析的数字分辨率，不会替用户指定制造公差。`--changed-handle` 只接受原件中的句柄，按帮助信息指定。

```text
python -m examples.engineering --out sheets
python -m omnicad inspect-engineering sheets/A-01.dxf --job sheets/A-01.json --openings --ink Model --views --reflow --report office.json
python -m omnicad inspect-engineering sheets/M-01V.dxf --tolerance-mm 0.01 --views --report views.json
```

**试一次受控的局部排布**。`compose` 的输入是复核过的清单。它把最初方案、候选结果和检查记录留在 `_INTERNAL_REVIEW`，在源文件哈希、回读及标注重建均一致后才写出候选图。对任意第三方原始 DWG 使用源文件副本，不能用清单重建替代局部修改。见[修改边界](revision.md)和[新增尺寸的见证点约束](proposals.md)。

```text
python -m omnicad compose chain/original.json arranged --balance-chains
python -m omnicad audit chain/balanced.json chain/balanced.dxf --brief --report audit-full.json
```

提示里只出现摘要时，完整 JSON 必须真实存在且摘要一致。状态 2 可能表示有待核条件、覆盖不足或存在错误，请先查看具体报告。成功生成文件、退出码为 0 或有复核记录都不能代替交付授权。

## 自己验证一处显示错误

![同一处尺寸的原始显示、删线后结果与复核差异](../assets/engineering/saved-display.png)

在源码根目录，用上述隔离环境执行 `python scripts/verify_chain_case.py fresh`。请使用尚不存在的输出目录。脚本保留原始图，在独立副本里只删去 42 mm 标注的两条显示线，保留测量值。打开两张图，核对箭头、标注与实际投影。正常样本应报告 23 个尺寸一致，损坏的副本应被拒绝。这个反例用来说明量值检查的局限。

开发核验另用 `python -m pip install -r scripts/requirements-release.txt` 安装检查工具，随后运行 `python -m unittest discover -s tests -v`。额外的独立几何对照工具见各脚本说明。另见[两种显式样条的独立算例](explicit-curves.md)。

## 如何阅读证据

- `review` 表示检查范围内未发现自动阻塞，仍要看实图。`incomplete` 表示某些范围无法得出结论。`failed` 表示检测到明确问题。检查对象、数字容差、原图哈希和待核项目必须一起看。
- `--reflow` 对带清单的线性、对齐尺寸，在一次性内存副本中重建原生显示块，比较定义点、量值、文字位置、字串、颜色、线段和箭头。它能识别只删线、只转箭头、只移字等保留量值的错误。原图未改。半径、角度、任意第三方覆写与不同 CAD 的精确重生不在这个证明范围。
- 文字字形、建筑开口、特征阵列和多视口均有各自的范围限制。`--views` 中的文字锚点入框不保证所有字形都在框内。显示样条插值需核对真实输出。请读[按专业说明](engineering-matrix.md)。
- `--verify-native` 必须实际重开文档、选取并恢复代表性对象。打印任务还需独立重打。选检不能证明所有实体都可以编辑。历史现场与当前版本的验证结论相互独立。参见[原生回读](independent-readback.md)、[纸面验证](paper-validation.md)及[审核权限](release-authority.md)。
- 任何断连、不可确定的新写入或断路事件都必须保留失败现场。不要在第二个目录重放原命令来绕过保护。先检查原始标签页、任务状态、残留和输出哈希，获得恢复授权后再执行项目提供的恢复入口。

## 复验范围

[实验架构](engineering-architecture.md) · [性能数据](performance.md) · [已知兼容性](engineering-compatibility.md) · [用户反馈复验](feedback-v2.md) · [变更记录](../CHANGELOG.md)
