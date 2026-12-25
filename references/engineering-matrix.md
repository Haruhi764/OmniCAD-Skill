# 工程核查矩阵

M-02 管板上有 294 个 Φ25 圆。数圆可查图元，核对孔位需已审坐标，判断能否制造还需工艺和公差复核。

## 从用户输入选检查

| 手头材料 | 可直接做什么 | 结论边界 |
|---|---|---|
| 现有 DXF、单位和比较容差 | `inspect-engineering FILE --tolerance-mm 0.01 --report check.json`，查拓扑与尺寸见证点 | 0.01 mm 仅为示例。无单位图需确认 `--mm-per-unit`。几何相似只给候选，不能据此补定设计要求 |
| 已审 v2 清单和对应 DXF | 加 `--job JOB` 核对实体身份、几何、图层、单位、标注和图纸设置。清单容差缺省 0.01 mm | `drafting.chains` 检查共线、分段实测、见证连续、反向或重叠及已声明总长。文字要求本身不会变成数值约束 |
| 独立批准的尺寸或详图要求 | 分别加 [`--datums 要求.json`](datum.md) 或 [`--view-contract 视图.json`](detail-views.md)，核对指定尺寸、视口与见证 | 换图后重核句柄。无批准基准时，必要性、冗余和基准归属仍待确认 |
| 新图或授权调整 | `build` 从清单建图，`compose` 从指定可动项或[见证点请求](proposals.md)生成待审候选 | 先声明固定几何、可动尺寸线和可改引线，保留原图 |

## 专业与样例

下表数字来自[工程样例](../examples/engineering/README.md)，长度默认用 mm。[样例专测](../tests/test_next_corpus.py)只针对指定构造，通用命令不会自动执行这些断言。专业名按实际 `drafting.profile` 列出。

| 专业、输入与实际配置 | 能核对的约束或样例专测 | 候选和待验事项 |
|---|---|---|
| 建筑 · `architecture`。提供轴线、墙界、开口与层高 | A-01 平面有宽深尺寸链。样例专测对照 A-02 立面窗洞和 A-03 楼梯，两跑各 12 级，每级高 150，层高 3,600 | [`--openings`](openings.md) 提示墙段、缺口、门扇与窗带。跨图对应、通行、疏散待验 |
| 机械 M-01、M-01V · `mechanical`。提供孔心、槽端和剖面目标 | 清单核对圆弧、轮廓和尺寸。样例专测检查公切线、84 × 20 长槽及剖面开口。配套图有三个锁定模型视口 | 投影覆盖不能证明剖切关系或打印可读性。配合、公差与加工条件待验 |
| 机械 M-02、M-03 · `mechanical`。提供孔表、节距和分段见证 | 样例专测核对 294 个 Φ25 错列管孔、24 个周边孔及剖切命中的 12 孔。M-03 的 `plan.width` 链为 16 段共 652 | M-02 另有 3 个轮廓圆。[圆环与矩形阵列](semantics.md)候选不能代替错列孔表核对。热工性能待验 |
| 结构 S-01 · `architecture`。提供底板边界、锚杆轴距与剖切位置 | 640 × 560 底板双向尺寸链。样例专测核对前排锚杆的平面与正面投影 | 对称或阵列提示不能证明锚固、焊缝或承载力 |
| 景观 L-01 · `civil`。提供步道边界、半径与直段 | 样例专测展开多段线凸度，核对两端半圆半径 10,000、14,000，直段 30,000，总长 58,000 | 语义见证对含凸度路径仅取顶点。岸线样条、场地标高、坡度和排水需另验 |
| 土木 C-01、C-02、W-01 · `civil`。提供支座轴线、跨距、标高与涵孔 | C-02 核对 8 × 21,000 = 168,000 的跨距链。样例专测对照 C-01 支座和剖面，W-01 两个 3,000 × 3,000 涵孔与填充内环 | 标高文字只能证明所写数值。地基、荷载和水力计算待验 |
| 车间 P-01 · `workshop-layout`。提供设备外形、通道与设备表 | 核对柱网与分带尺寸链。样例专测检查 8 个工位区与宽 4,800 的中部通道 | 不能从设备外框推定运行包络、检修净距或物流方向 |
| 流程 · `food-process`。提供闭合节点及 `drafting.flow` 中的 `from`、`to`、`connector` 和可选 `label` | [流程专项测试](../tests/test_next_curved_flow.py)覆盖端口顺序、穿过已声明节点、终点标签越界。原生 LEADER 的首点是目标箭头 | 普通连线需另核可见箭头，线间交叉提示复核。工序和联锁待验。主样例集未提供流程图 |
| 英制 I-01 · 单独生成，无 `drafting.profile`。提供模型单位、显示格式和纸张 | 英寸模型，面板 126 × 72 in，12 × 20 个端口、24 个多重引线，ANSI B，1∶12。6 in 节距换算为 152.4 mm | 英制是单位选择。建筑分数显示精度不能代替物理容差。早期样本有打印测段和编辑抽样，当前版仍需原生验证和彩色复核 |

## 可复现命令

