# Changelog

## SaturnCAD · 仓库更名 / Repository rename

- 当前源码使用 `saturncad-skill` 和 `python -m saturncad`。历史发行包、标签、原始署名及校验值保留。
- Install the renamed Skill in a separate environment. Existing DXF identifiers remain readable. Archived packages use their bundled instructions.

## 1.5.0 · 2026-12-25

- 支持追踪局部修改的关联对象，检查视口、字形轮廓、几何约束和尺寸链，并复读已保存的 DXF 核对线性标注。
- 修正旋转尺寸刷新后文字偏移、模型与显示单位混比、零舍入增量导致小数标注重建丢失的问题。25 组单位组合中的 50 处重建对照由 30 处不一致降到 0 处。
- 缩短原生作业检查点的临时文件名，避免目标文件可写却因临时路径过长而中断。保留同目录原子替换和失败前的检查点。
- 在 Windows 上核对 AutoCAD 文档长文件名和 8.3 短名。原生对象身份检查仍然生效。英文测试图和合成排布示例使用本机可测量的字体，用户图纸不自动换字体。
- AutoCAD 2023 实测覆盖 A-02 的 12 处旋转尺寸及米制底板。首次原生刷新仍可能改变标注留白。[验证条件和已知限制](references/engineering-compatibility.md) 按样本列出。
- [安装、升级及回滚](references/engineering-preview.md) 使用独立目录。版本查询和生产签名安装分开，手动安装的 ZIP 不会自动激活。工程图仍需独立审核。

### English

- Trace local edits, inspect viewports and glyphs, and check dimension chains and persisted DXF graphics.
- Correct rotated dimension text placement, mixed-unit comparisons and decimal regeneration when DIMRND is zero. In 25 model/display unit combinations, 30 of 50 mismatches fell to zero.
- Use short, unique temporary names for native checkpoints. A failed replacement preserves the previous record.
- Match Windows short paths to their long spelling while retaining document ownership checks. The synthetic alignment example supports an English variant on machines without Deng.
- AutoCAD 2023 evidence covers A-02 and a metric plate. The initial redraw can still affect text gaps. See [coverage](references/engineering-compatibility.md). Install the ZIP or wheel separately. Production-signed managed installation remains unavailable.

## 1.5.0b4 · Local qualification · 2026-12-25

修复线性和对齐标注在离线重建时的小数丢失。相同的 25 份输入中，原有 15 份出现重建差异，修复后为 0 份。仅转换渲染器读取的零舍入增量，保留原始精度、样式和动态量值。跨单位实机结论须由对应版本另行验证。

The decimal cache renderer now treats zero DIMRND as no extra increment. Replaying the same 25 DXFs reduced inconsistent regenerated dimensions from 30 of 50 to 0 of 50. This is offline evidence only. No public release.

## 1.5.0b3 · Local qualification · 2026-12-25

b2 实机跨单位样本中，模型 0.2 米与显示 200 毫米被错误地直接比较。b3 在原生试移前后分别检查模型空间线性尺寸的正比例因子，依据独立 DXF 数据换算回模型单位。只有实机复验记录能证明新包的运行结果。旧样本及其保护记录单独存放。

The mixed-unit run on b2 stopped before moving the sampled dimension. The updated check compares the live linear factor against the independent DXF value, then evaluates the reading in model units. This is a local test build. See [qualification limits](references/engineering-compatibility.md).

## 1.5.0b2 · Local qualification · 2026-12-25

- 核对授权恢复时的断路记录摘要。记录变化、仍有未决作业或缺少确认时停止，不删除原始记录。
- 原生编辑抽检对照已核查 DXF 的见证点、投影长度、类型和动态文字。在移动前拒绝首次刷新产生的量值漂移或固定文字替换。
- 修正独立文件检查中近竖直箭头按浮点横坐标排序导致的误报。两个端点都须匹配，原容差不变。
- A-02 在 AutoCAD 2023 的保存、重开及 12 个尺寸逐一复原实测见[验证条件](references/engineering-compatibility.md)。保留首次重生引起的纸面差异与人工复核项。

