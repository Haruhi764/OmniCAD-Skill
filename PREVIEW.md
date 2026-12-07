# OmniCAD V1.4.0rc4 · Preview / 预览候选版

V1.3.0 remains the recommended stable release. RC4 is opt-in for testing and should be run alongside your current installation.

## 中文

- 改进 AutoCAD 只读忙碌恢复和原生可逆编辑检查。增强独立 MTEXT、曲线边界、样条多重引线、英制尺寸及比例表达。
- 更新器支持隔离安装、健康检查和回滚。在线安装要求经独立登记的发布签名。本候选提供手动安装，生产发布公钥尚未部署。
- 技术验收与人工签认分开。自动检查和实机样本结果仅覆盖所测试的对象、版本及打印配置。

### 安装和退出测试

1. 下载 Managed ZIP 和 SHA256SUMS.txt。用 `Get-FileHash -Algorithm SHA256 -LiteralPath <zip>` 核对摘要。请先确认下载源为此仓库的 Release。
2. Managed ZIP 适用于 Windows x64、Python 3.12。解压到短临时目录。新建独立短目录作为 `ROOT`，保留原 Skill 和解释器配置。从解压目录运行：

   ```powershell
   python .\skill\src\omnicad\update.py --root <ROOT> install v1.4.0rc4 <SHA256> --bundle <ZIP> --confirm
   python .\skill\src\omnicad\update.py --root <ROOT> active
   ```

3. 如需测试 Agent，按该 Agent 的配置方式登记 `active` 返回的 Skill 和 Python 路径。两个路径应指向同一代安装。用该解释器执行 `python -m omnicad doctor --workspace .`。结束测试时恢复原 Skill 路径与解释器。此前存在经验证的托管版本时，可先运行 `rollback --confirm` 再恢复 Agent 登记。已有 V1.3.0 独立安装的用户可直接切回原配置。

Standalone Wheel 可在其他平台的独立 Python 环境中用 `python -m pip install "<wheel>[intake]"` 测试离线功能。Windows 完整版 AutoCAD 的 COM 测试可加 `autocad` extra。Wheel 自身不替换 Agent 的 SKILL.md。

## English

- Bounded AutoCAD read recovery and reversible native-edit checks. Extends standalone MTEXT, curved hatch boundaries, spline multileaders, imperial dimensions and sheet scaling.
- Side-by-side installation, health checks and rollback. Online installation requires independently provisioned signing trust. Use the manual preview bundle while production signing trust is unavailable.
- Automated checks, CAD runtime evidence and professional approval remain separate.

### Install and roll back

Verify the Managed ZIP against SHA256SUMS.txt from this repository. Use Windows x64 with Python 3.12 and a new short install root. Extract the ZIP to a staging directory and run the PowerShell commands above. For Agent testing, explicitly configure both paths returned by `active`, then run `python -m omnicad doctor --workspace .` using the reported interpreter. Keep the previous Skill and interpreter registration. To exit the preview, restore both. For an earlier verified managed generation, run `rollback --confirm` first. A standalone Wheel can be tested in an isolated Python environment. Install the `intake` extra for offline tests and the `autocad` extra for Windows full AutoCAD COM.

## Compatibility / 兼容性

| Area / 范围 | Evidence and limits / 验证与限制 |
| --- | --- |
| Windows x64 / Python 3.12 | 182 tests each for source, pure-Python geometry and an installed Wheel. Managed installer and rollback exercised in isolation. |
| Linux | Offline Wheel and Python matrix results are available in the candidate's GitHub Actions run. Native DWG/COM requires Windows with full AutoCAD. |
| AutoCAD 2023 | Selected native edit, reopen, DXF readback and PDF replot fixtures passed. |
| AutoCAD 2024 / 2027 and multi-version setups | Original #8 and #9 scenarios and 2027 native operation are unverified. |
| DXF oblique extension lines | Unsupported by the candidate generation workflow. Native regeneration can change the rendered angles even when group 52 survives. |
| Agent registration / production trust | Managed generation paths were checked. Host registration and production signing trust require separate deployment verification. |
| AutoCAD LT / complex PDF | LT native COM is unsupported. Complex clipping, transparency and font substitution require separate review. |

## Help test / 欢迎实机测试

拥有 AutoCAD 2024 或 2027 的用户，欢迎用脱敏副本复验。请注明 AutoCAD 完整版号、Windows 版本、Python 版本、RC4 安装方式、操作步骤、期望结果和实际结果。针对 #8 请附脱敏 RPC 错误和忙碌时序，针对 #9 请附可公开的最小 MLEADER DXF 和移动恢复结果。斜尺寸界线测试请对比 DWG 与 DXF 在保存、重开、修改字高及 REGEN 后的界线方向。请勿提交涉密图纸、凭证、账户路径或许可证信息。

AutoCAD 2024 and 2027 users are invited to reproduce #8, #9 and the oblique-dimension issue with sanitized fixtures. Include exact versions, reproduction steps, expected and actual results. For oblique extensions, compare DWG and DXF angles after saving, reopening, changing dimension text height and running REGEN.

[反馈 / Feedback](https://github.com/Haruhi764/OmniCAD-Skill/issues) · [#8](https://github.com/Haruhi764/OmniCAD-Skill/issues/8) · [#9](https://github.com/Haruhi764/OmniCAD-Skill/issues/9)
