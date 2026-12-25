# 1.5.0 · 验证条件与兼容范围

本版面向辅助绘图及技术复核。以下记录按样本和构建区分，不能用离线 CI 代替原生主机测试。手动安装包提供 SHA-256 校验，未启用生产签名在线安装。

## 环境

| 对象 | 可复查证据 | 必须保留的边界 |
|---|---|---|
| 基线 | 对照版本为公开预览 1.4.0rc4 和上一稳定版 1.3.0 | 比较对象以各次实验的源文件为准 |
| Windows x64、CPython 3.12、ezdxf 1.4.5 | 有本地回归、源码与 wheel 检查、中文路径和独立 DXF 样本 | Windows 和 Ubuntu 的 Python 3.10–3.14 按提交查看 CI。CI 不验证桌面 AutoCAD，macOS 未实测 |
| 完整版 AutoCAD 2023 | 研发过程中六个原生作业保留了 DWG、独立重打、回读及编辑抽样证据 | 历史六项不计作本构建全覆盖。A-02 单独验证，见下节 |
| 斜尺寸界线 | 2023 受控 DWG 路线在 65°、70° 样本保留原生方向 | 直接 DXF 组码写入未可靠通过，继续拒绝。详见[限定流程](oblique-dwg.md) |
| AutoCAD 2024、2027 与多版本共存 | 版本探测、冲突安全拒绝和故障注入 | 尚无本候选的目标实机结果。未确认时不得自动启动其他版本 |
| AutoCAD LT | [实验性交换路径](lt-compatibility.md) | 不承诺完整版 COM，LT 2027 实机尚待复测 |
| 紧凑报告 | 内容保留在磁盘，以摘要绑定 | 控制台字节减少不能直接折算成模型 Token |
| 授权及更新 | 独立审批、哈希校验和受控安装路径 | 生产签名信任须由维护者独立部署。当前发行包需手动安装，未包含生产信任凭据或人工签认 |

## 原生验证时间线

以本轮原创样本为准。A-01、C-01、I-01、M-01、M-03、S-01 曾在 AutoCAD 2023 完成图纸保存、重开、代表性对象的移动及恢复、独立重打和 DXF 导出。这六份早期图纸共 1,506 个模型实体、66 个尺寸。独立重打按 100 dpi 比较。原生仪器链上的技术检查与人工签认分开，六项命令均保留人工复核要求。不能将其计为六项完整交付通过。

I-01 采用 17 × 11 in 纸面。实测的两份打印中，各 34 段已知距离在 144 dpi 下与 18 in 模型、1∶12 视口对应的 216 px 匹配。相邻测段共享测点。24 处引线上下文文字色继承变化与 32 处原始分支颜色省略需要核查，黑白图相同无法证明颜色语义等价。详见[独立读回](independent-readback.md)。

### 各构建的证据范围

b4 在 Windows 完整版 AutoCAD 2023 复测同一份米制底板。旋转及对齐标注均通过原生试移与恢复，7 个模型对象在重开后保留。DXF 读回见证点一致，倍率 1000，0.2 m 和 0.1 m 的动态文字仍为 200、100。A1 首打与独立重打内容流一致，200 dpi 下 6,623 × 4,678 像素中差异为 0。保留两项人工复核。