Local only. A reviewed circuit can be bound to its digest. The native edit check now compares the first refreshed dimension with the staged geometry, class and live text field. The independent reader pairs both arrow tips without sorting on near-equal coordinates. The A-02 result is specific to the recorded workstation and drawing.

## 1.5.0b1 · Local engineering preview · 2026-12-25

本地预览包继承 1.4.0rc4 的工作成果。当时未发布，稳定通道保持 1.3.0。

- 约束排布支持冲突回溯、同链标注层级和限定区间内的见证点提案。保存后复核文字、箭头、延伸线、测量值和标注块重建。
- 新增拓扑、尺寸基准、阵列、建筑开口候选、字形轮廓、视口投影、图层及页面比较。支持先隔离生成和复读，再提交本地候选文件。
- 追踪离线图纸证据和依赖，区分原生身份校验、选样复原、打印、重开、外部复核和技术候选。直写斜尺寸界线的 DXF 仍禁用。
- 提供原创样本、反例、受控故障注入和可复算基准。详见[反馈对应表](references/feedback-v2.md)和[兼容性说明](references/engineering-compatibility.md)。

Local only. Adds constrained dimension placement, scope and visibility checks, reflow tests on saved graphics, bounded native recovery and independent file-level evidence. The elevation incident was open at b1. See [current qualification limits](references/engineering-compatibility.md). No change to the stable update channel.

## 1.4.0rc4 · Inherited preview history

- Require an independently provisioned OpenSSH release signature for managed online installation. Preflight Windows wheel paths before starting installation.

- Pin installed generations before rollback, archive dead updater locks and reject changed evidence or preapproved technical rows.

- Add an explicit managed update center with side-by-side installs, SHA-256 verification, health checks and rollback.
- Extend doctor with dependency versions and font/PC3 inventory. Split engineering acceptance evidence by provenance.

- Separate candidate drafting and technical checks from operator-controlled, signed, single-use release approval.
- Retain explicit MTEXT flow during DXF serialization and preserve rotation in R2018 embedded column data.
- Add an independent same-lineage DXF property and raw tag diff, PDF region evidence, and bounded native oblique extension planning.

- Generate editable bulged HATCH boundaries, standalone MTEXT, imperial architectural and fractional dimensions, and spline MULTILEADER entities.
- Validate the visible dimension cache against measured geometry. Require readback of saved revisions before handing off a DXF, preserving diagnostics when serialization changes additional entities.
- Match PDF records without greedy assignment and report paint operators and nonpainting text separately from vector matches.
- Probe AutoCAD for quiescence before opening another drawing. Preserve the native DWG route for longitudinal testing of oblique dimensions.

- Bound visual review to the reviewed intent and outcome, and require declared independent human provenance.
- Retry transient read-only AutoCAD COM busy responses within a bounded window, and verify MLeader translation and restoration using native line vertices.
- Add inch paper-space units, optional built-in sheet decorations and native bulged polylines.
- Use oriented single-line text bounds for overlap checks and normalize rounded ellipse endpoints at the 2π boundary.

## 1.3.0

### 中文

- 工程可靠性与智能标注升级。新增 OmniGB 五类专业制图配置、尺寸链校核及 OQA 证据检查。项目预设和条款适用性仍由工程人员复核。
- 可对指定尺寸和引线进行避让排布。新增填充边界、内环、岛和尺寸延伸线检查，保留尺寸量值及见证点。
- 支持五种模型单位及原生 CAD 图元，并可提取矢量 PDF 路径和文字用于叠图比较。
- 修复部分原生文字无可用包围盒时的编辑验证。AutoCAD 2023 使用一张 2,059 实体的办公图验证 DWG 重开、八类实体抽验、DXF 回读和独立 A1 重打。
- 相关历史反馈见 #2–#7。AutoCAD 2024/2027、多版本同机、LT 和其他 Agent 的实际运行范围见兼容性说明。

