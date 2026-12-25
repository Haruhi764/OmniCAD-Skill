# SaturnCAD-Skill V1.2.1rc1 变更与测试报告

本地分支 `fix/v1.2.1-feedback`，以远程 `main` 的 `fa12c1c` 为基线。候选交付用于维护者评审。

| Issue | 修复 | 验证范围 |
| --- | --- | --- |
| [#2](https://github.com/Haruhi764/SaturnCAD-Skill/issues/2) | 只读解析有效 ProgID 的 CurVer、CLSID 和 LocalServer32。安装列表、注册目标、运行版本分别展示或验证。显式年份冲突在写图前拒绝，原 DXF 保持可用。 | 模拟了 2023/2024/2027 共存、注册缺失、注册变化、ROT 实例不符。真实 2023 主机上的 2024 请求被拦截，未创建输出目录或触发断路器。 |
| [#3](https://github.com/Haruhi764/SaturnCAD-Skill/issues/3) | PDF 输出和修复后重新绑定准确 DWG 路径。SelectionSets 和 ModelSpace 的只读预检可重绑重试。修改及恢复按单次调用执行，已有 DWG/PDF 留存。 | 模拟 495 实体、过期代理、COM busy、Move 异常不重放及已出文件保留。实机使用完整版 AutoCAD 2023。 |
| [#7](https://github.com/Haruhi764/SaturnCAD-Skill/issues/7) | 补充输入至交付的流程、manifest 与 mechanical 区别、`revise` 边界、跨 Agent 标准安装和回滚。 | 核对 README、安装文档与 CHANGELOG。独立 venv 安装候选 wheel，`pip check` 通过，安装后构建 bracket，卸载后稳定 1.2.0 解释器仍可用。 |

## 离线验证

- Windows Python 3.12 运行 `python -m unittest discover -s tests -v`，55 项通过，包含基线的 44 项与新增的 11 项。
- `python -m compileall src` 退出码为 0。
- 既有 OQA 验收条件、manifest 单位兼容和五类验收规则保持原样。

## Windows COM 实机

| 测试 | 环境 | 实测结果 |
| --- | --- | --- |
| bracket 完整验收 | 完整版 AutoCAD 2023，6 个实体，A1，`--year 2023 --verify-native` | DWG 保存重开、5 类图元选择与可逆编辑、DXF 回读和尺寸校验通过。PDF 结构、A1 媒体、独立重打及视觉复核通过，最终 manifest 放行。 |
| 495 实体图样 | 完整版 AutoCAD 2023，合成 A1，`--verify-native` | 在候选开发版上完成原生保存重开、5 类图元编辑、回读与独立 PDF 对照，程序 OQA 13 通过、2 个视觉证据项分开记录。已检查预览。其后版本识别边界收紧，最终代码复跑了 bracket。 |
| 显式年份冲突 | 2023 注册目标，请求 2024 | 返回 `version_conflict`。原 DXF 保留，未启动目标原生作业，未写入 circuit.json。 |

AutoCAD 打印驱动的重复 PageMode 仍使用既有窄范围修复，独立重打与交付图像一致。保留本地原始与修复 PDF、DWG 和原生回读文件。

## 尚待验证与回滚

- 本机验证环境只有 AutoCAD 2023。AutoCAD 2024 的 495 实体 A1 原始复现、真实 2023/2024/2027 三版并存、LT 2027 实机仍待验证。Issue #7 的 Python 3.14.2 反馈来自单一用户。
- 在新 venv 安装本包 wheel 可并行保留 V1.2.0。回滚时切回原解释器及原 Skill 文件夹。保留原工作文件与失败记录。已有断路器或中断标记须由维护者检查后按既有命令处理。
- #4、#5、#6 的设计与测试清单见 [后续设计](references/design-backlog-v121.md)。
