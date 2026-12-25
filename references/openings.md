# 从二维实画几何推断建筑开口

`saturncad.openings.infer_openings` 只读分析 ezdxf 重开的模型空间。无需图层命名约定。判定只使用几何、实体类型、单位和段的来源句柄，不读取图层名、文字、业务角色或扩展数据。没有自动修复、合规检查或设计意图签认。

```python
import ezdxf
from saturncad.openings import infer_openings
from saturncad.semantics import impact_for

doc = ezdxf.readfile(path)
r = infer_openings(doc, tolerance_mm=0.01)
doors = [f for f in r["features"] if f["kind"] == "door_opening"]
if doors:
    related = impact_for(r, doors[0]["members"])
limited = bool(r["summary"]["limits"])
```

## 输入和范围

- 签名为 `infer_openings(doc, *, tolerance_mm, mm_per_unit=None)`。`tolerance_mm` 必填。位置、长度、误差统一以毫米输出，方向和扫角以度输出，忽略出图比例。按 `$INSUNITS` 支持英寸、英尺、毫米、厘米、米，其他单位和无单位图需显式传入每模型单位的毫米数。显式值优先，`units.source` 为 `override`。两项数值须为正实数且在 `[1e-100, 1e100]`，不接受布尔值。单位无法确定或参数非法时抛出 `ValueError`。
- 读取 LINE、ARC、普通二维 POLYLINE、LWPOLYLINE，包括正负 bulge。支持任意平面旋转、正负 Z 法线和非零高程。只在同一 WCS 高程内组合几何。分解多段线后保留实体句柄和零起算的段序号。共线相接的直段可共同提供证据。
- 不展开 INSERT、外部参照、布局、填充、代理对象和尺寸图块。多段线按中心轨迹分析。倾斜平面、非平面线、厚度和其他未覆盖对象见 `summary.ignored`。同一高程的不同图层可以相互支持，叠放的方案或视图可能串组。

## 读取报告

`schema="saturncad.semantics.v1"`，`detector="saturncad.openings.v1"`，`scope="modelspace_xy"`，始终 `requires_review=True`。报告含 `units`、`tolerance_mm`、`features`、`summary`、`limitations`、`budgets`。`dependencies=[]`，`impact` 为空变更集的结果。可将同一报告直接交给 `semantics.impact_for` 找到同组相关句柄。尺寸依赖须由其他检查提供。

每个特征提供报告内 `id`、`kind`、本体句柄 `members`、额外证据句柄 `support`、`confidence`、证据代码 `evidence`、实测参数 `parameters` 和不确定性 `uncertainties`。两组句柄不重叠。多个几何段可能来自同一实体，定位时应同时查看参数中的 `handle` 和 `segment`。标识用于本次报告内引用，重新分配句柄、编辑顶点或改变分段后可能变化。

| kind | 解释与计数 |
| --- | --- |
| `door_opening` | 一处具备门扇和两端墙面证据的开口。单扇和双扇均计一处。`leaf_count` 和 `leaves` 给出扇数与逐扇证据 |
| `swing_candidate` | 有摆动图形或弧与断口相合，但半径实线、两端墙面、连续性或唯一性证据不充分。与已占开口冲突的重复摆动也留在此类 |
| `window_band` | 成对墙面在两端停止，内侧至少两道可区分的平行线跨过断口。只说明形似窗带，可能是其他填充 |
| `band_candidate` | 单道线配合两端回边，或有框平行线叠放在贯穿的墙面线上。不能据此断言墙已开洞 |
| `wall_gap` | 匹配的两道墙面存在未分类断口，可能只是两件独立图形的间隔。这类断口可能与弱摆动线索指向同一位置 |
| `wall_segment` | 两条平行实画线在共同投影范围内连续。`linked_openings` 指向其约束的候选，独立条带保留低置信度。`length_mm` 只计共享跨度 |

