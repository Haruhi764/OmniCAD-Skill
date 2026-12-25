# 自动选纸与选比例

`saturncad.sheet_choice.propose_sheets` 为**新设计的单视口图纸**返回可复核的候选。输入为完整模型清单，允许缺少 `sheet` 或仅给出部分纸面约束。函数只在内存中构建 DXF，不写回清单，不移动几何或标注，不调用 CAD，也不发布。返回值可以直接序列化为 JSON。

```python
from saturncad.sheet_choice import propose_sheets

result = propose_sheets(
    job,
    families=["ISO"],
    papers=["A3", "A4"],
    scales=[1, 2, 5],
    orientations=["landscape", "portrait"],
    clearance_mm=5,
    min_text_mm=1.8,
    limit=3,
)
for row in result["candidates"]:
    print(row["paper"], row["orientation"], row["scale_denominator"],
          row["min_clearance_mm"], row["reason"])
```

例如，原点附近一个 340 × 190 mm 的矩形，图层线宽 0.35 mm，采用默认图框和标题栏。上述设置先给出 A3 横向 1∶1，计入半线宽后的视口最小留白约 15.325 mm。另一个候选为 A4 横向 1∶2，纸张面积少 62370 mm²，最小留白约 19.325 mm。应由复核人决定是否接受细节缩小。

## 接口与约束

| 参数 | 含义 |
|---|---|
| `families` | 默认同时考虑 `ISO`、`ANSI`、`ARCH`。可以传单个名称或列表 |
| `papers` | 可选白名单，例如 `["A3", "ANSI B", "ARCH E1"]`。ISO 可写 `A3` 或 `ISO A3`。与家族条件取交集 |
| `scales` | 物理比例分母，例如 12 表示 1∶12。可传 1 至 24 个正数，范围 0.01 至 1000000。默认使用下方项目预设。放大比例需明确指定。若内置图签会舍入分母，拒绝该候选 |
| `orientations` | 默认横向和竖向，也可只给 `landscape` 或 `portrait`。只改变纸张宽高顺序 |
| `paper_units` | `mm` 或 `in`，与模型、标注显示单位分别计算。已有纸幅未指定纸面单位时沿用 mm。新选图纸默认 ISO 用 mm，ANSI 和 ARCH 用 in。v1 只用 mm |
| `clearance_mm` | 模型投影到视口四边的最小距离，默认 5 mm，允许零。不同于图框边距 |
| `min_text_mm` | 模型文字、标注和内置标题栏的最小名义纸面字高，默认 1.8 mm，必须为正 |
| `limit` | 返回 1 至 10 个候选，默认最多 5 个。空间不足时可以为空 |
| `mode` | 默认 `design`。复刻或照原图改绘请传 `mode="replica"`，此时不产生替代方案 |

所有参数均为关键字参数，只有 `job` 可按位置传入。清单中的 `sheet.scale_denominator` 优先且不可改。只指定比例时仅在这个比例下找纸。提交与固定比例或纸面单位冲突的选项会引发 `ValueError`。明确的 `size_mm`、`view_center`、边距、图框、标题栏、建筑刻度和 `drafting.paper` 全部保留。已同时给出比例、纸幅和中心的完整图纸返回 `sheet_already_defined`。如果原图比例仅出现在合同、自然语言或图签里，调用方应先传入明确约束或选择复刻模式。

候选的 `sheet` 是用于**新副本**的完整字段。经复核选定后，调用方可用 `{**job, "sheet": selected["sheet"]}` 构造待检清单。保留清单校验、DXF 回读、纸面及发布验收。

## 单位与视口读回

模型单位支持 v2 的 `mm`、`cm`、`m`、`in`、`ft`。`size_mm`、`left_margin` 和 `edge_margin` 始终是物理毫米，`view_center` 使用模型单位。设每模型单位为 M 毫米，每纸面单位为 P 毫米，比例分母为 D。

- 物理投影为 M / D 毫米每模型单位。
- 原生视口自定义比例为 M / (D × P)，从视口纸面高度除以其模型视高独立读回。
- 模型视高等于视口纸面高度（毫米）乘以 D / M。标注显示单位不参与换算。

英寸模型配 ANSI B 横向英寸纸面，传入 `papers="ANSI B", orientations="landscape", scales=[12], paper_units="in"`。候选的 `size_mm` 为 [431.8, 279.4]，自定义比例为 1/12。18 英寸构件投影长 38.1 mm。若仅将纸面单位改为 mm，自定义比例变为 25.4/12，纸上长度不变。模型单位改成 ft 时，同一构件长 1.5 模型单位。

