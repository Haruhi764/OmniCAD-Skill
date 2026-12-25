# 从指定见证点提出原生尺寸

`saturncad.dimension_proposal` 处理可重建的 SaturnCAD v2 清单。工程师先确定哪些特征需要标注、方向、标称值和比较分辨率。程序只测量指定特征，整批排版，保存并重读 DXF。成功返回待审清单和证据。不会推断缺少哪些设计参数，也不会自动签认。

## 两个已确认孔的横距

以下要求文件对应 `examples/spacing/job.json`。该合成清单有两只半径 4 mm 的圆，圆心为 `(0, 0)` 和 `(60, 0)`，图纸比例为 1∶1，尺寸图层为 `DIM`。示例绑定清单。从项目根目录运行下列命令，在新的 `spacing-review` 目录查看复核候选。使用既有 DXF 作证据时还须在请求中填入 `input_sha256` 并传入 `--seed`。

```json
{
  "version": 1,
  "drawing_id": "PROP-1",
  "manifest_sha256": "a2cb9c890954e10f4f5b726d89362b3afab4d2d7bb264856420fa998e2c5d248",
  "source": "合成工程师要求 A-1",
  "dimensions": [
    {
      "id": "pitch",
      "intent": "标注已确认孔中心横向距离",
      "from": {"entity": "left", "feature": "center"},
      "to": {"entity": "right", "feature": "center"},
      "direction": "horizontal",
      "nominal_mm": 60,
      "resolution_mm": 0.01
    }
  ]
}
```

~~~text
python -m saturncad compose examples/spacing/job.json spacing-review --request examples/spacing/requests.json
~~~

```python
from pathlib import Path
import json
from saturncad import records
from saturncad.dimension_proposal import propose, verify_readback

root = Path("examples/spacing")
job = json.loads((root / "job.json").read_text(encoding="utf-8"))
requests = root / "requests.json"
candidate, proof = propose(job, requests)
verified = verify_readback(job, requests, Path("spacing-review/candidate.dxf"))
assert records.specification_digest(candidate) == verified["output_manifest_sha256"]
```

`propose(job, requests)` 接受独立 UTF-8 JSON 文件路径或已解码的字典。文件模式会拒绝重复键。字典模式要求调用者已检查原始 JSON 重复键。可以指定 `scratch` 指向已有的临时文件父目录。两次内部 DXF 往返均在独立临时目录进行。调用方提供的文件只读。

## 约束和指纹

| 输入 | 解释 |
| --- | --- |
| `version`、`drawing_id`、`manifest_sha256` | 要求格式版本为整数 1。图号须与原清单相符。用 `records.specification_digest(job)` 对原始清单对象计算指纹，保留数值类型及数组顺序。 |
| `source`、`dimensions[].intent` | 分别给出工程要求来源和该尺寸的具体意图，均须为非空可打印文本。指纹可检查版本一致性，无法证明工程师身份。 |
| `input_sha256`、`drawing` | 指定实际源 DXF 时同时提供请求字段 `input_sha256=records.digest(path)` 和调用参数 `drawing=path`。路径由调用者选择。文件须与同一清单的本地重建一致。省略二者时只验证清单重建，无法证明其他存盘文件的状态。 |
| `layer` | 可省略并沿用 `drafting.dimension_layer`。若清单未声明尺寸图层，必须给出已有图层名。禁止新建、猜测或覆盖已声明图层。 |
| `dimensions[].id` | 新实体的唯一 ID，最多 200 个 UTF-8 字节。保留旧实体 ID、顺序及原布局权限。 |
| `from`、`to` | 必须是精确的 `entity` 与 `feature` 组合。只支持模型空间 XY 平面 `CIRCLE.center` 和 `LINE.start/end`。同一线段的两个端点也可使用。不接受坐标替代、邻近匹配、块内推测或任意角度。 |
| `direction` | `horizontal` 取横坐标差绝对值，`vertical` 取纵坐标差绝对值，生成原生线性尺寸。`aligned` 取两点距离，生成原生对齐尺寸。 |
| `nominal_mm`、`resolution_mm` | 工程师提供的正有限数，统一使用 mm。分辨率是一格的宽度。实测与标称的偏差须不大于 `min(tolerance_mm, resolution_mm / 2)`，清单公差默认 0.01 mm。该比较用于复核输入一致性，不定义制造公差。 |

只接受表中声明的字段和结构。`drawing`、`scratch` 是调用参数。不得在要求内写入文件路径字段、签认标志、文字替代、任意基线或附加几何。更换目标清单或输入文件后，应重新核对工程意图及指纹，避免自动刷新旧要求。