b4 针对十进制线性及对齐标注离线重建。保存后的 [DIMRND](https://help.autodesk.com/cloudhelp/2026/CHT/AutoCAD-Core/files/GUID-215CF615-1AA7-45E5-9D0F-CF9693ABCCB9.htm) 为零时应保留原有小数精度。ezdxf 1.4.5 在读取这个零值后会调用 [xround](https://ezdxf.readthedocs.io/en/stable/math/core.html#ezdxf.math.xround)，导致 0.2 变成 0。修正仅作用于重建时的渲染器读数，保留存盘样式、量值字段及原始 DXF。毫米、厘米、米、英寸、英尺各作模型和显示单位，共 25 张双尺寸测试图。原文件不变，重建差异从 30/50 降至 0/50。未对任意舍入增量或跨平台原生表现作承诺。

b2 安装包在 AutoCAD 2023 运行了 A-02、I-01 和 A-01。模型实体数为 325、354、576。三组首打和独立重打的内容流一致，各组 200 dpi 渲染像素差为零。A-01 另以句柄和集合位置交叉核对抽样身份。三组都保留人工复核要求。

另一张底板使用米建模并显示毫米。原生读数为 200，b2 把它与模型值 0.2 直接比较，误报后停止。b3 从 DXF 的实体覆盖或继承样式提取正比例因子，核对原生对象的 [LinearScaleFactor](https://help.autodesk.com/view/OARX/2025/ENU/?guid=GUID-17D4F009-070C-472A-9B71-9A94FA57788C)，再还原到模型单位。试移仍为物理 0.5 mm，比较容差维持 0.00001 mm。仅适用于经预检的模型空间线性与对齐标注，负值及其他未覆盖条件不予放行。请按具体构建记录核查，不能将 b2 数据或离线测试记为 b3 实机通过。

### A-02 旋转尺寸的实机对照

保留故障副本及原始记录。AutoCAD 2023 的工作日志指向模型序号 147、句柄 `D2`。旧记录中首次刷新前的文字位于尺寸线上，保存的 Standard 样式却将其置于上方。相同输入在离线重绘时移位 207.5 mm，真实主机在第一次 Update 时移位约 219.564 mm，均发生在原生试移复原对比之前。这是模型内标注位置变化，见证点定义的 3,600 mm 没有变。

只改 D2 的 `DIMTAD` 实体覆盖，另外两处保持原样。D2 不再跳动，E6、106 依然发生对应偏移。生成器从 b1 起显式保留居中和颜色继承。b2 将首次刷新后的类、动态文字、几何投影及文字位置与原始文件核对。首次刷新前这组对象的 Measurement 读取曾失败，不能当作零值或合格结果。

- 常规 `--verify-native` 路径抽检五类代表对象，重开后独立打印。该样本共 325 个模型实体。两次打印在 200 dpi 下逐像素一致。
- 专项实测另取独立副本，12 个尺寸分别选择、试移 0.5 mm 并逆移，另存为不同 DWG，重开、再打印、导出 DXF。保持原位的对照仅执行原生刷新和同等保存流程。两组打印内容摘要相同，200 dpi 下像素差为零。
- **保留原生重生差异。** 原始打印与仅刷新对照有 137 个像素不同。文字两侧断线端点变化约 0.42 至 0.44 mm 纸面距离，定义点沿尺寸线变化，见证点和标注量值未变。不得据此承诺首次重生完全等价。对高保真复制应复核两张图。
- 这些数据仅覆盖该样本。标题、南立面、东立面等人工复核仍未签认。任何未决写入和归属不符的断路器都应停止处理。

原理依据见 Autodesk 的 [DIMTAD](https://help.autodesk.com/cloudhelp/2022/ENU/AutoCAD-Core/files/GUID-60D1241D-CEA7-4493-BD6A-4EF433F3C946.htm) 和 [Measurement](https://help.autodesk.com/cloudhelp/2024/CHS/AutoCAD-ActiveX-Reference/files/GUID-A7FB34BA-81A6-4D75-9AA6-C3A56C93C9FD.htm)。实测偏移值来自本机，不能当作通用偏移补偿。

## 检查范围

原始 12 张 A3、附加 M-01V 三视口及英制 I-01 一共 14 张 DXF。13 份配套清单中的 131 个线性标注通过了内存副本中的保存后重建对照。M-01V 没有相同范围的清单，不计入 131 个标注。闭合和端点拓扑对 L-01 的两条及 I-01 的一条拟合样条仍标注覆盖不足。原始记录只给拟合点，不指定完整控制网或端点条件。不同插值的差异可能真实影响尺寸或裁切。

现有 OQA、出图对照和独立测量均不能证明工程意图正确、图纸符合整套标准或已经取得专业签认。需要对照上下游原件核对方向、单位、比例、尺寸关系、文字替代和设备安全空间。未覆盖的 xref、嵌套代理对象、复杂 PDF 剪裁和非平面实体需在原系统中复核。

## Technical status

Install 1.5.0 alongside the prior version. The b4 AutoCAD 2023 test preserved 0.2 m and 0.1 m model dimensions labelled in millimetres (200 and 100) after DWG reopen and DXF export. Its A1 replot matched at 200 dpi. Six earlier Windows AutoCAD 2023 fixtures produced saved and reopened files with representative edit and print evidence. The A-02 elevation was tested separately on AutoCAD 2023. After saving and reopening, the restored 12-dimension copy matched a refresh-only control at 200 dpi. There were 137 different pixels between the untouched and refreshed plots. Initial native regeneration can change gaps around dimension text. Direct oblique DXF exchange, full colour inheritance, fit-only spline topology, other host versions and production signing remain limited or pending. No human approval is implied.