### English

- Engineering reliability and intelligent dimensioning update with five OmniGB drafting profiles, dimension-chain checks, and evidence in OQA. Project presets and clause applicability remain subject to professional review.
- Layout for selected dimensions and leaders now checks filled hatch regions, holes, islands, and extension lines while preserving measurements and witnesses.
- Draft in five model units with editable CAD entities. Extract vector paths and text from supported PDFs and compare aligned sheets.
- Verify native text edits using its anchors when AutoCAD cannot provide valid extents. AutoCAD 2023 reopened a 2,059-entity office drawing, verified reversible edits across eight entity types, exported a DXF readback, and independently replotted A1.
- Related feedback includes issues #2–#7. See the compatibility notes for AutoCAD 2024/2027, multi-version hosts, LT, and third-party agents.

## 1.3.0rc1

- Normalized DXF audit coordinates before vector distance checks for compatibility with ezdxf's pure Python geometry backend.
- Added release qualification for 90 layout combinations spanning three densities, three plot scales, five model units and short/long labels. Added checks for lane exhaustion, explicit dimension witnesses and the five drafting profiles.
- Updated the Windows/Linux CI workflow to check wheel contents against the checkout before running the installed package. Added a profile-by-profile standards and compatibility audit.
- Added a bundled OmniGB catalog and opt-in drafting profiles for mechanical, architectural, civil, food-process and workshop drawings. Reports distinguish catalog evidence, editable project presets, and clause review.
- Added a reversible `draft-layout` workflow for selected linear or aligned dimensions and leaders. It measures rendered text using an available font, checks drawing obstacles and viewport bounds, and writes a separate manifest and edit report.
- Added editable aligned, three-point angular, radius and diameter dimensions to manifest v2. Drafting QA validates witness coordinates, native measurements, display units, ordered dimension chains, title blocks, and declared flow connections.
- Added A-grade errors, B-grade layout warnings and C-grade review items to OQA. New native dimension types are selected, moved and restored during AutoCAD verification. Existing safety circuit and transaction handling remain in use.
- Added protected fixtures and an isolated installation procedure for candidate review. The candidate does not replace existing releases.

## 1.2.1rc4

- Clarify the supported drafting scope and limitations in both READMEs, with illustrative L1–L5 task levels. Add lightweight scope assessment to the agent skill while preserving required evidence gates and distinguishing defects from feature requests.

- For an overwritten version-specific AutoCAD registration, allow a verified running instance to be attached through the ROT without launching another version. A missing or wrong instance leaves the DXF available for manual handoff.
- Continue searching the document collection past a transiently busy tab. Bind the plot engine after activating the exact drawing.
- Match inch-labelled full-bleed media by physical size, preserve islands in multi-boundary DXF hatches, and include implicitly closed PDF fill edges in vector comparisons.
- Write and audit DXF measurement standards for metric and imperial drawings, with physically consistent hatch spacing.
- Convert non-mm dimension extension lengths, offsets, and text gaps at paper scale. Verify native dimension translation and restoration after normalizing the display block, using the text anchor, both bounds, and the measurement.
- Re-enumerate task-owned documents once after a rejected busy cleanup call, and close only an exact path that is still open.
- Add candidate native DXF MLEADER, solid and nested hatch, elliptical arcs and explicit B-splines. DWG editability requires host verification.
- Normalize PDF CropBox, page rotation and UserUnit coordinates, traverse nested Form geometry, and explicitly flag unresolved clipping and visibility. Include page metrics and text-position markers in review outputs.
- Validate the type and contents of native artifacts before making a success checkpoint.

## 1.2.1rc3

