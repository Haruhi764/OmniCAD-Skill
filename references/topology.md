# 二维几何拓扑预检

`saturncad.topology.inspect_topology` 只读检查用 ezdxf 重开的 DXF 模型空间。返回普通 Python 字典，可用 `json.dumps(result, allow_nan=False)` 序列化。它不调用审计修复，不展开块，不改图，也不做专业签认。

```python
import ezdxf
from saturncad.topology import inspect_topology

doc = ezdxf.readfile("sample.dxf")
result = inspect_topology(
    doc,
    tolerance_mm=0.01,
    layers=["OUTLINE", "GUIDE"],
    boundary_layers=["OUTLINE"],
)
errors = result["by_severity"].get("error", 0)
pending = (not result["complete"]) or bool(result["by_severity"].get("review"))
```

## 检查范围

| 关键字参数 | 默认值 | 含义 |
| --- | --- | --- |
| `tolerance_mm` | `0.01` | 正的物理长度，用来筛选短边、小半径、微缝及控制曲线近似 |
| `model_units` | `None` | 明确指定模型单位，例如 `"mm"`、`"cm"`、`"m"`、`"in"`、`"ft"` |
| `mm_per_unit` | `None` | 显式指定每模型单位的毫米数，与 `model_units` 互斥 |
| `layers`、`handles` | `None` | 单个字符串或字符串集合，两个选择器取交集。空集合不选任何实体 |
| `boundary_layers` | `()` | 在已选子集内，要求指定图层按高程分别组成闭合、无分支的边界网络。不会扩大选区 |
| `max_entities` | `100000` | 最多遍历的模型空间实体数，包括过滤掉的实体 |
| `max_segments` | `200000` | 直线、原生弧和离散弦的总预算，样条另计控制点，退化路径也占预算 |
| `max_candidates` | `500000` | 所有相交和端点筛选共用的包围盒候选对上限 |
| `max_findings` | `1000` | 保存的明细数上限，达到上限后继续计数 |

图层名使用 ezdxf 表项键，句柄使用大写。每个选择器的元素数至多为 `max_entities`。图层开关、冻结状态、实体可见性不参与过滤。图纸空间、块定义、外部参照内容不进入检查。未命中的选择条件会产生 `unmatched_scope`。若只选中一部分轮廓却要求闭合，开口结论只针对所选部分。

只比较同一图层、同一 WCS Z 的几何，Z 使用精确相等。处理与 XY 平行、法线为正或负 Z 的对象坐标系。实体之间的普通投影交叉、开放线条都可合法存在。默认只查各路径内部的接触、整路径重复和端点微缝。跨路径交点仅在显式边界网络或同一 HATCH 内检查。HATCH 的各环与其源图元相互隔离。

## 单位和分辨率

默认读 `$INSUNITS`，支持代码 1–17 和 21–24。单位缺失、无单位或未支持时返回 `unknown_units`，不按毫米猜测。调用方可显式覆盖，报告保留原始代码并标记 `source="override"`。纸张、显示精度和标注比例不改变几何检查。

- `tolerance_model = tolerance_mm / mm_per_unit`。参数和换算后的容差都须在 `[1e-120, 1e120]` 内，预算须为正整数。非法选项抛出 `ValueError`。读取文件失败由调用方处理。
- 线段的数值尺度取端点和圆心各 XY 分量的最大浮点间距的 2 倍，再加弦长与半径较大者的浮点间距的 16 倍。它按局部几何计算，不使用全图包围盒放大容差。`resolution` 给出端点最大间距 `max_ulp_model`、最大数值尺度 `max_epsilon_mm` 及弦近似的 `max_chord_error_mm`。
- 路径数值尺度达到模型容差的 1/4、非零几何难以与舍入区分或弧高低于分辨率时，分别以 `resolution_limit` 或 `curve_resolution` 标记覆盖不足。数值范围过大、角度精度不足也会单独报告。与三角计算相关的极小接缝可按数值尺度接合，计入 `numeric_joins`。显式直线端点保留存储值，不自动吸附。
- 圆弧、圆、带符号的 bulge 直接计算有限区间交点，包括越过零度的弧、优弧、相切、同圆重叠和相邻边的第二个交点。近共线直线在判向不稳时按存储浮点数的精确分数复核。近相切的双根可能合为一次接触。`epsilon_mm` 是数值判别尺度，不能当作病态交点的位置误差上界。
- 椭圆按长半轴 `R` 和参数步长 `Δ` 控制 `R·Δ²/8`。非有理夹持 B 样条分解为 Bézier 段，按控制点相对同参数线性弦的最大偏差递归二分。目标弦偏差每侧至多为 `tolerance_mm/8`，另有浮点误差。相交明细的 `chord_error_mm` 合计两侧弦偏差。弦相交仅作推断，近切、小环和偏差范围内的接触可能漏检，交点坐标也不保证落在原曲线上。