## 排序与量测

助手通过 `dxf.sheet_geometry` 获取单视口尺寸。先按实际 DXF 实体、原生标注块、箭头和文字量边界，分图层线宽向外加半线宽。未指定视口中心时按这些边界居中。包含原生尺寸或随比例变化的引线时，各比例分别生成图形。固定模型文字随出图比例改变纸面字高。

先按分母从小到大，同一分母优先用较小纸幅，面积相同优先选择四边相对留白更均衡的方向。通过读回后，优先列出能进一步节省纸张面积的缩小方案，再补充其他可用选项。每项按最终纸幅、比例和中心重新生成，核对原生尺寸与显示缓存、图框、图签分格文字、视口、纸边和排布。采用现有 DXF 审计及排布检查。重复尺寸、标注重叠等 A/B 级问题会挡住候选。未声明专业预设时只借用排布检查，不向清单写入默认专业样式。

| 字段 | 读法 |
|---|---|
| `state` | `review_required` 有待审候选，`no_fit` 当前约束无可用候选，`not_applicable` 不适合自动选择或约束互斥，`search_limit` 已达读回预算且尚无候选 |
| `review_required`、`drawing_accepted` | 始终为 true、false。候选不代表专业签认 |
| `rejection_counts`、`rejection_examples` | 按检查阶段记录拒绝次数和样例。空间不足时给出最接近的缺口。图幅预筛与逐比例检查的次数口径不同 |
| `search` | 候选组合数、模型构建次数、读回次数和 `budget_exhausted`。有候选时也要注意是否达到上限 |
| `geometry_bounds`、`geometry_size_mm` | 不含标注的图形包围框（模型单位）及其纸面宽高，纯标注图可为空 |
| `model_bounds`、`ink_bounds_mm` | 含标注的模型边界及按线宽扩大的纸面投影。边界数组顺序为左、下、右、上 |
| `clearance_mm`、`sheet_to_ink_mm`、`paper_whitespace_mm` | 分别是视口至模型、纸边至模型、纸边至含纸面装饰全部图形的四边距离。顺序均为左、下、右、上 |
| `title_block` | 实测图签边框、与视口间隔、两行文字边界和各自格内最小留白，未启用时为空 |
| `dimension_samples` | 最多八条原生尺寸实测值。线性标注附显示单位、预期与缓存值。审计仍检查完整模型 |
| `area_saved_vs_first_mm2` | 相对第一项少用的纸张面积，负值表示用纸更多 |

## 数据依据和边界

纸幅按 [HP 全球纸张与介质尺寸表](https://support.hp.com/hr-en/document/bpq04022) 核对。ISO A0 至 A4 复用项目 `omnigb.PAPER_MM`。ANSI A 至 F、ARCH A 至 E 及 E1 至 E3 取表中英寸值，以 25.4 精确换算为毫米，避免把厂商取整显示值作为输入。目录名称不保证特定打印机支持该纸幅。

**以下为项目搜索预设**。比例列表、阈值、边距、图签和排序均不作标准条文或审批依据。

- ISO 纸幅尝试分母 1、2、5、10、20、50、100、200、500、1000、2000、5000、10000。其中 5、10、20、50、100、200 有 [EIT 工程制图资料中的常用比例示例](https://www.eit.edu.au/resources/best-practice-in-process-electrical-and-instrumentation-drawings-and-documentation/)。
- ANSI 和 ARCH 尝试 1、2、4、8、12、16、24、32、48、64、96、120、128、192、240、360、480、600、720、1200。大于 2 的这些分母可对照 [内布拉斯加大学 CAD 制图指南的比例因子表](https://nebraska.edu/-/media/projects/unca/offices-policies/business-and-finance-office/design-guidelines/cad/cad-drafting-standards.pdf#page=7)。换算直接用长度比，不抄表中的小数近似值。
- `scale_source` 标明来自清单、调用方或项目预设。预设有对应公开示例时，候选的 `scale_example` 指向返回值中的 `sources`。

搜索限 2000 个模型实体、80 条原生尺寸、250 个文字和引线实体、60000 个嵌套数据项、约 50 万字符以及 40 次最终读回。默认图框边距使 A4 竖向可用宽度为 175 mm，低于当前清单要求的 180 mm，助手不会自行缩减边距。字体缺失、无法量测的公差框或无法确认边界的图形会被拒绝。字形、线帽、曲线和打印样式的实际墨迹可能与 DXF 边界估计不同。仍需检查真实打印范围、字体、出图比例以及设计意图。
