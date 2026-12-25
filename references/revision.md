# 局部修订和恢复

`revise` 用于有匹配清单、稳定 SATURNCAD 实体 ID 的同源 DXF。请保留已复核的原图和原始 SHA-256。这个命令输出待复核的候选图，不提供原生 CAD 关联验证或交付签认。

## 使用

    saturncad revise job.json drawing.dxf changes.json revision-01
    saturncad restore revision-01/baseline.dxf ORIGINAL_SHA256 restored.dxf

`revision-01` 必须是新目录，`restored.dxf` 必须是新文件。将 `ORIGINAL_SHA256` 换成修改前独立保存的摘要。保留原来的 JSON 格式，无需提交句柄、关联表或额外豁免。

`changes.json` 示例

    {
      "input_sha256": "<原图的 64 位 SHA-256 十六进制摘要>",
      "operations": [
        {"op":"set_text","id":"description","value":"复核完成","reason":"更正说明文字"}
      ]
    }

每个目标 ID 只能出现一次。每条操作包含 `id`、`op`、`reason` 和对应的一个参数，不携带其他修改字段。

| 操作 | 适用对象 | 参数和范围 |
|---|---|---|
| `move` | line、circle、arc、polyline、text、mtext | `"delta":[10,0]` 表示按模型单位在 XY 平移。按原图逐点核对，不改变高度、弧角、凸度和宽度 |
| `set_text` | text、mtext | `"value":"复核完成"` 仅替换文字。MTEXT 可用 JSON 中的 `"第一段\\P第二段"` 分段。已有行内样式应保留相同的控制命令和样式段顺序 |

改字体、颜色、堆叠格式、列控制、对象样式或动态字段超出改字范围。若 TEXT/MTEXT 有 `ACAD_FIELD` 字典，需先检查字段来源。直接改显示缓存可能在重新生成后失效。

## 判断移动影响

1. **原有尺寸限制继续生效。** 只要清单含尺寸，移动模型几何仍需要显式重映射。即使没找到见证点也不能放行。普通独立文字仍可修改。遇到明确的 DXF 引用，例如 LEADER 的注释句柄、DIMASSOC 331/332、填充源边界或已识别的相关反应器，涉及的移动也会被拦截。需要变更这些关系时，请重新审查清单并重绘相应对象。
2. **几何重合只是候选。** 对每个模型空间 LEADER、MULTILEADER 分支检查箭头端点。按清单毫米容差换算到模型单位，检查有限线段、实际弧段、圆周、圆心和多段线边或顶点。单独检查未显式绑定的 LEADER 末端与移动文字的锚点。原接触丢失或从圆心变为圆周等情况进入失败复核。仅在移动后新增的接触会列出供检查。引线折点、普通穿越、圆弧的弦不会被当作箭头。
3. **保留移动前的证据。** 用[语义候选分析](semantics.md)分别检查源图和重开后的候选。比较受影响特征的种类、成员和支撑句柄。原有推断规律消失时保留候选供复核，停止发布。完整孔列一起平移、原成员关系保持时可以继续。若原成员仍在但相对位置改变，`relative_moves` 保留前后参数，需复核孔距、墙间距等设计意图。

报告中的 `association_verified` 始终为假。`direct_dimensions` 表示几何见证点候选，`references` 表示观察到的文件引用，两者都不证明原生重生成行为。`before`、`after` 为 [impact_for](semantics.md) 结果。仅改文字时不运行几何规律推断，这两个字段为空。`search_limited` 为真时，不能把无匹配解释成无关系。

此检查限于清单支持的模型空间二维对象和可观察引用。图纸空间、块定义等保留项参与[同源文件差异检查](engineering-evolution-round3.md)，不推断跨视口尺寸投影、文字含义、手工拼接的多段线箭头、外部参照、任意约束或原生动态关系。

## 检查结果和恢复

成功目录包含四个文件，最后才出现 `revised.dxf`。复核时同时检查以下内容。

| 文件 | 应核对的内容 |
|---|---|
| `baseline.dxf` | 原始字节备份。摘要应与独立保存的原图摘要和 `baseline_sha256` 一致 |
| `job.json` | 更新的清单。文件摘要应与 `job_sha256` 一致 |
| `revision.json` | `scope_diff` 为实际读回差异。核对 `changes`、`qa`、`fidelity`、`impact` 和 `impact.review_requirements`。`baseline_manifest_sha256` 是原始清单对象的规范化摘要 |
| `revised.dxf` | 重新打开并核对过的候选。文件摘要应与 `revised_sha256` 一致 |

出现错误时，先检查命令返回值。预检失败可以没有输出目录。保存开始后的失败会尽力写出 `revision-failure.json`，其中有 `stage` 和可取得的差异证据。`revision-candidate.dxf` 可能不完整，不能当作成品。不要覆盖或复用失败目录。检查并保留现场，必要时用可信原图摘要把 `baseline.dxf` 恢复到新文件，再用新目录重试。

恢复时先在目标目录所在文件系统完成复制，复核备份和副本，再以不覆盖方式发布。只恢复 DXF 字节，原清单和审批记录需单独保存。若磁盘已满、进程被强制终止或断电，可能只有部分诊断文件。缺少任一结果、存在失败记录或摘要不符时，不应使用该修订包。普通文件摘要不能代替独立签认。
