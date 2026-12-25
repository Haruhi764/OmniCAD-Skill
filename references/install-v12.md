# Installation and compatibility / 安装与兼容性

Install the current SaturnCAD checkout following the [installation guide](engineering-preview.md). For the [archived 1.2.0 release](https://github.com/Haruhi764/SaturnCAD-Skill/releases/tag/v1.2.0), compare the ZIP against its SHA256SUMS.txt before extraction and use the [original installation commands](https://github.com/Haruhi764/SaturnCAD-Skill/blob/v1.2.0/references/install-v12.md). Do not mix module names between generations.

Use `python` in place of `py -3` if needed. Windows without AutoCAD or other supported Python platforms can use the wheel with `[intake]` for DXF and PDF checks. The wheel bundles SaturnCAD. Pip obtains runtime dependencies separately. From a clean source checkout use `python -m pip install ".[intake,autocad]"` inside its own venv. Poppler is separately installed for render and print comparison.

## Upgrade, uninstall and rollback / 升级、卸载与回滚

1. 把 V1.2 解压到新目录，创建独立虚拟环境，使用其 Python 路径运行上面的合成示例。原 V1.1 环境可以继续用于生产。测试新版本时使用新的输出文件名和目录。
2. 需要在 Codex 中启用 V1.2 Skill 时，将原 Skill 文件夹备份到技能扫描范围之外，再装入含 `SKILL.md` 的 V1.2 源码文件夹。每次只启用一个同名 Skill。CLI 可独立使用。
3. 回滚时把 V1.1 Skill 文件夹放回原位，恢复此前的 V1.1 Python 路径。历史版本可从 [V1.1.0 Release](https://github.com/Haruhi764/SaturnCAD-Skill/releases/tag/v1.1.0) 取回。
4. 卸载 V1.2 CLI 可运行 `& $py -m pip uninstall saturncad-skill`，或关闭相关进程后移除本次专用虚拟环境。需要移除 Skill 时，仅移除启用的 V1.2 Skill 文件夹。工程文件、测试输出及旧版环境分别保存。

Install and verify the new CLI in its own venv before switching the active Codex skill. Back up the old skill outside discovery, then enable the V1.2 folder containing `SKILL.md`. Roll back by restoring the old skill and using its original interpreter. Remove V1.2 with pip inside that environment or remove its dedicated venv once its programs have exited.

## Cross-agent and sandboxed installation / 跨 Agent 与沙箱

将整个 Skill 目录按宿主的文档放到支持标准 `SKILL.md` 的 Agent 技能目录，保留相对引用。CLI 可在 Agent 能读取的独立 Python 环境中单独安装。沙箱优先使用标准安装，让包实际写入 `site-packages`，避免 `pip install -e` 的 `.pth` 跨越目录权限。示例中的 `<skill_dir>` 是包含 `pyproject.toml` 的安装来源目录。

```powershell
python -m pip install "<skill_dir>[intake,autocad]"
python -m saturncad --help
```

若 Python 的 Scripts 不在 PATH，用同一环境的解释器运行 `python -m saturncad`。已装 V1.2.0 时，可在独立 venv 安装 V1.2.1 候选包的 wheel。回滚时切回原解释器与原 Skill 目录，保留两版输出及失败现场。

### 多版本 Windows AutoCAD / Side-by-side releases

原生 COM 需要 Windows 完整版 AutoCAD 及安装、授权和当前用户均可访问的本机桌面 CAD 环境。沙箱只拥有 Python 并不代表可访问宿主 CAD。

先运行 `python -m saturncad capabilities --year 2024`，查看 `installed`、`com_registration` 和 `running_instance`。注册目标依据有效 CLSID 的 `LocalServer32` 可执行文件判定。诊断只读注册表，运行实例状态为 `not_probed`。原生作业在写图前另行核对实际 COM 会话身份。指定 `--year` 而注册冲突或无法识别时，发布返回 `version_conflict`，输入 DXF 留在原位供目标 CAD 手动打开。

Use `capabilities --year YEAR` to distinguish installed products from the effective COM registration. Live identity is checked again inside the native worker. A mismatched or unverifiable explicit release blocks native output and preserves the offline DXF. This patch leaves Windows COM registration intact.

## Compatibility / 兼容性

| Workflow | Platform and evidence |
| --- | --- |
| DXF build, revision and OQA | Python 3.10+. PDF checks use `intake`. Run repository tests before deploying to a new environment. |
| Native DWG save, reopen, edit and PDF | Licensed full AutoCAD on Windows with `autocad` and `intake` extras. Release smoke tested on full AutoCAD 2023 (R24.2). Other versions need local verification. |
| AutoCAD LT | **Experimental** opt-in DXF exchange. Windows LT 2027 native acceptance pending. [Test kit and workflow](lt-compatibility.md). |
| PDF visual and print comparison | Install Poppler for raster comparison. Inspect fonts, legibility and layout manually. |

Issue #7 记录了单一用户在 Windows、Python 3.14.2 上运行 V1.2.0 的结果。其报告适用于该用户的组合。候选包的实测环境见随附测试报告。

## Known limitations / 已知问题

- Native work locks within the user session. A timeout stops the worker and preserves the checkpoint. Verify the AutoCAD session before using `saturncad native-reset --confirm-host-reviewed` and create a new output directory for a new attempt.
- Native PDF drivers, plot styles and fonts vary. The repair utility covers the known duplicate PDF catalog `PageMode` case. Other structural errors require review.
- DXF interchange can lose custom entities, application metadata, external dependencies, or native behavior. Keep the original DWG and test a copy. LT users complete native save, reopen and plot inside AutoCAD LT.
- Digital comparison tolerances are tied to the reviewed drawing contract. Engineering judgments, ambiguous annotations and visual readability need independent review.

## Diagnostics / 诊断

1. 在 Codex 或其他支持标准 `SKILL.md` 的 Agent 中，按其技能发现规则放入整个 Skill 目录。保持 `references` 相对路径。CLI 安装到 Agent 可以读取的独立 venv。用该解释器执行标准安装，Windows 完整版用 `python -m pip install "<skill_dir>[intake,autocad]"`，Linux 或纯 DXF 可用基础包或 `[intake]`。命令入口为 `python -m saturncad`。
2. 运行 `python -m saturncad doctor --workspace . --year 2024`（以实际目标年份替换）。它试写并删除一个临时探针文件，报告模块是否存在、Poppler、注册和断路器。它不启动 CAD。目录不可写时换到有权限且长度合适的输出目录。模块存在仍需要真实解释器和窗口会话验证。
3. 注册目标不符时，用 `build job.json drawing.dxf` 生成、用 `audit job.json drawing.dxf` 核对，再在所需 AutoCAD 版本中手动打开此 DXF。包含必须目视项目的 `audit` 可能返回 2。现场具备正确注册和实际运行身份时可重试原生发布，使用新输出目录保存每次证据。
4. 若日志提示忙碌、代理异常、断路器或中断标记，先保留 DWG、PDF、DXF、worker 日志和检查点。只在确认 CAD 已恢复、没有残留写操作后，才由用户明确执行 `native-reset --confirm-host-reviewed`。收到失败的尚未验收的产物需保留原状态。
5. 设计团队可通过候选包在新 venv 验证后再切换 Skill。RC1 与稳定版可通过恢复原 Skill 路径及解释器回滚。不同 Python、Agent 和 CAD 版本以各自测试记录为准。

## RC4 diagnosis and rollback

- Keep an independent virtual environment and one active Skill directory per Agent. Install the current source with `python -m pip install ".[intake,autocad]"` on Windows when native CAD is needed. Other platforms can use the base package or `[intake]`. Run the same interpreter in the Agent's permitted workspace.
- `python -m saturncad doctor --workspace . --year 2023` prints a shareable summary. Add `--probe-running` only to read a discoverable COM instance in your current Windows session. The default leaves COM untouched. The probe reports ROT visibility rather than every running process.
- An explicit year prefers a versioned ProgID after matching its executable to the installed inventory. The live version and executable must match. If no route or live identity can be verified, preserve the input DXF and open a copy in the intended AutoCAD. The base ProgID remains available under the existing conservative registration checks.
- If the destination is in use or denied, close the specific drawing or reader holding the file, then use an existing writable parent and a new output name. Quote paths containing spaces or Chinese text. Never discard an unreviewed native state marker after a timeout.
- To roll back, switch to the preserved RC3 Skill directory and interpreter. In the isolated candidate environment, `python -m pip uninstall saturncad-skill` removes the CLI distribution without touching drawings or Agent configuration. Reinstall the verified RC3 wheel if reusing that interpreter.
- Codex、Claude Code、DSH 和其他 Harness 各自决定 Skill 发现路径。将包含 `SKILL.md` 及相对引用的完整目录按平台说明注册，并使用独立环境中的 `python -m saturncad doctor --workspace .` 验证。第三方 Agent 的实际注册、权限和本机 COM 联调仍待验证。
