# DXF 文字墨迹复核

`saturncad.ink_bounds.inspect_ink` 在内存里读取一张布局的顶层 TEXT 和简单 MTEXT，给出放置后的 TrueType 轮廓外接框、成对筛选依据与共同填充点。输入是已加载的 ezdxf Drawing。调用过程不保存、不修复图形，不启动 CAD，不输出字体。调用方自行决定如何展示证据。

```python
import json
from saturncad.ink_bounds import inspect_ink

report = inspect_ink(doc, layout="Model", tolerance=0.0)
for pair in report["pairs"]:
    if pair["ink_state"] == "overlap_witness":
        print(pair["handles"], pair["witness"])
print(report["unverified"], report["limits_hit"], report["out_of_scope"])
payload = json.dumps(report, ensure_ascii=False, allow_nan=False)
```

`review_required` 始终为真，`drawing_accepted` 始终为假。二者表示本模块没有签认权限。命中只说明按下述字体和排字模型找到了两处填充共享的内部区域，不能据此决定应否移字、谁覆盖谁或纸面能否读清。零命中同样不代表图纸通过。

## 先看覆盖范围

- 每次只查一个已存在的 `layout`，默认 `"Model"`。坐标、长度和 `tolerance` 使用该布局的图形单位。纸空间请传实际布局名。不会跨布局比较、投影视口、折算纸面毫米或测量打印结果。
- 支持平面 XY、法向 +Z 的 TEXT，处理基线、左右中对齐、宽度因子、旋转、倾斜和镜像。FIT、ALIGNED 使用两端点定向和拉伸，要求默认宽度因子。非平面、非零厚度、退化拉伸等记入 `unverified`。
- 简单 MTEXT 支持九个附着点、方向向量优先于旋转、显式 `\P` 分行以及行距因子。缺省或零宽度按最长行的步进宽度处理。给出宽度时，保留的列宽只影响排字框，空白不填墨。预计需自动折行、内嵌格式、堆叠分数、字段、列、遮罩或特殊流向均单列未核。不会将富文本去格式后冒充原位置。
- `skipped` 分别计数隐藏或不打印的实体和无墨迹空白。忽略关闭、冻结、禁止打印的图层和 Defpoints。`out_of_scope` 计数遇到的 INSERT、DIMENSION、引线等文字载体，未展开块、属性和标注。不会检测同一实体内部自交，也不判断其他图元、裁剪、面域、透明度、绘制顺序、填充开关和笔宽造成的遮挡。
- `unverified` 按句柄记录具体原因。遇到缺字时整条文字退出测量，`missing_count` 是不同缺失码点数，`codepoints` 最多列前 16 个。检查 `limits_hit`、`truncated`、`details_truncated`、`counts.uncertain_pairs` 及 `counts.pairs_omitted` 后再解释零结果。达到预算时，已统计数量只覆盖处理到的位置。

## 如何理解不同层次的相交

`entities` 给出句柄、类型、字体文件名及来源、`cell_quad`、`outline_bounds`、非空字形数、行数和有效大写高度。外接框顺序为 `[xmin, ymin, xmax, ymax]`。非空字形数按出现次数计。`pairs` 是实体候选对的明细，按确有共同点、待定、分离的顺序保留。各列回答不同问题。

| 字段 | 证据 |
|---|---|
| `cell_overlap` | 两个名义排字四边形有面积重合。包含字间空白、下降部预留和 MTEXT 列宽 |
| `outline_bounds_overlap` | 两个整段轮廓的轴对齐外接框有正面积重合 |
| `glyph_bounds_overlap` | 至少有一对单字形的轴对齐轮廓框有正面积重合 |
| `ink_state` | 轮廓填充复核的结论，含未能确定的情况 |
| `witness` | 仅在找到共同内部点时提供，含布局坐标 `xy`、两边的字符位置 `indices` 和验证用的邻域半径 `clearance` |

`indices` 与 `handles` 顺序相同，从零开始，按解释后的 Unicode 字符计，空格和换行也占位置。TEXT 的常见 `%%d`、`%%p`、`%%c` 依 ezdxf 解释，MTEXT 的 `\P` 计一个换行。`clearance` 是该点周围已复核的轴对齐小方形半边长，不表示最近轮廓距离或最小可读间距。每个实体对找到一个点即停止。

