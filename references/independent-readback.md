# 独立读回复验

[读取器](../scripts/independent_readback.py) 和 [定向测试](../tests/test_next_independent.py) 使用 Python 标准库。在源码根目录运行，不需要联网、启动 CAD、安装字体或调用生成器和验收器。

## 在干净源码树中测试

```powershell
$env:PYTHONPATH='src'
.venv/Scripts/python.exe -B -X utf8 -m unittest discover -s tests -p test_next_independent.py -v
```

- `PortableChecks` 始终执行。只用局部组码、几何和路径条件检查解析、有效对齐点、尺寸显示、纸面投影、原始异常和输出保护。不会创建 `.local` 或构造 COM 导出包。
- `Captures` 和 `FaultInjection` 依赖既有真机导出。默认位置完全没有这批快照时，测试报告明确标出两个专门测试类缺少样本。此时通用测试成功不能证明已复验任何图纸。
- 只要发现该批次任一包，就尝试完整复验。包不全、权限错误、非法链接、数据损坏或哈希不符会暴露为错误或失败。已有图纸的反例操作只发生在内存中。

## 选择原始快照和新结果目录

以下命令读取现有的 `snapshots`，新建 `review-results/check01`。这两个父目录名可替换为实际本地路径，可使用绝对路径。

```powershell
.venv/Scripts/python.exe -B -X utf8 scripts/independent_readback.py --snapshot-root snapshots --output-root review-results --run check01
```

`--snapshot-root`（别名 `--input-root`）应直接包含 `com-office-01`、`com-inch-01`、`com-M-01-01`、`com-M-03-01`、`com-C-01-01` 和 `com-S-01-01` 六个原始包。保留每包的以下内容。

- `state/` 下唯一的 `*.request.json`、包根的 `oqa.json`，以及除 office 外各包的 `input-hashes.json`。
- `out/` 下的 `working.dxf`、`readback.dxf`、`report.json`、`raw-plot.pdf`、`sheet.pdf`、`independent.pdf` 和 `independent-repaired.pdf`。

历史复验的 `summary.json` 和分图 JSON 不能替代原始包。读取器只按固定相对文件名取证，不打开快照内容里记载的其他路径。

`--output-root` 指定输出父目录，最终结果写入其下的 `--run` 子目录。显式指定路径时，结果目录和快照目录不可互相包含。路径不接受 UNC、上级跳转、符号链接或重解析点。运行名限 1 至 49 个英文字母、数字、下划线或短横线，首字符须为字母或数字。运行目录必须全新，即使已有目录为空也拒绝复用。每次写入六份分图 JSON 和一份 `summary.json`，保留既有文件。

## 沿用默认模式

```powershell
.venv/Scripts/python.exe -B -X utf8 scripts/independent_readback.py --run check01
```

不传两个路径参数时，仍从 `.local/evidence` 读取六包，将结果新建在 `.local/evidence/independent-readback/check01`。默认输出位置与六个包目录并列。

| 退出码 | 含义 |
|---|---|
| 0 | 本次未记录原始异常或复验告警，不代表人工或专业签认 |
| 1 | 保留原始异常，未出现额外复验告警 |
| 2 | 参数或目录错误、输入读取异常或复验告警 |

本批真实导出中的原始 PDF 有重复 `PageMode`。即使派生件已修复，仍应在 `original_failures` 中保留原始失败。单元测试成功和复验脚本返回 1 可以同时成立。

## 本次验证记录

模拟默认位置没有 `.local` 时，9 项通用测试全部执行并通过，两个依赖快照的测试类明确列为缺样本。使用现有六份导出包时，29 项测试全部通过。指定目录的测试重读真实输入，只在内存中截取建目录和写文件调用，逐包比对结果与默认读取一致，退出码仍为 1。未生成替代样本或改写原件。

## 附录　多重引线颜色归属

`leader_signature` 保留上下文颜色和各分支颜色在实体中的顺序。`leader_colours` 从 `AcDbMLeader` 的组码和值对直接读取。上下文的 90 是文字色，92 是背景透明度。簇的 90 和线的 91 标识分支，线内的 92 才是该支颜色。外层 91、92、93 分别是线色、文字色和块色。

分图 JSON 的 `leaders[对象ID]` 依次保存工作和回读两侧。`branch_slots` 按文件顺序逐支给出 `cluster`、`line`、`colour`。`null` 表示原始字段未写，显式 0、ByBlock、ByLayer 分别保留。旧 `branches` 继续只列显式值。即使 `entities[对象ID].delta` 为空，颜色也可能已移到另一分支，必须同时查看 `alerts` 和 `leader_colour_review`。

本批 I-01 有 24 个上下文文字色从 ByBlock 改为 ByLayer，32 条分支由显式 ByBlock 改为省略。只有相同身份、相同分支次序、外层三色仍为 ByBlock 且其余受检定义匹配的成对变化才进入已观察模式。`core_equal=true` 仍须检查 `leader_colour_review.requires_review`。分图结果列出 `context_changes` 的对象 ID 和 `branch_omissions` 的逐支记录，摘要给出对应数量。其他颜色移位触发告警，结构歧义另记 `leader_parse_error`。没有从省略推定显示色，也没有核准原生继承效果。

```powershell
$env:PYTHONPATH='src'; .venv/Scripts/python.exe -B -X utf8 -m unittest discover -s tests -p 'test_next_independent_leaders.py' -v
```

新增测试在六组快照齐备时执行 14 项。全部缺失时只验证局部标签序列并明确跳过实物复验。发现部分包时仍要求完整六组。原 29 项测试与原始 PDF 异常判定保持不变。
