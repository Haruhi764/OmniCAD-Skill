<p align="center"><img src="assets/saturncad-precision-hero.svg" alt="SaturnCAD — editable 2D CAD and evidence-led verification" width="100%"></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-1683b8?style=flat-square" alt="MIT"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.10%2B-1683b8?style=flat-square" alt="Python 3.10+"></a>
  <a href="SKILL.md"><img src="https://img.shields.io/badge/Agent-Codex-1683b8?style=flat-square" alt="Codex"></a>
  <a href="https://github.com/Haruhi764/SaturnCAD-Skill/stargazers"><img src="https://img.shields.io/github/stars/Haruhi764/SaturnCAD-Skill?style=flat-square" alt="Stars"></a>
  <a href="https://github.com/Haruhi764/SaturnCAD-Skill/forks"><img src="https://img.shields.io/github/forks/Haruhi764/SaturnCAD-Skill?style=flat-square" alt="Forks"></a>
</p>

<h1 align="center">SaturnCAD-Skill — AI CAD 自动绘图与 AutoCAD 自动化</h1>

<p align="center"><strong>不止于绘图，更让每一次交付有据可查。</strong></p>

<p align="center"><a href="README_EN.md">English</a> · <a href="SKILL.md">Agent Skill</a> · <a href="references/v11.md">工作流</a> · <a href="references/validation.md">验收记录</a> · <a href="CHANGELOG.md">更新日志</a></p>

SaturnCAD 是我为 Codex 开发的开源 AI CAD 自动绘图 Skill，结合可编辑二维 DXF 制图、限定范围的图纸修改和证据驱动工程验收（OQA）。纯 Python DXF 工作流不依赖 AutoCAD；Windows 完整版 AutoCAD 可用于原生 DWG、PDF 出图。