| `ink_state` | 解释 |
|---|---|
| `separate_bounds` | 整段轮廓框分离，可能只有排字空白相撞 |
| `separate_glyph_bounds` | 没有相交的单字形框，例如另一段文字落在长串空格里 |
| `separate_ink` | 单字形框相交，按非零绕数填充和分带包络可排除共同内部区域，例如探针完全落在 O 的内孔 |
| `overlap_witness` | 两边在报告点附近都有填充，包含完全套入实心区域的情况 |
| `uncertain` | 边界接触、窄于证据尺度、数值不稳或细分上限内不能排除重合，需要人工查看 |

相切没有公共内部面积。`separate_ink` 不保证边缘间有净距。名义字框互不重合时，重音、负侧边距、下降部或超高汉字仍可能有墨迹交叠。实体初筛使用排字框与轮廓框的并集，避免用前者淘汰这类候选。

## 字体证据与几何模型

1. 直接使用样式声明的裸 `.ttf` 文件名。已装字体须在 ezdxf 现有缓存中有同名条目，文件位于 `C:/Windows/Fonts`，来源为 `installed_system`。不遍历目录，不按字体族猜文件，不跟随图内路径，不调用会自动选替代字体的接口。缓存来源不可核验时报告未核。其他平台可提供 `faces={"声明名.ttf": font}`，其中 `font` 是调用者已授权且完全在内存里的 fontTools `TTFont`，来源为 `caller_supplied`。本模块不替调用者证明映射与原机一致，不关闭调用者的字体。
2. SHX、大字体、未指明子面的 TTC、变体或彩色字形、未解析的样式变换和扩展字体信息均退出。拒绝 `.notdef`、缺少 A/x/p 指标、非空字符无轮廓、替换字符、组合标记、双向控制及已识别的复杂整形输入。`automatic_substitution` 为假。不能发现原文件在写入之前发生的所有文字替换。
3. 用 x 下沿定基线，A 上沿定大写高度，p 下沿估名义下降部。按 `hmtx` 步进，不做字偶距、连字或复杂整形。普通中部对齐采用大写高度，TEXT 的 MIDDLE 和 MTEXT 中部采用小写 x 高度。简单多行的基线间距为 `5/3 × char_height × line_spacing_factor`。这是明确的排字模型，使用轮廓极值测字体指标，特定渲染器使用控制点或不同字距时可能有差异。
4. 用 fontTools 展开复合字形和隐含在曲线上的点。先变换线段及二次贝塞尔曲线，再按各轴导数求极值。候选字形按 X、Y 极值切成单调弧，以端点和极值的 Y 坐标分带。横截线按非零绕数确定填充，反向内环可形成空洞，同向嵌套仍填充。验证内部点时扣除邻域中所有轮廓的投影。没找到点时继续用带内保守包络排除或细分，缺少采样命中本身不作为分离证据。
5. `tolerance` 默认为 0，有限且在 `[0, 1e140)` 内。证据半径至少为较小有效字高的 `1e-8` 和外接框坐标最大浮点间隔的 16 倍。增大它会让狭小相交更可能转为待定。它不膨胀外接框，也不搜索相邻文字的最小净距。浮点计算不能替代原生渲染、字体核对和打印复查。

## 成本与截断

`inspect_ink(doc, *, layout="Model", faces=None, tolerance=0.0, max_texts=5000, max_chars=60000, max_pairs=20000, max_work=2_000_000, max_details=500)` 返回可以直接编码为 JSON 的字典。无效选项抛出 `ValueError`。

| 参数 | 默认值 | 允许上限 | 计量 |
|---|---:|---:|---|
| `max_texts` | 5,000 | 20,000 | 布局中遇到的 TEXT 和 MTEXT |
| `max_chars` | 60,000 | 200,000 | 解释格式前的字符总量 |
| `max_pairs` | 20,000 | 100,000 | 实体初筛产生的候选对 |
| `max_work` | 2,000,000 | 10,000,000 | 未缓存轮廓框段数、字形查询、候选轮廓段及带内活动边的累计工作量 |
| `max_details` | 500 | 5,000 | 保留的成对明细，其余仍计数 |

五个限额均为正整数。每次调用最多四个已解析字体，系统字体累计打开预算 48 MiB。每字形至多 2,048 段。每个字体的原始轮廓缓存限制为 512 个字符、16,000 段，变换外接框缓存至多 4,096 项。实体先做空间筛选，长串按需建立字形包围盒树。每字形对至多 256 次自适应二分，深度至多 12。不会预建全体实体或字形的笛卡尔积。

`truncated` 表示检查因预算而停止。`interrupted_pair` 指明检查中途耗尽工作量时的实体对。`details_truncated` 表示候选对未全部返回明细，单独出现时可先看计数再按需增加明细上限。工作量和字体文件字节预算无法精确限制解析库的进程内存或运行时间。
