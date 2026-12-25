# 独立工程交付授权

绘图工作流以候选文件和技术证据为止。候选 `audit` 和 `publish` 的退出码 0 表示技术候选通过对应检查。任意 `--review` JSON 在此阶段只作历史输入，`release_ready_by_manifest` 永远为 false。使用 `accept` 获取进入独立审核所需的结构化技术证据。

## 信任边界

绘图工作区、普通进程、输入 JSON、环境变量和生成的报告均可由绘图 Agent 改写。审核身份必须由发布方通过独立渠道核定。发布方在专用账户或独立机器上预先登记审核主体和公钥，保护审核台账、验证工具、配置、待发文件及最终分发凭据。审核人用独立账户或硬件令牌签名。生产私钥、SSH Agent 套接字、硬件签名接口与部署口令均应对绘图 Agent 不可访问。SaturnCAD 验证模块只调用 OpenSSH 的公钥验签接口。

同一账户内任选公钥、程序路径或 SQLite 文件，只能得到该自建环境的结论。正式分发端必须固定自身审核服务的可执行文件和公钥登记表，只接受该服务对受保护暂存区的结果。绘图目录里的 `authorized` 字段不能成为分发依据。签名证明登记密钥签过指定数据。审核人的现实身份、职位、专业资质及是否审过图纸，仍需由发布机构管理。

## 部署与执行

1. 发布侧以受控安装运行技术审查。受保护的暂存目录应包含 `drawing.dxf`，DWG/PDF 任务还要有 `drawing.dwg` 和 `drawing.pdf`。另外放入 `job.json`、`contract.json` 和发布侧当轮运行 `saturncad accept --report` 取得的 `technical.json`。原生证据需来自发布侧信任的运行环境。Agent 自报的原生测试或报告不应直接进入该目录。
2. 发布侧在隔离环境执行 `python -I -m saturncad.authorization issue STATE STAGE CHALLENGE PROJECT REVISION dwg-pdf`。DXF 独立交付用 `dxf`。如存在关键工程失败、未定范围、资料格式不齐或技术证据缺失，先解决这些问题。
3. 审核人检查原始参照、图纸及风险说明，按挑战内容填写收据，并使用本机批准的密钥运行 `ssh-keygen -Y sign -f <reviewer-key> -n saturncad-engineering-release-v1 receipt.json`。收据顶层包含 `schema`、完整的 `challenge`、`principal`、`decision`、`issued_at` 和 `checks`。逐项 `checks` 等于挑战中的 `required_checks`，每项有真实的 `state: "passed"` 及审核 `note`。挑战有效期最长一天。若意见未通过，保留事实记录并停止签发批准。
4. 独立发布侧运行 `python -I -m saturncad.authorization consume STATE RECEIPT SIGNATURE TRUST SSH_KEYGEN`。信任表由部署方固定为绝对路径，使用 OpenSSH allowed-signers 格式，并将命名空间设置为 `saturncad-engineering-release-v1`。轮换密钥时替换受控公钥表；如有 KRL，指定 `--revoked`。
5. 验签成功后，服务重新哈希暂存内容与技术证据，并在 SQLite 原子地消费挑战。发布侧只能从同一受保护暂存目录分发匹配哈希的文件。归档收据、签名、台账条目和实际交付哈希。恢复服务备份时保留已消费状态，防止回滚放行旧挑战。

发布目标、项目、修订号、文件哈希、要求和技术报告任一变化都需要新挑战。验签失败或超时保持待审核。生产部署要另行演练发布权限、账户隔离、撤销和灾备。软件测试中的一次性密钥从不登记到生产，当前实验也未接触正式审核私钥。

[OpenSSH 签名验证](https://man.openbsd.org/ssh-keygen#Y) · [NIST 签名与信任锚管理](https://www.nist.gov/publications/security-considerations-code-signing)
