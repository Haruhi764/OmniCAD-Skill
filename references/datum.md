# 尺寸链与基准检查

`saturncad.datum.inspect_datums` 只读检查重开后的模型空间线性和对齐 DIMENSION。基准表示一组有方向的尺寸所用的具名起算点。模块不验证审批人、原生关联对象、GD&T 基准要素或制造公差，也不修改图纸。

## 接入

```python
import json
from pathlib import Path

import ezdxf
from saturncad.datum import inspect_datums

doc = ezdxf.readfile(path)
requirements = json.loads(Path(reviewed_path).read_text(encoding="utf-8"))
result = inspect_datums(doc, tolerance_mm=0.01, requirements=requirements)
summary = result["summary"]
findings = result["findings"]
# 缺少审核输入时只检查可观察事实并给出候选。
candidates = inspect_datums(doc, tolerance_mm=0.01)
```

完整签名为 `inspect_datums(doc, *, tolerance_mm, mm_per_unit=None, requirements=None) -> dict`。使用与工程语义模块相同的 DXF 句柄、毫米坐标和单位来源，可将 `checks[].handle` 与 `infer_features(doc)["dependencies"][i]["dimension"]` 关联。两个调用均可使用同一份读回文档和同一比例。不在内部重新打开文件或重复运行几何特征推断。

## 审核输入

下例对应合成文件 `simple.dxf`。句柄仅对该文件有效，接入时应换成实际保存的句柄，或按下述规则使用 SaturnCAD ID。

```json
{
  "approved": true,
  "source": "synthetic",
  "groups": [
    {
      "id": "top",
      "datum": "A",
      "angle_deg": 0,
      "points_mm": {"A": [0, 0], "B": [10, 0], "C": [25, 0]},
      "dimensions": [
        {"id": "AB", "handle": "2F", "from": "A", "to": "B", "role": "driving", "value_mm": 10},
        {"id": "BC", "handle": "43", "from": "B", "to": "C", "role": "driving", "value_mm": 15},
        {"id": "AC", "handle": "53", "from": "A", "to": "C", "role": "reference", "value_mm": 25}
      ]
    }
  ]
}
```

- 只有布尔值 `approved: true`、非空来源 `source` 和有效的非空 `groups` 才启用声明模式。调用者负责确认输入已经批准，禁止由图纸反推后自行标为已批准。未传、缺少批准标记或标为 false 时忽略其中的设计要求，进入推断模式。
- 每组有唯一 `id`、从世界坐标 X 轴逆时针计的 `angle_deg`、具名的 `points_mm` 以及非空 `dimensions`。角度按 180° 等效。不同方向、视图或起算基准应分组，组间不共享站点。可省略 `datum`，此时报告 `datum_unspecified`。提供时必须是组内点名。对断开的驱动路径报告 `datum_disconnected`。
- 每项的 `id` 在组内唯一。有 `handle` 时按十六进制字符串匹配实际模型实体，`id` 是要求标识。省略 `handle` 时按同名 SATURNCAD XDATA 精确匹配，沿用 `dxf.indexed` 的唯一性检查。选择器不可重复，同一实际尺寸也不能通过两个选择器重复满足要求。不会拿附近或同值对象替代指定对象。若重新分配句柄，需先复核身份映射。
- `from`、`to` 为组内点名，沿组方向的投影间距必须大于容差。`value_mm` 是独立批准的正物理长度，不能由当前显示数字代填。线性尺寸允许两端的垂向位置不同。会比较完整 XY 见证点和投影长度，原生见证点顺序反转不影响匹配。
- `role` 必须是 `driving` 或 `reference`。驱动尺寸必须存在。参考尺寸默认允许缺失，可加 `"required": true` 要求必须保存。已给出的参考值即使允许缺失，仍要检查其与批准要求是否一致。参考尺寸不会用于连接断开的驱动路径。
- 含未知字段、非布尔标志、重复选择器、无效站点或缺少必填项的已批准输入会抛出 `ValueError`。调用端应报告输入错误，不得静默改成推断模式。数值须为有限实数，绝对值至多 1e120，正量下限 1e-120。坐标的浮点分辨率须能表达指定容差。

## 结果与验收边界

