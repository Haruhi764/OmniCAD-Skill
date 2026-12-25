# 几何规模基准

[geometry_stress.py](../scripts/geometry_stress.py) 每次只生成一张原创圆阵列或圆轮廓 DXF，写盘、核对实际实体，再调用 `inspect-engineering` 使用的公开 Python 入口 `inspect_drawing`。检查范围为模型空间二维几何。程序不读取外部图纸、既有证据或项目内部测试数据，不调用 CAD，不启动子进程。它没有工程签认能力。

## 运行

需要 Python 3.10 以上及项目原有的 ezdxf 依赖。从项目根目录运行。命令参数依次为用例名和**尚不存在的输出目录**。父目录须已存在，可用带空格的路径。已有目录即使为空也拒绝写入。没有覆盖选项、任意数量选项或批处理入口。

~~~powershell
.venv/Scripts/python.exe -B -X utf8 scripts/geometry_stress.py --help
.venv/Scripts/python.exe -B -X utf8 scripts/geometry_stress.py skew-32000 run-skew-a --timeout 18
~~~

若要对比修复前后，在两个版本中分别执行同一用例，保持解释器、依赖、资源限额和硬件条件一致，第二次取新的输出目录。先核对 `geometry_sha256`，再看 `actual` 和 `stages_s`。建议先跑小样本。以下各行可单独选用。

~~~powershell
.venv/Scripts/python.exe -B -X utf8 scripts/geometry_stress.py control-4000 run-control-a
.venv/Scripts/python.exe -B -X utf8 scripts/geometry_stress.py skew-4000 run-skew-small-a
.venv/Scripts/python.exe -B -X utf8 scripts/geometry_stress.py split-narrow run-narrow-a
.venv/Scripts/python.exe -B -X utf8 scripts/geometry_stress.py split-wide run-wide-a
.venv/Scripts/python.exe -B -X utf8 scripts/geometry_stress.py nested-1001 run-pairs-a
.venv/Scripts/python.exe -B -X utf8 scripts/geometry_stress.py grid-100k run-100k-a
.venv/Scripts/python.exe -B -X utf8 scripts/geometry_stress.py grid-150k run-150k-a
.venv/Scripts/python.exe -B -X utf8 scripts/geometry_stress.py grid-150k-full run-150k-full-a --timeout 90
~~~

在 POSIX 系统可换用 `.venv/bin/python -B -X utf8`。脚本优先导入同一源码树的 src 包。无需在机器上安装本机专用工具。

## 选型和独立预期

统一数字容差 0.01 mm。规则孔直径 6 mm，首孔 (48, 64) mm，列距 12 mm、行距 16 mm。以下预期由输入参数和预算边界直接计算，检查结果不参与构造预期。阵列识别是此基准的设计目标，不能据此推定实际图纸中每个圆的用途。

| 用例名 | 想验证的问题 | 预期 |
|---|---|---|
| `grid-100`、`grid-1000`、`grid-10000`、`grid-100k` | 10×10、40×25、125×80、400×250 的孔板 | 每张一个完整阵列。显式检查 HOLE 边界，候选对为 0 |
| `grid-150k` | 500×300，使用产品默认上限 | 模型 150,000，访问和检查 100,000，incomplete。语义、基准、审计未执行 |
| `grid-150k-full` | 与上一例同几何，仅将 Python API 的 max_entities 显式设为 150,000 | 150,000 圆全部进入同一阵列。此上限不是普通检查 CLI 的开关 |
| `control-N`、`skew-N` | N 可取 100、1000、2000、4000、8000、32000 | 各自单排、无重复、候选对为零。对比拓扑时间，识别与配对预算无关的查重耗时 |
| `split-narrow`、`split-wide` | 两块 20×25 孔区，中间列距 26.375 或 26.5 mm | 两个阵列，每个恰好包含本区 500 个句柄。允许轴顺序交换 |
| `overlap`、`cut-99` | 100 孔中首对中心相距 4 mm。后一例将 API 上限降为 99 | 前者 failed，交点 (50,64±√5)。后者 incomplete，未完成跨圆求交，即使相交孔位于前缀内 |
| `nested-100`、`nested-1000`、`nested-1001` | 半径从 20 mm 起每次加 0.25 mm，同心不相交，但外包框两两相交 | 分别产生 4,950、499,500、500,500 个理论候选对。最后一例截在 500,000，报告 max_candidates |
| `guides-256`、`guides-257` | 1,000 孔外另有 256 或 257 个 AXIS 分度圆，圆周均远离孔位 | 后者应记录 1,000 次 guide_probes 并给出 feature_budget，仍识别 1,000 个阵列成员 |
| `duplicates-1000`、`duplicates-1001` | 在同层把完整阵列重叠一次，合计 2,000 或 2,002 个实体 | 逐条核对保留的重复句柄对。后一例保留 1,000 条、丢弃 1 条，报告 max_findings |

