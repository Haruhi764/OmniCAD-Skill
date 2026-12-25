# 从重开的 DXF 恢复工程语义候选

`saturncad.semantics` 只读分析模型空间。结论是几何假设，供复核孔系、轴网、墙线、镜像、重复和尺寸见证点。不会签认设计意图、尺寸关联、编辑范围或制图合规性。函数接收 ezdxf 文档，调用者负责实际重开文件，接口不证明文件来源。

## 使用

```python
import ezdxf
from saturncad.semantics import infer_features, impact_for

doc = ezdxf.readfile(path)
report = infer_features(doc, tolerance_mm=0.01, changed_handles=handles)
summary = report["summary"]
review = report["impact"]
# 同一份变更前报告可以查询其他句柄，也可在 JSON 往返后使用。
other_review = impact_for(report, other_handles)
```

`changed_handles` 可用一个 DXF 句柄字符串或多个句柄，默认空。优先使用**变更前**同一图纸中的 `entity.dxf.handle`。已知 SaturnCAD 实体 ID 时可从 `dxf.indexed(doc.modelspace())` 取实体。分析本身不要求 XDATA、生成清单、文字内容或 CAD 应用。跨图复制、重新分配句柄、已删除对象均可能使事后查询失效。

`tolerance_mm` 与可选的 `mm_per_unit` 必须为有限正数。按项目已有的 `$INSUNITS` 映射支持英寸、英尺、毫米、厘米和米。无单位或其他单位需显式提供每模型单位的毫米数，否则抛出 `ValueError`。显式比例优先，`units.source` 会标明 `override`。坐标、长度和误差统一为毫米，角度为度，图纸空间比例与标注显示倍率均不参与。

## 读结果

字典版本为 `saturncad.semantics.v1`，固定 `requires_review=True`。只需统计时使用 `summary`。其中 `by_kind`、`by_confidence` 统计特征，`circles` 统计可读取的平面整圆，`pattern_circles` 仅统计孔系候选的不同成员，`witnesses` 按状态计数。`ignored` 列出未纳入的实体类型或原因，`limits` 列出检索截断或只做了部分分析的次数。缺少候选不能证明图上没有该设计。

每条 `features` 含报告内标识 `id`、`kind`、成员句柄 `members`、额外证据句柄 `support`、`confidence`、证据代码 `evidence`、实测参数 `parameters` 及不确定性 `uncertainties`。参数中的方向按无向直线理解，阵列的两轴相互垂直。以下阈值是筛选启发式，不是工程规范。

| kind | 成立条件与解释 |
| --- | --- |
| `hole_ring` | 同图层等半径整圆，按完整一周拟合相位与分度圆。逐个验证槽位残差与净距。通常至少 4 个，3 个须有孔层或分度圆线索。输出中心、分度圆直径、步角、相位、半径与误差。无分度圆支持的正方形提示也可解释为方阵。 |
| `hole_array` | 至少 3 个同层等半径圆，允许旋转的单排或正交阵列。核对行列数、节距、每格唯一占位、净距和残差。单排的第二个间距为 0。 |
| `axis_grid` | 同层两组近正交直线的共同跨度覆盖对方最外轴。轴线层或线型需每向至少 2 条，允许非等距。普通线要求每向至少 3 条、规则间距和端部外伸。 |
| `wall_pair` | 墙层上相邻平行线投影重叠至少为较长线的 80%，且不短于间隔的 4 倍。多组配对可以共享一条线，间隔不代表已确认的墙厚。 |
| `linear_repeat` | 未用作轴网的至少 3 条平行线，沿线端点对齐且法向等距。`direction_deg` 是线方向，`pitch_mm` 沿法向测量。 |
| `mirror_symmetry` | 同层尚未进入孔系候选的整圆，至少两对。明确轴线须穿过这组圆心的重心，投影落在有限轴段上。每个圆都必须在另一侧找到半径相符、双向唯一的镜像。输出句柄对和轴线句柄。 |

孔系先验证半径极差不超容差、中心间距能容纳圆和误差。符号、标注、中心线等图层线索会排除其整圆作为孔系成员。几何规律单独成立为 `low`，孔层提示可升为 `medium`，唯一且匹配的分度圆辅助证据可升为 `high`。分度圆只进入 `support`。其他特征用 `low` 或 `medium` 区分普通网格与有轴线提示或重复几何支持的候选。级别表示证据强度，不能据此判定孔是否贯通、可加工或属于某个零件。

## 尺寸与变更

`dependencies` 每条包含 `dimension`、类型、候选 `handles` 和逐点的 `witnesses`。每个点给出 DXF 字段、毫米坐标、匹配句柄、几何角色与误差。线性、对齐尺寸取 `defpoint2/3`，两直线角度取两组端点，三点角度取两端点及顶点，坐标尺寸取原点和测点。半径与直径同时校验 `defpoint`、`defpoint4` 所支持的中心、半径和实际弧段。尺寸文字、尺寸线位置和引线末端不作证据。

见证点状态有 `unique`、`ambiguous`、`unmatched`、`limited`。只在两个定义点共同唯一支持同一圆或弧时给出高置信圆尺寸依赖。普通点唯一匹配为中等，线段内部、部分缺失、歧义或受限时至多为低，无匹配为 `none`。始终 `association_verified=False`，没有验证原生关联对象。

`impact_for` 按给定句柄找 `feature_ids`、同组及辅助对象 `peer_handles`、直接关联尺寸 `direct_dimensions` 和同组对象涉及的 `peer_dimensions`。若输入尺寸，`dimension_sources` 返回可能的几何来源。歧义会保留多条可能依赖。不会继续沿同组对象、共享墙线或尺寸递归扩散。`unlinked_handles` 表示报告中没有可追踪关系，`search_limited` 表示报告含部分分析或检索上限。上述集合均不得直接作为修改白名单。

## 范围和开销

- 只处理模型空间近 Z=0、正 Z 法向且无明显厚度的几何。非有限数值或浮点分辨率粗于容差的坐标会被跳过。支持 LINE、CIRCLE、ARC、LWPOLYLINE、上述 DIMENSION。开口两点直多段线可用作直线，多段折线支持顶点与直段，直接调用 infer_features 的旧接口对含凸度的多段线仅用顶点。不展开 INSERT、外部参照、布局、标注图块或拓扑。
- 按层、半径和空间间隔分组。对混合组尝试共同圆心分带，子环至少 5 个成员且拟合环合计解释过半对象。间隔明显分离的视图最多拆分 8 层。近邻杂圆、相互穿插的视图、断线、遮挡、跨图层阵列以及非正交网格可能漏检。重复标记也可能与真实孔系形似。
- 使用排序、已占格集合和按尺度分桶的空间索引。不会生成全部格点、轴网交叉点、对象对或递归块图。每次索引查询至多检查 256 个对象，每个见证点保留至多 12 个句柄。每组轴网最多试 16 个邻组，镜像最多试 4 条轴。触限时查看 `limits` 与逐点状态，受限结果不能推断唯一性。

### 曲边多段线见证点

`inspect-engineering` 已启用 `infer_features(..., curved_witnesses=True)`。对零宽、同一平面内、分辨率足够的多段线，分别按有向弧段、直段和闭合段计算实际距离。弧心可作为半径或直径定义的证据，直线标注不会把一条虚拟弦当成轮廓。嵌入的弧段不会另计成孔。宽线、不可分辨的极小转角或退化段保留顶点证据并列入限制。所有匹配都需要结合设计复核，实际标注关联状态没有在此得到证明。