`schema` 为 `saturncad.datum.v1`。顶层和 `summary` 均有 `status`，综合优先级依次如下。

| status | 含义 |
| --- | --- |
| `errors` | 有明确矛盾、关键缺失、见证点或实测偏差等错误。仍应查看是否还有覆盖缺口。 |
| `incomplete` | 缺少可用单位、身份索引歧义、无法读取实体或检索触限。 |
| `review` | 存在未声明的必要性、未知基准、冗余候选、文字替换或显示证据不足等事项。 |
| `no_findings` | 给定范围及要求中未发现问题。无审批签认含义。 |

`requires_review` 始终为 true，`approval_verified` 始终为 false。没有批准输入时不会输出 `no_findings`。接入验收闭环时，不能只判断 `findings` 是否为空。还需独立处理范围、输入来源、`summary.mode`、`summary.by_severity`、`excluded_types` 和明细省略数。结果中没有自动接受标志。

- `summary.mode` 为 `declared` 或 `inferred`。统计含 `dimensions`、`linear_dimensions`、`inspected`、`requirements`、`matched`、`missing_required`、`optional_absent`、`unassigned`、`groups`、`ordered_chains`、`datum_candidates`、`findings`、`by_code` 和 `by_severity`。`matched` 只表示绑定成功，仍可能超差。
- `findings[]` 至少有 `code` 与 `severity`，后者为 `error`、`coverage` 或 `review`。按问题给出组、要求、句柄、站点、数值或坐标。`checks[]` 保存绑定样本、批准值、实测值、见证误差和显示状态。`groups[]` 提供方向、基准、约束闭环数或来自实际尺寸的候选。
- 计数覆盖全部已检查对象。明细限 256 条发现、256 项绑定、64 组，发现按错误、覆盖缺口、复核排序。查看 `findings_dropped`、`checks_omitted`、`groups_omitted`。这些输出限制不会提前停止约束计算。

## 证据规则

1. 由 `$INSUNITS` 解析英寸、英尺、毫米、厘米和米。显式正数 `mm_per_unit` 优先。未知单位返回 `unknown_units`。实际物理量取原生 `get_measurement()` 乘以毫米比例，与显示倍率、显示位数和纸张比例分离。
2. 对原生 `defpoint2/3` 作双向匹配。独立检查 `witness_drift`、`direction_mismatch`、`physical_value_mismatch`。方向偏差换算成跨度上的横向误差。共用站点先按包围盒对角线判断上界，再查找真实分离点对。能证实超差时发出 `witness_disagreement`，不能排除时为 `witness_spread_unresolved`。
3. 按较短驱动段优先建立带符号差值的连通分组，对批准值与实际量独立检查已有路径及闭环。`requirement_chain_conflict` 和 `measured_chain_conflict` 区分两种矛盾。`requirement_path_drift` 和 `measured_path_drift` 检查相对站点坐标的累计偏差。完整驱动路径还会直接比较两套累计值，捕捉反向偏移导致的 `measurement_path_mismatch`。不按段数放大容差。单调连续路径和可选参考总长交给已有 `omnigb.chain_issues`，保留其问题代码。
4. 相同站点对的重复参考尺寸提示 `redundant_reference`，重复约束的驱动尺寸提示 `redundant_driving`。正常参考总长不重复驱动。无驱动路径支撑的参考项须复核。只把未分配尺寸按实际方向与真实 XY 端点分组，标出共用基准、重复跨度和参考总长候选。不会由几何自行决定某项必须添加或删除。
5. 显示缓存复用 `dimensions.cache_evidence`，独立解释 DIMLFAC、十进制、英尺英寸和分数取整。错误缓存为 `display_mismatch`，文本替换或无法解释的格式需复核。每个缓存块最多扫描 1,024 个实体。空间检索复用语义模块的分尺度索引，单次至多检查 256 项。约束网络使用迭代式加权并查集，避免全路径枚举和递归遍历。

仅处理模型空间近 Z=0、法向正 Z 的线性与对齐尺寸。角度、径向、直径和坐标尺寸只按类型统计，不进入线性链。不会展开块或布局，也不检查材料、公差配合、图签、实机输出或原生关联性。
