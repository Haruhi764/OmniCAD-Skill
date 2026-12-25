# OmniGB RC1 审计与兼容性

| 配置 | 适用范围 | 生成或核验行为 | 仍需工程复核 |
| --- | --- | --- | --- |
| `mechanical` | 机械零件和机械图样 | 尺寸样式、真实量值、按需声明尺寸链、名义纸幅、图签区域、文字与线条冲突 | 投影视图选择、配合选用、加工公差、剖面与标注条款 |
| `architecture` | 房屋建筑图面 | 名义纸幅、绘图区、声明图层、文字与关键图形遮挡 | 施工表达、比例适用性、轴号、墙门窗及建筑专项条款 |
| `civil` | 土木图面通用制图 | 绘图区、尺寸、图层及题录回传，具体约束取自清单 | 专项土木标准、场地坐标、标高与施工要求 |
| `food-process` | 工艺流程图，管路符号仅在项目涉及此类符号时参考 | 依据清单核对节点、连接端点、箭头方向及节点文字 | 专业工艺、设备及管路符号 |
| `workshop-layout` | 厂房图面及设备布置表达 | 核对已声明的图层、关键区域遮挡、图框和标注 | 设备布置、消防、检修及工艺要求 |

## 已核实的标准题录

| 标准 | 适用主题与代码边界 |
| --- | --- |
| [GB/T 14689-2008](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=6C3BD0FCD8FFFE7CEC6404FB0180EA96) | 幅面和格式。已执行声明的 A0–A4 名义尺寸检查。边框与图签来自项目模板。 |
| [GB/T 14690-1993](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=C111329A862219BCCCAAF32E14FF4CD0) | 比例。检查视口、打印比例与项目值的一致性。 |
| [GB/T 14691-1993](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=44F8A8E5B9D37004AB8445B42992B1BC) | 字体。核对可用字体、字形与文字边界，专业字形要求待签认。 |
| [GB/T 17450-1998](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=ED5D794A6EFCD039618233C957C058DB) | 图线。检查输入图层与 DXF 属性一致性。 |
| [GB/T 10609.1-2008](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=0F8577CB9AB82D5819048A87920CABAB) | 标题栏。执行模板内容及边界检查。 |
| [GB/T 14692-2008](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=1072044E4F129FBC0423C354C2D6FE51) | 投影法。题录供专业复核。 |
| [GB/T 4457.4-2002](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=5B789BF5B537CF6F89B5D743DA71D883) | 机械制图图线。题录供核对机械图线语义。 |
| [GB/T 4458.4-2003](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=08588A5F3FE19F16B9EE8D5D87E064D5) | 机械尺寸注法。代码核对图中测量值及声明的尺寸链。 |
| [GB/T 4458.5-2003](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=B3D186FBD9E19A097724C5BB61AB2C4C) | 尺寸公差与配合注法。特定配合写法随清单，工程选值待签认。 |
| [GB/T 50001-2017](https://www.mohurd.gov.cn/gongkai/zc/wjk/art/2018/art_17339_234638.html) | 房屋建筑制图统一标准。官方发布公告核实编号和施行日期。 |
| [GB/T 6567.1-2008](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=DE4B897ED812B5E1586B9E0B80FE92C8) | 管路系统图形符号。限于存在管路符号的项目。工艺连接拓扑按清单核验。 |

## 实际执行路径

- 绘图前由 `manifest.validate` 和 `omnigb.declaration` 校验声明、类型、图层、纸幅代号与引用。
- 绘图时由 `dimensions.options` 应用按纸面毫米定义的项目字高、箭头、尺寸间隙和精度。显式运行 `draft-layout` 时，由 `draft_layout.plan` 使用字体度量、几何障碍、有限候选车道和有效纸面边界。这一布局过程属于工程算法。
- 绘图后由 `dxf.audit` 与 `draft_audit.inspect` 比对读回几何、尺寸链、图签及连接。OQA 输出 A 级硬错误、B 级排布告警、C 级待复核。题录在审计时随配置加载，正式条款没有随代码自动认证。
- `draft-layout` 的输入为 SaturnCAD 清单，输出为新清单。线性与对齐尺寸的见证点、实际量值和源几何保持一致。新生成尺寸使用显式见证点，任意既有 DWG 的关联尺寸迁移与重绑暂不支持。

## 兼容性

| 环境 | 证据和边界 |
| --- | --- |
| Windows Python 3.12 | 最终 wheel 可独立安装，支持离线与已验证的原生路径。 |
| Windows/Linux Python 3.10–3.14 | 发布验证使用十格矩阵，以对应发布提交的 CI 为准。 |
| 完整版 AutoCAD 2023 | 原生证据含 500 实体样本、中文路径及 2,059 实体办公样本的保存重开、可逆编辑抽验和 A1 重打。 |
| AutoCAD 2024、2027 与多版本同机 | 待实机复测。AutoCAD 2024 原问题留有 2023 参考证据。 |
| AutoCAD LT | COM 入口限制为完整版。本地已观察到安全拒绝，真实 LT 环境待复测。 |
| 第三方 Agent | 待实际联调。 |
| 复杂 PDF | 叠图辅助复核，任意裁剪、透明和可选内容组合仍有限制。 |
