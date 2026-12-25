# PDF 纸面验证

先分别核对纸幅、可见几何和重打印结果。图幅正确不能证明视口比例正确，配准后重合也不能证明原始长度相同。工具输出保留人工复核要求。

## 纸幅与单位

`paper.check_pdf(path, job, tolerance_mm=.5)` 以 `job["sheet"]["size_mm"]` 的宽、高为准。图纸空间选用 `paper_units="in"` 时，17 × 11 英寸仍填写 `[431.8, 279.4]`。模型单位由 `job["units"]` 给出。标注显示单位不影响纸面测量。

每页的 `size_mm`、`crop_mm` 和 `visible_mm` 分别对应 MediaBox、声明的 CropBox 和两者交集，已计入 UserUnit 和旋转。缺省 CropBox 使用 MediaBox。`crop_edge_delta_mm` 按 PDF 原始轴的左、下、右、上记录裁框相对纸框的有符号边差。尺寸及四边均在舍入前比较。`size_paper_units` 便于直接查看英寸或毫米数值。一个清单图幅仍要求恰好一页，多页会列出逐页结果，整体 `paper_and_crop_ok` 为假。

## 从 PDF 量一段已知长度

先在原始预览中定位一条端点清楚、完整且未被遮挡的直线，确认它对应的模型构件和独立已知长度。下例假设已复核第 1 页第 0 条路径。示例容差仅用于这次测量。

```python
from pathlib import Path
from saturncad import paper, reference_pdf

pdf = Path("sheet.pdf")
job = {"units": "in", "sheet": {"paper_units": "in", "size_mm": [431.8, 279.4],
                                "scale_denominator": 12}}
sheet = paper.check_pdf(pdf, job)
page = reference_pdf.extract(pdf, page_number=0)
print(page["paths"][:3], page["unsupported"])
line = paper.measure_line(page, 0, job, model_length=18, tolerance_mm=0.1)
print(line["expected_mm"], line["visible_length_mm"], line["within_tolerance"])
paper.preview(pdf, Path("visible.png"), dpi=144, page=1, box="crop")
```

预期纸面长度为模型长度乘以模型单位的毫米数，再除以比例分母。18 英寸在 1∶12 下应为 38.1 毫米，即 108 个物理 PDF 点。在 144 dpi 下，对齐像素边界的平头水平线应跨 216 像素。栅格包围框受线帽、线宽和像素取整影响。路径序号只适用于当前 PDF 的当前页，不能跨文件当作实体编号。裁断后的直线只量可见部分。不要拿曲线弦长、轮廓边、遮挡线或多个碎片推断整个视口比例。

## 配准与局部复核

- `reference_pdf.extract` 页号从 0 开始。`pdf-compare` 的 `--reference-page`、`--generated-page` 和 `paper.preview` 页号从 1 开始。配准一次比较指定的两页。`paint_profile` 记录选页和总页数。
- 控制点、复核区和叠图裁框以旋转后可见页左下角为原点，向右、向上为正。1 点等于 1/72 英寸。预览的 `region` 以所选框左上角为原点，填写像素 X、Y、宽、高。默认 `box="media"` 保留整张纸，`box="crop"` 显示可见裁框。
- 相似配准用前两对点拟合，至少再给一对不共线的核验点。仿射配准用前三对非共线点拟合，至少再给一对在两图中都独立的核验点。所有点都计入最大残差。用分布在不同位置的审核点，保留需要检查的构件作为独立证据。
- `matched_pairs` 的坐标在生成图纸面上。匹配直线的 `reference_length_mm` 和 `generated_length_mm` 各自取自配准前的物理纸面。`paper_measurements` 汇总最大长度差并提示镜像。缺失和多余路径需另看，最大匹配数不等于最小总位移。
- 路径按中心线或填充边界记录，支持平移、旋转、缩放、剪切、Form 边框、单个简单凸多边形裁剪及三次 Bézier 分段。区域计数按线、曲线或文字锚点是否相交计算。计数不等于图元或字符数。

复杂裁剪会标记 `unresolved_clip`，此时路径可能包含被遮挡部分。`W`、`W*`、`form_bbox_clip` 等标记仍保留供复核。文字过滤非绘制模式，位置取文字锚点，不能代替字形边界检查。虚线、线宽、颜色、填充绕组、可选图层、文字裁剪、混合、遮罩和覆盖关系都需要核对渲染。矢量提取无法证明专业语义或签认。

## 重打印

`paper.compare_reprints(first, second, dpi=100)` 逐页比较物理尺寸与旋转后的裁框边距。页数不同或零页返回不一致。物理边界不同时记录差值，跳过该页像素比较。边界一致时，使用本地 Poppler 和 Pillow 对整纸及可见框逐像素比较。两框相同只渲染一次。报告中的 `None` 表示未比较该项。

有限分辨率下相同的像素可能掩盖细节差异。结合原始纸面量测和局部放大图复核。此接口不验证结构、来源或是否确实由同一 DWG 重开后打印，也不会自动替代调用方已有的发布验收。

预览需要项目已有的 `[intake]` 组件和本地 `pdftoppm`。允许 48 至 350 dpi，整页上限 6400 万像素，局部上限 2400 万像素。非默认 UserUnit 首次渲染时用内存中的小型合成页探测本机渲染器是否已应用单位，避免重复换算。输出 PNG 必须是新文件。