## 提案如何形成

1. 校验清单、图纸、比例和制图配置。源 DXF 必须通过 `dxf.audit`、`records.clean` 及尺寸检查。任一 A 级问题、涉及尺寸的 B 级问题（包括旧尺寸与已声明图层冲突）、尺寸检查错误或覆盖不足都会中止。未声明工程基准时保留 `datum` 推断结果的复核状态。
2. 在实际读回的模型中按 SATURNCAD ID 绑定见证点。比较既有尺寸和本批请求的测量轴、无序端点与投影位置。反向、横平竖直的等效对齐尺寸也会被识别。投影位置相同但见证点不同会报 `ambiguous_stations`，交工程师判断。不同位置的同长度尺寸可以共存。仅在显式复用相同特征且测量轴一致时检查标称闭环与路径累积偏差。
3. 清单 `expected` 保存实际模型测量值。按显示单位换算并提升新尺寸的小数位数，最多 8 位。检查匿名尺寸块中的实际文字，换算为 mm 后与标称值相差不得超过半格。数值精度不足、零投影、无效显示、替代文字或舍入越界都会中止。
4. 沿测量轴的法向计算两个目标实体的支撑范围。用图纸比例把制图配置的纸面间距换算为模型长度，在两侧选取视口容纳且引出较短的初始基线。优先使用现有界线起点偏移。仅在原图无尺寸、未显式指定 `dimexo`、默认值不能避开圆周时，才在新清单将该全局偏移设为最大目标半径折算的纸面长度加原偏移。此设置会影响以后按该清单生成的尺寸，须人工复核。既有尺寸或显式样式限制了偏移且净距不足时，报 `fixed_extension_gap`。
5. 一次调用 `draft_layout.plan(..., balance_chains=True)`，仅允许移动本批新增尺寸的 `base`。既有几何、尺寸、引线及文字作为障碍保留。不自动认定工程尺寸链。无适用链时 `balance.accepted=false` 可以表示无需调整。检查求解是否完整、预算是否超限、输出是否只改变获准基线。
6. 重新构建、保存并读回。逐项核对模型空间实体顺序、原实体原始 DXF 记录、既有尺寸块图元、线端点与圆心半径、两端见证点的顺序、原生类型、图层、实际测量和显示、两条尺寸界线、视口和绘图审计。原实体之外只允许增加请求中的模型空间 `DIMENSION`。生成原生尺寸所需的匿名块和箭头资源随构建产生，图纸空间句柄可能重排。

## 范围、失败和复核

- 单批 1–16 个尺寸，要求文件最多 64 KiB。已有清单最多 4 MiB 的 UTF-8 JSON 序列化数据、2048 个实体、128 个尺寸和 20000 个累计顶点或边。每个 DXF 上限 32 MiB。沿用 `layout.max_lanes`，默认 12，单批 `数量 × (2 × max_lanes + 1)` 不得超过 1024。求解器另有自身上限。不可行表示本次受限搜索未找到可接受结果。
- 失败抛出 `ProposalError`。`code` 表示类别，`details` 提供有关阶段或冲突的诊断。整批撤回，无部分清单。任何异常都应停止发布。不要把手工删掉失败项后的另一批结果算成原批成功。
- 成功时每项追加一条 `scope=required`、`visual=true` 的复核要求，关联原实体和新增尺寸，记录整份独立要求的指纹。`records.trace` 会将其列为 `review_needed`。工程师仍须检查特征意义、尺寸必要性、图面和交付要求。程序不授予签认或放行。
- `verify_readback(job, requests, path, ...)` 从**原始**清单和工程要求重算，并独立核对调用方保存的 DXF。应使用相同版本、字体和构建方式，保留清单对象的图层声明顺序。跨构建比较允许保存元数据、新生成的合法图 GUID、生成器时间戳和无句柄 CLASS 记录顺序差异。CLASS 完整内容和数量仍须一致。第三方重写、换句柄及任意既有 CAD 文件不在支持范围。
- `readback=rebuild` 只证明内部往返。`readback=provided_dxf` 才有实际输出文件指纹 `output_dxf_sha256`。接入发布流程时应先独占写入暂存区，核对保存清单的 `output_manifest_sha256` 和文件重读结果，再送入已有的审查与签认流程。
- 见证点属于保存时的显式几何绑定，未建立或验证 AutoCAD 动态对象关联。以后移动原实体、改变比例或修改标注后，旧证据失效。`requires_review` 始终为真，`approval_verified`、`native_association_verified` 和 `release_ready` 始终为假。