斜排和对照使用无单位 DXF，每个坐标单位显式折合 0.00001 mm。从 (10000000,50000000) 起，纵向步长 −1，横向步长分别为 1000003 和 1000004。两组均不声明跨圆边界，重点比较相同实体数的查重开销。重复图也不声明边界。其余各例只声明 HOLE，避免把分度圆当作孔区。用例数固定，最多 150,000 个实体。耗尽用例的零候选对或零发现不能当作完整排查的证据。

## 如何读结果

| 文件 | 用途 |
|---|---|
| `input.dxf` | 原始输入，落盘后不再写入。独立读取 ASCII 组码，核对圆数量、唯一句柄、图层、三维圆心和半径 |
| `events.jsonl` | 启动预期、输入摘要及阶段进出事件，每条立即刷新。异常中断时先看最后进入的阶段 |
| `inspection.json` | 检查器原始返回值。检查未返回时不会伪造此文件 |
| `result.json` | 终态、退出码、计时、资源读数、独立预期、实际覆盖和差异。普通异常仅保存类型、错误号、函数名及行号，省去路径、参数及异常原文 |

`sha256` 是本次输入文件的摘要，同时与检查器读回值、检查后文件复核。DXF 的 CLASSES 顺序可能跨进程变化。`geometry_sha256` 单独覆盖单位比例和按顺序读到的图层、圆心、半径，不含句柄或文件元数据。它适合比对这批固定结构的样本。实体顺序改变也会改变该值。

`elapsed_s` 统计从建立运行记录到终态取样的墙钟时间，含依赖加载、生成、输入核对、检查、原始报告写入及比对。`stages_s.inspect` 包含读盘、拓扑、语义、基准、审计等子阶段，不能与这些子阶段重复相加。缺失阶段不填零。`unfinished_s` 记录中断时尚在执行的阶段。Python 3.12 以上用局部函数事件，较早版本用 setprofile，后者开销较高。比较性能时要核对 timer 和版本。

`actual.state` 保留检查器的判断。基准的 `status` 讲的是观测能否复现独立预期。例如相交孔的检查状态为 failed，若交点、句柄、计数和报告均正确，基准仍返回 match。任何 match 都不表示批准出图。

| 进程退出码 | 含义 |
|---:|---|
| 0 | match，符合该用例的预期 |
| 1 | mismatch，查看 mismatches、expected、actual 和原始报告 |
| 2 | 参数或新目录条件不满足 |
| 3 | 普通异常、保护配置或证据写入失败 |
| 124 | 超过墙钟保护时间 |
| 125 | 内存限制或分配失败 |

超时默认 60 秒，可设整数 1 至 120，包含导入及造图。Windows 对当前进程设置 720 MiB 提交量上限及单进程 Job，Linux 设置至多 720 MiB 地址空间软限。其他 POSIX 平台使用峰值驻留集轮询，不能保证硬截断。每约 50 ms 检查一次。工作集或驻留集峰值 `peak_rss_bytes` 与提交量、地址空间不是同一指标。保护无法建立时保留错误并停止。

若本机库长时间占用解释器，另有超时后 3 秒的强制退出保护。这种情况可能只有事件日志，系统退出码也可能为 1。没有完整终态时按中断处理，不能仅凭退出码判为几何失配。每个 JSON 文件上限 24 MiB。仅在本进程内设单线程计算选项和隔离的空字体缓存，异常退出时输出目录可能保留临时子目录。只用新目录复跑，保留原目录供排查。

## 定向复验记录

~~~powershell
$env:PYTHONPATH='src'
.venv/Scripts/python.exe -B -X utf8 -m unittest discover -s tests -p test_next_geometry_stress.py
~~~

Windows x64，Python 3.12.10，ezdxf 1.4.5。12 项基准自检通过。测试使用小图真实读盘，另对大图做静态预期检查。在同一测试进程中不安装永久进程限制，单独检验异常、时限和内存失败记录。自检验证基准能区分失配，不能由自检通过推断产品的所有几何目标均达成。

- `split-narrow` 首测的检查状态为 review，1,000 圆、0 个阵列成员，基准退出 1，原始差异为 `["semantics","geometric_evidence"]`。后续在同一工作副本重测，输入文件 SHA-256 同为 `287d7fdc5dd1603712834913018e8b56004e7342de6305eb3aea12d89d82d87a`，返回两个阵列各 500 孔，基准退出 0。宽间隙例同样识别两组。两次结果均在此保留，不据此归因具体代码改动。
- `nested-1001` 设 `--timeout 2` 后在拓扑求交中断，2.056 秒，退出 124，未返回检查结果。另用新目录和默认时限重试，4.118 秒，实际候选对 500,000，检查状态 incomplete，基准退出 0。两次几何摘要相同。这里的时间是单次观测。
- `skew-1000` 实测一个完整单排阵列，候选对为 0。未在本次便携脚本验证中运行 32,000 斜排或 10 万、15 万实体大图。未在 Linux、macOS 或较早 Python 实机上验证。临时验证数据随测试目录清理，既有大图证据未参与本次脚本运行。
