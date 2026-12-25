# 公开反馈与复核边界

核查于 2026-12-25，项目为 Haruhi764/SaturnCAD-Skill。此处的状态表示本地候选版本据已有证据能说明什么。已就 [#12 的三项本地验证](https://github.com/Haruhi764/SaturnCAD-Skill/issues/12#issuecomment-8054064441) 向反馈者说明进度。没有关闭反馈或发布本地修订。除另有说明，所述实机为 Windows 上的完整版 AutoCAD 2023、Python 3.12。测试代码随源码分发。原生文件及内部试验记录另存。

| 反馈 | 现有处理 | 依据 | 仍需核实 |
|---|---|---|---|
| [#2 多版本](https://github.com/Haruhi764/SaturnCAD-Skill/issues/2) | 分开报告安装、注册、运行实例。冲突时拒绝启动并保留 DXF | test_v121、test_rc3_connection | 没有 2023、2024、2027 共存实机结论。无法选择时使用人工打开 |
| [#3 失效代理](https://github.com/Haruhi764/SaturnCAD-Skill/issues/3) | 重打后按完整路径和身份取回目标，保护用户标签页 | test_rc2、test_rc3_lifecycle、test_next_native；A-01 576 实体实机 | 原始 2024 故障机待复验 |
| [#4 单位](https://github.com/Haruhi764/SaturnCAD-Skill/issues/4) | 模型 mm、cm、m、in、ft，图纸 mm 或 in，支持 ISO、ANSI、ARCH 候选。纸张和边距仍用毫米字段 | test_rc3_drawing、test_next_sheet_choice、test_next_drawing_oracles，I-01 实测 | 具体 PC3 纸张仍以本机检测为准。没有逐台测试所有组合 |
| [#5 图元](https://github.com/Haruhi764/SaturnCAD-Skill/issues/5) | 多环及图案填充、直线与曲线多重引线、文字旋转和倾斜、椭圆、样条 | test_rc4、test_evolution_round2、test_next_material；I-01 实机读回 | 没有通用 ACAD_TABLE 写入、任意动态块或任意曲线关联保证 |
| [#6 PDF](https://github.com/Haruhi764/SaturnCAD-Skill/issues/6) | 矢量、配准、叠图和未匹配项，独立输出页面范围及未解释操作 | test_evolution_round2、test_next_paper、test_next_fidelity | 缺字、复杂透明度、扫描图和不支持的裁剪仍需人工判断 |
| [#7 使用入口](https://github.com/Haruhi764/SaturnCAD-Skill/issues/7) | doctor、安装与复核步骤，CLI 可用模块形式启动 | test_v121、test_rc2_product | 第三方客户端注册、权限和桌面集成须分别验证 |
| [#8 连续忙](https://github.com/Haruhi764/SaturnCAD-Skill/issues/8) | 只读访问有界退避，异常链分类，已发出的写入不隐式重播 | test_evolution、test_next_native 的连续忙、断连、失效、写前和写后故障注入；原生 I-01 354 实体 | 无法声称复现并消除原 2024 实例的忙时序 |
| [#9 多重引线恢复](https://github.com/Haruhi764/SaturnCAD-Skill/issues/9) | 枚举分支顶点和文字，按物理位移检查并逆移。没有用放大误差的方式规避失败 | I-01 有 24 个多重引线、32 支线。2023 实测抽查该类型首个句柄 53。test_next_native 验证移动之后遇忙只重读 | 未逐一编辑所有引线。原 2024、Python 3.14.2、用户原图未复验 |
| [#10 英制图纸](https://github.com/Haruhi764/SaturnCAD-Skill/issues/10) | 英寸纸面、关闭内置图签、独立视口比例 | I-01 读回 PaperUnits=0，视口 1/12。两次 17 × 11 in 打印中各取 34 组三节距，18 in 实物对应 38.1 mm 和 144 dpi 下 216 px。scripts/measure_panel.py | 34 段存在共享测点。测量不证明整页每个对象或 2024 打印设备正确 |
| [#11 原生表达](https://github.com/Haruhi764/SaturnCAD-Skill/issues/11) | bulge、独立 MTEXT、英制格式、样条多重引线。建筑格式自带英寸符号时去除模板中紧跟量值的冗余引号，保持原始输入不变 | test_next_feedback、test_evolution_round2；斜界线单独执行 oblique-stage 和 oblique-check，在 2023 保存重开及再生得到 65° 和 70° | **部分完成**。直接写斜界线到交换 DXF 仍拒绝。原生 DWG 路线限受控旋转尺寸。新模板组合尚待对应实机复验 |
| [#12 自签、文字和椭圆](https://github.com/Haruhi764/SaturnCAD-Skill/issues/12) | 视觉项保留人工阻断，旧 JSON 不能授予交付权限。旋转文字定向判交、椭圆一周的十进制序列化边界 | test_next_feedback 同时覆盖 +30° 和 −30° 的清晰与重叠样本、6.28318531 和越界反例、伪造旧复核输入；test_authorization | 受保护的外部授权策略、签署主体和私钥隔离是使用方承担的独立条件。字形和专业语义仍要看图 |

上表中 #2、#3、#6、#7 在读取时为关闭，其他条目为打开。GitHub 状态与本地技术状态分列看待。当前案例均为项目自行构造的工作负载，未使用反馈者的私有工程文件。没有使用用户反馈截图制作验收凭证。

## 版本复验

在仓库中安装后可运行以下检查。基础命令只读取本地文件或使用测试夹具，不启动 AutoCAD。

```text
python -m unittest discover -s tests -p "test_next_feedback.py" -v
python -m unittest discover -s tests -p "test_next_native.py" -v
python -m unittest discover -s tests -p "test_next_drawing_oracles.py" -v
```

纸面测量须传入本次 I-01 的实际回读与两份独立 PDF。运行时还需要 Poppler、Pillow 和 pypdf。测量只检验尺度，不能代替专业签认。

```text
python scripts/measure_panel.py readback.dxf sheet.pdf independent.pdf --report panel-scale.json
```