- Track and clean up task-owned AutoCAD documents from the first open through publication and DXF readback. Preserve the first exception, and log cleanup failures and retain artifacts.
- Keep a task-owned DWG in cleanup tracking until `Close(False)` succeeds at either reopen. If Close raises, cleanup checks the live document collection before attempting to close any remaining task-owned tab.
- Prefer the installed release's verified COM ProgID for explicit years. Confirm its live product, release, and executable. Keep the existing compatible base route and refuse ambiguous binding before changing a drawing.
- Provide shareable `doctor` output and an opt-in running-session probe that never launches AutoCAD.
- Add DXF build checkpoints and versioned intake caches. Audit the DXF database once per OQA invocation and accelerate text overlap detection. Add Lite, Standard, Advanced, and automatic execution depth.
- Add manifest v2 model and dimension display units with millimetre paper, alongside native DXF ellipse, spline, leader, multi-ring pattern hatch, and TEXT placement controls.
- Add review-only vector PDF comparison with similarity or affine controls, holdout checks, reported unsupported operators, vector differences, and PNG overlays. MLEADER and cross-version native assurance remain gated.

## 1.2.1rc2

- Isolate simulated platform discovery from the interpreter and its native file-lock implementation.
- Resolve the exact AutoCAD document after every plot, including independent verification and publication without edit sampling. Preserve existing output when plotting or verification fails.
- Add the `doctor` environment check and actionable COM version-conflict diagnostics.
- Reject PDF crop boxes displaced from their media boxes, including equal-size crops.
- Add reproducible synthetic benchmarks and isolated, experimental unit, entity and vector-PDF prototypes.

## 1.2.1rc1

- #2 Read the effective AutoCAD COM registration before explicitly versioned native jobs. Report installation, registration and live-session evidence separately. Refuse release conflicts before drawing operations and preserve the input DXF.
- #3 Rebind the saved DWG after plotting. Retry only pre-edit COM reads when a proxy is stale or busy. Keep already generated DWG and PDF on acceptance failure.
- #7 Document the end-to-end workflow, manifest and mechanical inputs, revision boundaries, standard installations in sandboxed agents, and troubleshooting for multiple AutoCAD releases.

## 1.2.0

- Bound native AutoCAD jobs with timeouts, per-user locking, fault isolation and hash-verified checkpoints. Confirm the full product in the active COM session.
- Retry read-only startup checks during transient COM busy states and resolve genuine document proxies by exact path when another tab stays active.
- Extend acceptance to mechanical, civil, architectural, food-process and workshop-layout drawings. Check directed connections, closure, measured dimensions and evidence-based hard gates.
- Compare every page of independent print outputs, validate PDF structure and flag internal drawing markers and user-facing metadata for review.
- Add host diagnostics and an opt-in **Experimental** LT DXF exchange workflow. LT 2027 native verification remains pending. Normal Windows AutoCAD publication uses the full-product COM path.
- Document side-by-side installation, upgrade, rollback and removal. Provide an installable wheel in the release ZIP and an optional standalone LT test kit.

## 1.1.0

- Added reviewed stepped-shaft and boss-flange recipes, editable section hatching, diameter/fit dimensions, native circular-runout frames, and vector datum and surface-texture marks.
- Added light, standard and full OQA with explicit discipline expectations, artifact-bound AutoCAD edit/replot evidence and distinct manual review states.
- Added intent and same-lineage DXF scope reports. Bounded revisions now verify their actual changed identities before writing.
- Added strict PDF validation and a narrowly scoped repair for duplicate AutoCAD Catalog PageMode entries. Retain the raw plot and preserve the existing page streams.
- Added synthetic A/B/C examples, actual plot previews, bilingual documentation and regression cases.

## 1.0.0

- Flag internal review notes in native DXF readbacks and include the scan in the manifest release gate.
- Document how to trace each customer change and keep unresolved issues separate from formal drawings.

- Added provenance-tagged native 2D DXF generation and geometry QA.
- Added tracked scope decisions, artifact fingerprints and separate visual confirmation.
- Added local intake cache, bounded revision operations and verified restore.
- Added a Windows AutoCAD COM adapter for DWG, full-bleed PDF and native DXF readback.
- Added a synthetic part example, offline tests, a CAD smoke script and a native regression checker.