`summary.by_kind` 与 `by_confidence` 按特征计数。`single_doors`、`double_doors` 和 `door_leaves` 只统计 `door_opening`。`linked_wall_segments` 统计参与开口关系的墙段，包括未分类断口。`swing_arcs` 为进入摆动搜索的弧数。`segments` 为读取的有效直段数。`model_entities` 为已遍历对象数。`limits` 非空时检索不完整，`limitations` 增加 `partial_search`，各项也附加同名不确定性并取消 `high` 等级。不同类别可共享几何，不宜将类别相加当作建筑构件数。

## 如何复核一扇门

1. 各叶的 `arc` 指向原始弧，`hinge_mm` 取弧心。检查 `radius_mm`、`open_tip_mm`、`closed_tip_mm` 和从闭合位置转到开启位置的有符号 `swing_deg`。算法尝试两种端点分配，不预设 ARC 起点的用途。
2. `open_edges`、`closed_edges` 只放实画引用。空数组表示该位置由弧和墙端推断。`open_stroke` 和 `closed_stroke` 区分 `exact`、`trimmed`、`outlined` 和空值。`*_end_error_mm` 为端点与半径两端的最大偏差，窄框用两侧中点计算。
3. `stations_mm` 是待核对的两端站位。单扇取铰点与闭合端，双扇取外侧铰点。`nominal_span_mm` 为站位距离。`boundaries` 逐端给出终止点 `terminal_points_mm`、沿轴向偏移 `axial_offsets_mm`、实画墙面段 `faces` 和匹配回边 `jamb`。`measured_span_mm` 取匹配墙面断口宽度的均值，可能与名义跨度不同。`wall_depth_mm` 是两道线的间隔，单道线时可以为空。`z_mm` 单独记录。
4. `opposed_ends` 表示找到相向的终止证据且未检测到同位置的贯穿线。`through_segments` 列出跨越两端的原始线段，`wall_cut_verified` 固定为假。局部断笔、不同构件叠合、分段延续和绘图误差都可能造成歧义。
5. 双扇还核对两条闭合半径是否反向共线、闭合端是否相遇。`meeting_error_mm` 记录间距。相反开启侧和闭合留缝分别产生 `opposite_swing_sides`、`meeting_clearance`。缺少某一扇的半径实线时只保留组合线索。

## 判据与限制

以下物理尺寸均为当前搜索假设，不能作为工程标准使用。

- 摆动弧半径搜索约 220–3000 mm，扫角 25°–155°，半径须大于容差的 20 倍。孤立四分之一圆弧不产生门。径向实线要求端点吻合，或只沿半径缩短至多半径的 7.5% 且不超过 65 mm。窄框还需两侧夹住半径，间距 12–100 mm，两端都有连接线。穿过弧心但无限延长的直线不能充当半径。
- 墙面证据须向开口外延伸。搜索 50–650 mm 的平行面间距，铰点或门扇端部允许轴向内缩至多名义跨度的 12% 且不超过 120 mm。单道墙线须有精确开启半径，两侧材料延伸也须足够。双扇的半径比在 0.35 至其倒数间，闭合端可留小间距，通常不超过半径的 2.5% 和 25 mm 中较小者。
- 在 150–18000 mm 的共线断口中搜索成对墙面及跨口线，断口宽度至少为面间距的 1.15 倍。相邻内线至少相隔 5 mm 和三倍容差中较大者。`rails` 保留各道实画段，`rail_offsets_mm` 相对第一站沿站位连线左法向量测。贯穿墙体的有框条带只保留弱线索。孤立长条也可能是家具、表格或构件边框。
- 置信等级是几何证据强弱。双面墙端、实画开启半径和无明显冲突可支持 `high`。推断缺失姿态、有留缝、短半径线、单道墙线或窗带通常为 `medium`。无法确认用途或关系不充分时为 `low`。没有候选不能证明没有开口。
- 方向分组、共线区间归并及按尺度划分的空间索引用于限制搜索。默认最多遍历 80,000 实体、读入 160,000 段、执行 3,000,000 次探查、每次局部查询 1,536 项、保留 20,000 特征和 20,000 个待核对墙面对。单条合并链最多 128 段。浮点分辨率不足、容差大于 40 mm、密集索引或预算耗尽均会留下 `summary.limits`。读入 DXF 的成本另计。