在源码根目录用已装依赖的 Python 运行，`PYTHONPATH` 指向 `src`。正文中的子命令省略了 `python -m saturncad`。使用新目录和新报告名，失败后保留现场。

```sh
python -B -X utf8 -m examples.engineering --out sheets
python -B -X utf8 -m examples.engineering.imperial inches
python -B -X utf8 -m saturncad inspect-engineering sheets/A-01.dxf --job sheets/A-01.json --openings --report openings.json
python -B -X utf8 -m saturncad inspect-engineering sheets/M-01V.dxf --job sheets/M-01.json --views --reflow --ink M-01V --report details.json
python -B -X utf8 -m saturncad inspect-engineering inches/I-01.dxf --job inches/I-01.json --reflow --ink Model --report panel.json
```

主导出生成 12 对 JSON/DXF 和一份 `M-01V.dxf`。配套图复用 `M-01.json`，保留 `SATURNCAD_SHEET` 并新增 `M-01V` 布局。I-01 由[英制入口](../examples/engineering/imperial.py)另行输出。

- **视口**　`--views` 查二维正交视口的物理比例、扭转、锁定、图层冻结和支持的剪裁。三个分图的纸面∶模型为 1∶1、3∶2、2∶1，合同 `expected_scales` 按视口句柄填分母 1、0.6666666667、0.5。`require_locked` 要求视口已锁定，`witnesses[].required_in` 指定必现视口。自动关联比例文字只作提示，未知遮挡待验。
- **尺寸**　`--reflow` 需 `--job`，在内存副本重建线性与对齐尺寸显示块，比较文字、锚点、线和箭头，不验证原生 CAD 编辑。
- **基准**　M-03 的 `plan.width.1` 从 (60, 408) 到 (96, 408)，实测 36。`--datums` 另按已批准的方向、见证坐标和 `value_mm` 核对。驱动尺寸必需，参考尺寸默认可缺。仅经批准才填写 `approved: true`。
- **文字**　[`--ink`](ink-bounds.md) 按布局名检查顶层 TEXT 和简单 MTEXT，可重复指定。确证字形重叠会阻断，字体不可核实或缺字时查看 `unverified`。纸空间检查不展开视口里的模型字、块、尺寸或引线。
- **边界与变更**　仅对确应闭合的网络指定 `--boundary-layer 图层名`。先看 [拓扑覆盖](topology.md) 和 `network_layers`。用 `--changed-handle` 传入变更前模型句柄，同组和尺寸见证仅构成复查范围。

### 编排与验收

```sh
python -B -X utf8 -m examples.engineering.alignment rails
python -B -X utf8 -m saturncad compose rails/original.json arranged --balance-chains
python -B -X utf8 -m saturncad compose examples/spacing/job.json spacing --request examples/spacing/requests.json
python -B -X utf8 -m saturncad audit sheets/M-03.json sheets/M-03.dxf --brief --report audit.json
python -B -X utf8 -m saturncad oqa sheets/M-03.dxf --job sheets/M-03.json --mode auto --domain mechanical --brief --report quality.json
```

[排布样例](../examples/engineering/alignment.py)用 `drafting.layout.dimensions` 授权移动 16 个分尺寸和总尺寸的 `base`。32 个分段见证点和总宽 652 保持不变，相邻分尺寸线的高度跳变由 15 次降至 0 次。普通 M-03 没有这份移动授权。

`--request` 与 `--balance-chains` 互斥。绑定已有 DXF 要传 `--seed` 并在请求中列 `input_sha256`。`checked_for_review` 时用输出的 `_INTERNAL_REVIEW/job.json` 复核 `candidate.dxf`。遇到 `withheld` 查看失败记录。

- `inspect-engineering` 的 `summary.state` 为 `failed`（有阻断）或 `incomplete`（覆盖不足）时都返回 2。二者并存时优先显示失败，同时读 `blockers` 和 `limitations`。本批 M-01 的零宽曲边已纳入见证点检查。宽线或数值不明时仍提示 `bulged_path_vertices_only`，超出检索预算时另记 `feature_budget`。返回 0 的 `review` 仍需复核，`approval` 为假。
- `audit` 看 `trace.blocking_requirements` 和 `trace.missing_formats`。制图 A 级问题会阻断。样例保留 `visual: true`，几何一致仍会有待验项。`oqa` 要读未验证项。
- 有独立角色合同后，按[验收规则](acceptance-v12.md)运行 `accept FILE --target dxf --domain mechanical --contract CONTRACT --job JOB`。专业须与清单一致。合同需给模型单位码、关键角色实值和数值容差。只有数量不能证明位置正确。
- 自动检查、原生重开与出图、独立目视复核、专业签认分别留证。任何候选或检查分数都不能代替[发布授权](release-authority.md)。

定向复核可分别运行以下测试。第一条检查流程连线，第二条按样例独立核对管板孔位和剖切。

```sh
python -B -X utf8 -m unittest discover -s tests -p 'test_next_curved_flow.py'
python -B -X utf8 -m unittest discover -s tests -p 'test_next_corpus.py' -k triangular_pitch
```
