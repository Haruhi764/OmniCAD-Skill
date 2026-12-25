# V1.3.0 · 制图配置与验收

## 安装与回滚 / Installation and rollback

Verify the wheel against the release SHA-256 list. For the installation ZIP, open a terminal in the extracted project folder. Install it in a new Python 3.10+ environment. Keep the previous Skill directory and environment available for rollback. The release uses the same native safety circuit as RC4.

[当前源码安装](engineering-preview.md) · [历史 1.3.0 包安装命令](https://github.com/Haruhi764/SaturnCAD-Skill/blob/v1.3.0/references/drafting-v13.md)。历史包请按对应标签的命令运行。

离线 DXF 可省略 `autocad` extra。原生 DWG 和 AutoCAD PDF 需 Windows 可访问的完整版 AutoCAD。AutoCAD LT 不进入 COM 路径。回滚时将 Agent 指回原 Skill 目录，使用此前的解释器和安装包。额外的安装、权限和版本冲突处理见[安装指南](install-v12.md)。

历史包的 wheel 与解释器须配套使用。

能力证据及已知限制见 [OmniGB 审计与兼容性](omnigb-rc1-audit.md)。

## 环境与复核范围 / Environment and review scope

原生 DWG 保存与 CAD 打印已在 Windows 完整版 AutoCAD 2023 实测。AutoCAD 2024、2027及多版本同机待对应版本实机验证。LT 的交换流程为实验性，原生 COM 路径限完整版。Windows/Linux 测试覆盖 Python 3.10–3.14。macOS 的 Python 离线使用及第三方 Agent 联调待实测。

如果 Agent 无法读取本地 Skill 或调用 CLI，请在同一解释器中运行 `python -m pip show saturncad-skill` 与 `python -m saturncad doctor --workspace .`。把 Skill 放在该 Agent 可读的目录，并在其可访问的环境中标准安装 wheel。云端沙箱需挂载或上传所需文件，Windows COM 任务需在可访问完整版 AutoCAD 的本机进程执行。

If a macOS or cloud agent cannot find the Skill or CLI, confirm that the workspace can read the Skill directory and that the same Python environment can import the installed wheel. Use the commands above to check the environment. Cloud sessions need an explicit file upload or mount. Native COM executes on a Windows host with full AutoCAD.

本工具提供工程绘图和验收辅助。办公建筑样本验证现有 CAD 文件的重开、可逆编辑、DXF 回读和打印一致性。源图工程单位及固定比例、机械 G1 等工程要求仍由相关项目人工签认。标准题录、工程算法及项目预设见 [OmniGB 审计与兼容性](omnigb-rc1-audit.md)。

The office drawing is an existing-file handling and print-consistency sample. Its engineering units and fixed scale, and mechanical G1 sign-off, remain project-level professional review items. No engineering certification is implied.

## 从清单到出图 / Drafting workflow

Select the profile only for jobs whose discipline and applicable standards are known. Place explicit annotation and chain contracts in a reviewed manifest. Unchanged manifests continue through the legacy workflow.

原图复刻和局部改图应沿用已确认的原图样式与几何，可省略 `drafting`。自主设计或制图规范化任务可选用专业预设。排版仅移动清单授权的标注，不改实测尺寸或工程参数。

```json
{
  "drafting": {
    "profile": "mechanical",
    "paper": "A3",
    "dimension_layer": "DIMS",
    "style": {"dimtxt": 2.5, "dimasz": 1.8, "lane_pitch": 7},
    "required_dimensions": ["d1", "d2", "overall"],
    "chains": [{"id": "shaft", "dimensions": ["d1", "d2"], "total": "overall"}],
    "layout": {"dimensions": ["d1", "d2", "overall"], "max_lanes": 12}
  }
}
```

The names above are example entity IDs. A chain lists collinear segments in witness order. Use `total` for its overall reference dimension. Baseline dimensions can share a witness and use independent lanes. The layout step moves only reviewed dimension bases and optionally specified open `leaders`. Leader endpoints remain fixed.

```text
python -m saturncad draft-layout review.json positioned.json --report layout-evidence.json
python -m saturncad build positioned.json drawing.dxf
python -m saturncad publish positioned.json drawing.dxf native-output --year 2023 --verify-native
python -m saturncad oqa native-output/readback.dxf --job positioned.json --mode full --publication native-output/report.json
```

Select `font` using the actual font file name on the drafting and plotting machines. The planner checks the glyph map and uses font measurements where the font is available. Missing fonts or glyphs require review. It keeps the input intact and writes the evidence report even if no safe lane is found. Use `build` directly for a reviewed fixed layout.

Manifest v2 adds `aligned_dimension` (`start/end/base`), `angular_dimension` (`center/start/end/base`, non-reflex counterclockwise sweep), and `radius_dimension` / `diameter_dimension` (`center/radius/angle`). Use `expected` in model units or degrees. These are independent native dimension objects with explicit witnesses. They do not automatically follow edits to source geometry. Automatic placement covers linear and aligned dimensions. Angular and radial callouts retain the reviewed positions.

For `food-process`, each optional `flow` row names a starting and ending closed polyline, an open connector and an optional ending-node label. Use a native LEADER for a verifiable arrow. It stores its destination tip first. A plain line or polyline can establish endpoint order and requires a separate visible-arrow review. Engineering order comes from the supplied contract.

## 依据与严重等级 / Rule evidence

| Profile | Registered sources and scope |
| --- | --- |
| `mechanical` | GB/T 14689、14690、14691、14692、17450、10609.1、4457.4、4458.4、4458.5. Paper, scale, lettering, figure conventions, linework, title block and dimensions. |
| `architecture` and `workshop-layout` | GB/T 50001-2017, for building drawings and the building envelope. Equipment process requirements still come from the job. |
| `civil` | Common technical drawing standards. Supply project-specific civil requirements and check applicability independently. |
| `food-process` | Common drawing metadata and a GB/T 6567.1-2008 catalog link for jobs involving pipework symbols. The process graph uses the reviewed job contract. |

The exact editions and official URLs are reported from the bundled catalog. Measured checks compare geometry, paper format and the job contract. Graphic lengths in profile styles are paper millimetres and are editable project presets. Numerical comparison tolerance is separate from manufacturing and construction tolerances. Tolerances, material data, fit selection and pipework symbol applicability require their own engineering inputs.

Grade A errors fail DXF preflight or readback audit. Grade B records spatial and drafting warnings. Grade C records missing evidence and clause review. The latter can be resolved in strict acceptance by explicit hash-bound human evidence. Path, glyph and collision analysis helps prepare an independent review of PDF appearance. It does not validate every standard clause.

### OmniGB source and reuse

The public OmniSolidWorks-Skill OmniGB Core was reviewed at `cdd501e8443f224ec460d21bae7c24cb91defac8`. V1.3.0 embeds its catalog and ISO paper data with its [MIT notice](../src/saturncad/OMNIGB_LICENSE.txt), and adapts the reviewed dimension-chain and lane concepts to DXF readback and paper-space geometry. SolidWorks-specific projection, BOM and balloon APIs remain in their original project. Only public catalog metadata is bundled. [Pinned upstream OmniGB code](https://github.com/Haruhi764/OmniSolidWorks-Skill/blob/cdd501e8443f224ec460d21bae7c24cb91defac8/scripts/omni_gb.py)

See [verification scope and report binding](acceptance-v12.md) and [manifest v1/v2](manifest.md). Native host validation is recorded separately from offline tests.