## 结果约定

`schema` 固定为 `saturncad.topology.v1`。`status` 按下列顺序取值。

| 值 | 意义 |
| --- | --- |
| `incomplete` | 有未覆盖、未命中、未检查完或明细截断的部分。已发现的问题仍然有效 |
| `errors` | 已执行所声明的检查，出现几何错误或显式边界约束冲突 |
| `review` | 只有需复核的线索 |
| `no_findings` | 在给定选区、精度和检查范围中未发现问题 |

`complete` 只表示这组有限检查的执行和明细完整性。消费端应同时看 `by_severity`、`by_code`、`coverage.reasons`、`coverage.skipped_types`、`coverage.ignored_types` 和 `counts.approximate_paths`。没有输出通过、合规或签认字段。`incomplete` 可以同时含有 `error`。同一实体可对应多项发现，数量不等于不合格图元数。

`counts` 记录遍历、选中、读取完成的实体数，解析的路径和边数，开闭路径数，近似路径数，候选对数，实际预算消耗与明细丢弃数。无有效边的路径不计入开闭分类。`findings` 的每项含 `code`、`severity`、`confidence` 和 `refs`。`severity` 为 `error`、`review` 或 `coverage`。`confidence` 为直接观测 `observed` 或推断 `inferred`。引用含 `handle`、`type`、`layer`，可另含 `z`、`loop`、`segment`、`end`。环和段从零起算，含离散曲线的路径按展开后的弦段编号。`at`、`other` 是 WCS 模型坐标 [x, y, z]，`distance_mm` 与 `distance_model` 分别是毫米和模型长度。重叠位置只给一个代表点。

| 主要代码 | 解释 |
| --- | --- |
| `zero_length`、`zero_sweep`、`invalid_radius`、`collapsed_spline`、`non_finite` | 零长、零扫角、非正半径、控制点全部重合或非有限值。无法继续解析的实体还会计入 `invalid_geometry` 覆盖原因 |
| `short_edge`、`small_radius`、`near_zero_signed_area` | 短边、小半径、代数面积近零。自交环也可能面积抵消，这些线索需要复核 |
| `duplicate` | 完整几何签名相同。链比较消除反向和闭环起点差异，反向时同时反转弧向。全圆与整周 ARC 可匹配。每个重复项引用同组的首项 |
| `micro_gap` | 同组尚未接合的开放端点互为最近候选，距离大于零且不超过模型容差。并列时取扫描先遇到的一项。`sub_resolution` 标记距离是否落入数值尺度。单根短直线自身不构成微缝 |
| `closure_flag` | 有闭合标志位的路径端点重合但标志未置位，供复核 |
| `open_boundary`、`boundary_branch` | 显式边界开放端点网络的节点度为 1 或大于 2。若该层含跳过的几何，则保留微缝线索并暂停度数判错 |
| `boundary_gap` | HATCH 按存储顺序相邻边未接合，包含首尾，或声明闭合的路径断开。`within_tolerance` 标记是否在容差内。需核对边顺序和方向 |
| `self_intersection`、`self_touch`、`self_overlap` | 路径内穿越、接触或回叠，排除正常相邻接点。普通路径只提示复核 |
| `boundary_intersection`、`boundary_touch`、`boundary_overlap` | 边界路径间穿越、接触或重叠。明确的边界穿越与回叠可判错，接触及近似结果保留复核 |

## 覆盖和开销

支持 LINE、ARC、CIRCLE、LWPOLYLINE、普通二维 POLYLINE、ELLIPSE、显式控制点的 1–8 次非有理夹持 SPLINE、HATCH 多段线环及由上述线和曲线组成的边路径。多段线按中心线处理。椭圆和样条的整形重复以存储参数签名为限。不同分段表示、局部重合、近似平行线和相近尺寸不会一概归为重复。端点筛选不搜索到边内部的缺口。未检查孔岛包含关系、填充规则、轮廓用途、线宽外包络及三维实体关系。

拟合点样条、有理或周期样条、倾斜平面、三维多段线、厚度、INSERT 和其他未支持几何会留下覆盖记录。文本、标注、点等非目标对象只计入忽略项。HATCH 中遇到无法读取的子路径会停止解析该实体，先前发现仍保留。

边和端点都采用 X 扫描配合 Y 区间筛选，闭环签名用线性最小旋转。典型时间上界为 `O((n+k) log n)`，`k` 为实际候选对数，存储量随实体、边、节点及保留明细线性增长。密集重叠可能产生大量候选，达到预算即停止相关扫描并返回 `incomplete`。明细截断仍累计已执行检查的数量。预算限制的是预检过程，读入 DXF 本身的资源开销由调用方负责。