[快速安装](#安装与快速开始) · [工程案例](#工程案例--drawing-portfolio) · [证据驱动](#证据驱动--evidence-driven) · [适用范围](#-适用范围与能力边界) · [技术证据索引](references/evidence-index.md)

## 1.5.0 · 让标注在保存、重开和编辑后保持一致

米制模型标成毫米，重新打开图纸后还能读对吗？在 AutoCAD 2023 的底板样本中，0.2 m 和 0.1 m 的尺寸在移动、恢复、保存和重开后仍显示 200 mm 和 100 mm。A-02 立面图的 12 处旋转尺寸也完成了编辑恢复对照。首次刷新仍可能改变文字留白，详见[实测范围与限制](references/engineering-compatibility.md)。

先看这组图。左、右两份图在保存后都重新读过，16 个跨度、32 个见证点和 652 mm 总长保持一致。同一尺寸链的相邻标注高度变化从 15 处降至 0 处。图像直接取自两份 DXF 的纸空间。相邻层级次数只衡量这条链的可读性，不给整张图打分。

![同一压板的尺寸链调整前后](assets/engineering/chain.png)

- 试用 · [在新目录运行](references/engineering-preview.md) · [原创图纸和复现方法](examples/engineering/README.md) · [这次解决了什么](references/feedback-v2.md)
- 核查 · [工程架构](references/engineering-architecture.md) · [分专业能力](references/engineering-matrix.md) · [完整性能数据](references/performance.md) · [证据及限制](references/engineering-compatibility.md)

出图前可重新读取 DXF，检查线性标注能否按原值、原位置重建。局部修改可追踪相关对象，图纸空间可检查多个视口和字形轮廓。自动检查保留独立审阅要求。

**V1.2.0** 增加原生任务超时与检查点、五类专业图纸验收、逐页打印对照。适用范围和升级方法见[安装与兼容性](references/install-v12.md)。

**V1.3.0 工程可靠性与智能标注升级**内置 OmniGB 标准题录与五类专业制图配置。可排布指定尺寸和引线、避让填充与延伸线冲突，并以 OQA 核查尺寸量值、尺寸链、文字、图框和工艺连接。支持五种模型单位、原生 CAD 图元、矢量 PDF 提取及叠图。工程参数、条款适用性和专业签认需人工复核。[制图配置与验收](references/drafting-v13.md)

五类专业配置的来源和尺寸关联限制见 [OmniGB 审计与兼容性](references/omnigb-rc1-audit.md)。

## 自动绘图演示

<p align="center"><img src="assets/SaturnCAD-light(1).gif" alt="SaturnCAD 自动绘制法兰工程图演示" width="100%"></p>

<p align="center"><sub>真实 SaturnCAD 生成的 DXF 几何动画回放与 OQA 验收展示，非 AutoCAD 实时录屏。</sub></p>

## 工程案例 · Drawing Portfolio

以下为 AutoCAD 2023 原生出图，使用仓库公开的合成参数复现。点击图纸可查看原图。

| 01 / 阶梯传动轴 | 02 / 带凸台法兰 |
| :---: | :---: |
| [![阶梯轴工程图](examples/previews/shaft-c.png)](examples/previews/shaft-c.png) | [![法兰工程图](examples/previews/flange-b.png)](examples/previews/flange-b.png) |
| 总长 240 mm · 五段轴径 · 键槽与剖视 | 外径 160 mm · 孔径 50 mm · 6 × Ø12 / PCD 120 |
| [原始参数](examples/shaft-c.json) · [验证记录](references/validation.md) | [原始参数](examples/flange-b.json) · [验证记录](references/validation.md) |

其他实践方向包括工业车间布置、工艺流程图及建筑屋面排水图。客户图纸不公开。

## 证据驱动 · Evidence-Driven

<p align="center"><img src="assets/saturncad-evidence-crystal.svg" alt="证据驱动：几何实测、验收门槛与可追溯交付" width="100%"></p>

图纸看起来正确，尺寸却可能存在错误。SaturnCAD 将经过确认的工程要求与实际测量结果进行比对，而不是依赖图纸的外观或 AI 的自我评价。

| 证据层 | 验证内容 |
| :--- | :--- |
| **01 / 几何与尺寸** | 实体结构、坐标、长度、半径、闭合及尺寸实测值与标注显示值的一致性。 |
| **02 / 原生 CAD 与出图** | DWG 重开、可逆编辑、DXF 回读、PDF 结构、纸张与独立双次打印对照。 |
| **03 / 追溯与复核** | 成果哈希、视觉证据及尚未解决的工程要求。 |

**硬性错误不能靠高分抵消，缺少必要证据则保持待验收状态。** 自动检查不替代人工专业复核。

### 不只验证成功，更要能识别失败

| 常见失效场景 | SaturnCAD 如何检查 |
| --- | --- |
| 标注数字正确，实际几何却不一致 | 将原生尺寸实测值与已确认的约束比对。 |
| 局部修改误伤其他图元 | 对同源图纸执行差异检查，核对允许修改的范围。 |
| 已审查的图纸又被修改 | 将复核证据与成果哈希绑定，旧证据不能授权新图纸交付。 |
| AutoCAD 卡死或返回无效成果 | 限定原生任务执行时间，保留检查点，复核环境后再重置保护机制。 |

以上是已有回归测试场景，不是新增的性能宣传数据。[技术证据索引](references/evidence-index.md) 汇总公开参数、测试源码和验证边界。

#### V1.2.0 · 实际验证记录

| **43** 项离线测试 | **AutoCAD 2023** | **5** 类专业验收 |
| :---: | :---: | :---: |
| 正式版历史记录 · Windows / Python 3.12 | 原生支架样例实测 | 机械 · 土木 · 建筑 · 食品工艺 · 车间布置 |

[实际验证记录](references/validation.md) · [验收规则与复现命令](references/acceptance-v12.md) · [当前 CI 状态](https://github.com/Haruhi764/SaturnCAD-Skill/actions)

## 目前支持

- 建筑、土木二维制图：轴网、墙线、门窗、构件及标注。
- 机械制图：阶梯轴、法兰、剖面、键槽、倒角及公差标注。
- DXF 局部修改、差异检查与 OQA 验收。
- Windows AutoCAD 原生 DWG 保存与 PDF 出图。

## 📌 适用范围与能力边界

> **重要 | 使用前请阅读**
>
> SaturnCAD 是 AI Agent 的二维 CAD 绘图辅助技能包，不是独立的全自动工程设计系统。已知要画什么、尺寸是多少、交付什么格式时，通常更适合使用；只有模糊想法、需要 AI 自行完成专业设计时，应先补充设计方案及专业参数。

| 难度 | 典型任务（数量仅为示例） | 当前定位 |
| :--- | :--- | :--- |
| L1 · 基础 | 1 个简单零件、单视图、基础标注 | 🟢 重点保障 |
| L2 · 常规 | 1–3 个常规视图、明确尺寸的复绘、图层整理、简单平面图 | 🟢 推荐使用 |
| L3 · 综合 | 多视图、多设备布置（如 10–30 台设备）、工艺流程图 | 🟡 有条件适用，必要时分段执行 |
| L4 · 复杂 | 多张相互关联的施工图、大型场布、专业构件库匹配 | 🟠 探索阶段，不承诺可靠交付 |
| L5 · 专业设计 | 从零独立完成工程方案、结构计算、专业仿真、全面规范审查 | 🔴 非当前适用范围 |

以上数字仅帮助理解任务规模，**不是实测容量上限、成功率或交付承诺**。实际等级取决于几何复杂度、资料完整度、专业约束和人工参与程度；验收规则覆盖某类图纸，不等于能够自动完成该领域的全部设计。

- **输入：** 建议提供清晰参考图、关键尺寸（含单位）、目标格式和需要保留或修改的内容。缺失关键参数时，不应由 AI 擅自补造。
- **环境：** 模型、Agent 平台、CAD 版本、权限及出图配置均会影响结果。其他平台或版本不能直接视为已验证；见[实际验证记录](references/validation.md)。
- **交付：** 不保证一次成功、固定耗时或 Token 消耗。自动检查用于辅助发现错误，不替代专业工程审查；用于施工、生产或工程安全的图纸应经专业人员审核。
- **反馈：** 核心范围内的绘图错误、运行异常和效率问题属于应排查的缺陷；超范围需求单独评估。能力边界不是回避已有缺陷的理由。

## 日常作业流

| 阶段 | 输入与操作 | 输出 |
| --- | --- | --- |
| 输入 | 提供参考图、确认尺寸、单位、修改范围和交付要求 | 待确认事项与目标清单 |
| 识别 | 用 `python -m saturncad intake` 建立来源记录。一般二维图写 [manifest](references/manifest.md)，阶梯轴与法兰可用 `mechanical` 把参数表编译成 manifest | 可查证几何来源的 manifest |
| 生成 | 用 `build` 生成可编辑 DXF。已有 DXF 使用 `revise` 时只支持 `move` 和 `set_text`，带原生标注的几何移动需另走经过核对的 CAD 流程 | 原生二维图元或局部改图副本 |
| 验收 | 用 `audit` 对照 manifest，用 `oqa` 或 `accept` 按[专业合同](references/acceptance-v12.md)核对几何、标注与证据 | 自动检查与人工复核清单 |
| 交付 | Windows 完整版 AutoCAD 可用 `publish` 保存 DWG 并出 PDF，交付前复核图面 | DWG / PDF、DXF 与验收记录 |

`publish` 只生成候选 DWG/PDF。正式交付由隔离审核端执行签名和一次性授权。详见[独立工程交付授权](references/release-authority.md)与[第三轮验收记录](references/engineering-evolution-round3.md)。


例如可先让 Agent 根据已确认的轴径、段长与公差编译阶梯轴，再输出 DXF、逐项验收并准备 DWG/PDF。参考图或旧版文件应与真实修改目标分开指定。

## 已继承的实验能力

Manifest V2 支持五种模型单位，审计分别检查 `INSUNITS` 和 `MEASUREMENT`。新增多分支原生 DXF MULTILEADER、嵌套填充、椭圆弧和显式 B 样条。PDF 对比增加了页框、旋转、UserUnit 和 Form 几何处理，复杂裁剪仍需人工复核。跨版本 AutoCAD 和新增图元的 DWG 编辑以实机报告为准。 [工作流说明](references/rc3-workflows.md)

## 安装与快速开始

先在独立 Python 3.10+ 环境安装。仅做 DXF 时可用基础包，PDF 核验加 `intake`，原生 DWG / PDF 另需 Windows 完整版 AutoCAD 与 `autocad`。安装后运行 `python -m saturncad doctor --workspace .`，检查解释器、依赖、输出目录、COM 注册与中断标记。见[排查步骤](references/install-v12.md#diagnostics--诊断)。

查看 [1.5.0 安装、升级与回滚说明](references/engineering-preview.md)。

**Codex 用户从这里开始。**

1. 下载 [SaturnCAD 当前源码 ZIP](https://github.com/Haruhi764/SaturnCAD-Skill/archive/refs/heads/main.zip)，解压到独立目录。找到包含 `SKILL.md` 和 `pyproject.toml` 的项目根目录。
2. 按[安装说明](references/engineering-preview.md)在独立 Python 3.10+ 环境安装，运行 `python -m saturncad doctor --workspace .`。
3. 一起启用该 Skill 目录和对应解释器。原有环境保留，以便回滚。

**版本说明**　仓库已更名为 SaturnCAD。历史发行包保留发布时的文件名、模块名与校验值。使用历史包时请遵循包内说明。以下 `saturncad` 命令用于当前源码。

[下载正式版](https://github.com/Haruhi764/SaturnCAD-Skill/releases/tag/v1.5.0) · [安装 / 升级 / 回滚](references/engineering-preview.md) · [LT 实验性方案](references/lt-compatibility.md)

其他兼容 `SKILL.md` 的 Agent 按自己的 Skill 目录安装，再在其可访问的 Python 环境中执行 `python -m pip install "<skill_dir>[intake,autocad]"`。沙箱优先使用标准安装，避免 `pip install -e` 引用沙箱外目录。Python Scripts 未加入 PATH 时运行 `python -m saturncad`。多版本 CAD 环境先检查 `capabilities --year <年份>` 的注册目标。详见 [安装指南](references/install-v12.md)。

<details>
<summary><strong>开发者复现示例 — 生成、验收与原生出图</strong></summary>

从解压的 1.5.0 源码根目录开始，在 Windows 中使用独立的 Python 3.10+ 环境。最后一步需要可用的原生 CAD 主机及单独的运行授权。

```bash
py -3 -m venv .venv-saturncad
.venv-saturncad/Scripts/python.exe -m pip install ".[intake,autocad]"
.venv-saturncad/Scripts/python.exe -m saturncad mechanical examples/shaft-c.json work-c.json
.venv-saturncad/Scripts/python.exe -m saturncad build work-c.json work-c.dxf
.venv-saturncad/Scripts/python.exe -m saturncad oqa work-c.dxf --job work-c.json --domain mechanical --mode standard
.venv-saturncad/Scripts/python.exe -m saturncad publish work-c.json work-c.dxf native-c --verify-native
```

</details>

纯 DXF 不依赖 AutoCAD；PDF 与图片预检使用 `intake` 附加依赖。原生 DWG/PDF 需要已授权的 Windows 完整版 AutoCAD 及可用出图配置。Poppler 用于渲染对照，正式交付仍需要视觉与专业复核。

## 兼容性速览

详细证据与限制见[兼容性矩阵](references/engineering-compatibility.md)。

| 环境 | 状态 |
| --- | --- |
| Python / DXF | 已实现，不要求安装 AutoCAD |
| Windows 完整版 AutoCAD 2023 | A-02 与米制底板样本完成原生编辑恢复对照，纸面和工程签认单独进行 |
| AutoCAD 2021 / 其他版本 | 原生验收待验证 |
| AutoCAD LT | 实验性 DXF 交换，LT 2027 实机验收待完成 |
| macOS | 不支持 Windows COM 原生路径，纯 DXF 流程尚未独立验证 |

## 常见问题

<details>
<summary><strong>没有安装 AutoCAD 可以使用吗？</strong></summary>

可以使用基于 Python 的可编辑 DXF 工作流。原生 DWG/PDF 出图是独立流程，需要受支持的 Windows AutoCAD 环境。

</details>

<details>
<summary><strong>可以修改已有图纸吗？</strong></summary>

支持限定范围的 DXF 图元修改及同源图纸差异检查，不保证任意历史 DWG 的完整编辑和专有对象保留。

</details>

<details>
<summary><strong>支持仿真、三维装配、BIM 或 CNC 编程吗？</strong></summary>

这些不是当前正式版已确认的能力。SaturnCAD 目前专注于可编辑二维工程制图与验收。

</details>

## 开发计划

- [x] AutoCAD 二维绘图与验收
- [ ] AutoCAD LT 兼容（Experimental，可选 DXF 交换。LT 2027 实机验收待完成）
- [x] SolidWorks 建模与装配 — [独立项目 OmniSolidWorks Skill](https://github.com/Haruhi764/OmniSolidWorks-Skill)
- [ ] Revit BIM 建模

后续功能尚未集成，具体支持范围见 [验证记录](references/validation.md)。

## 反馈与贡献

欢迎提交 [Issue](https://github.com/Haruhi764/SaturnCAD-Skill/issues)，附软件版本及脱敏复现。现有绘图工作流见 [V1.1 文档](references/v11.md)，类型验收见 [V1.2 验收说明](references/acceptance-v12.md)，LT 用户可选用 [Experimental 测试包](references/lt-compatibility.md)。贡献方式见 [CONTRIBUTING.md](CONTRIBUTING.md)。二维工程图仍需人工专业复核。

项目采用 [MIT 许可证](LICENSE)，第三方许可见 [来源说明](references/provenance.md)。如果这个项目对你有帮助，欢迎 Star。


## 用户社区与技术反馈

<p align="center"><img src="assets/saturncad-community-card.svg" width="560" alt="SaturnCAD official QQ community — 313181842"></p>

**SaturnCAD 官方技术交流群 · QQ 群号：`313181842`**

欢迎加入交流群，讨论安装使用、问题反馈、软件兼容性测试及新功能建议。可复现的问题也欢迎提交至 [GitHub Issues](https://github.com/Haruhi764/SaturnCAD-Skill/issues)，附上 CAD 版本、操作系统及脱敏示例。请勿上传涉密图纸或许可证信息。

---

<p align="center"><img src="assets/saturncad-precision-crystal.svg" width="96" alt="SaturnCAD logo"></p>
<p align="center"><strong>SaturnCAD · Draft / Verify / Deliver</strong></p>
<p align="center"><a href="CONTRIBUTING.md">参与贡献</a> · <a href="https://github.com/Haruhi764/SaturnCAD-Skill/issues">问题反馈</a> · <a href="https://github.com/Haruhi764/SaturnCAD-Skill/releases">版本下载</a></p>

## 相关项目 · 二维制图与三维建模

| <img src="assets/saturncad-precision-crystal.svg" width="88" alt="SaturnCAD"> | <a href="https://github.com/Haruhi764/OmniSolidWorks-Skill"><img src="https://raw.githubusercontent.com/Haruhi764/OmniSolidWorks-Skill/main/assets/brand/omnisw-logo.svg" width="88" alt="OmniSolidWorks"></a> |
| :---: | :---: |
| **SaturnCAD** | **[OmniSolidWorks](https://github.com/Haruhi764/OmniSolidWorks-Skill)** |
| 二维工程制图 · Draft / Verify / Deliver | 三维机械建模 · Model / Assemble / Verify |

[更新中心](references/update-center.md)可检查版本。本版通过安装 ZIP 或 Wheel 独立安装，未提供生产签名的托管在线安装。
