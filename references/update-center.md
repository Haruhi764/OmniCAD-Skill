# OmniCAD 1.5.0 更新中心

本版提供版本查询和[独立安装包](engineering-preview.md)。手动安装 ZIP 与托管更新包格式不同。1.5.0 没有附带生产签名的托管包，自动安装会安全停止。下方 `install` 行仅演示历史 1.4.0rc4 的本地托管包用法，不能用于 1.5.0 的安装 ZIP。不要将旧包或普通 ZIP 改名代用。

## 使用

首次使用可从已核对哈希的安装包找到 skill/src/omnicad/update.py，用现有 Python 直接运行该文件作为引导器。已安装环境可用 python -m omnicad update。新建一个专用空目录作为 ROOT。

    python update.py --root ROOT check --channel stable
    python update.py --root ROOT install v1.4.0rc4 SHA256 --bundle OmniCAD-1.4.0rc4-managed.zip --confirm
    python update.py --root ROOT active
    python update.py --root ROOT history
    python update.py --root ROOT rollback --confirm

联网安装省略 --bundle，指定目标通道，并提供另行部署的 --release-trust 和 --ssh-keygen 绝对路径。先将 check 输出中的版本、Release Notes、兼容性及摘要交给用户确认。官方 Release 必须提供约定命名的 managed ZIP 及 GitHub API 的资产 SHA-256。旧式资产即使显示更新，也不会进入自动安装。Stable 查询 latest，RC 接受正式和 RC，Beta 也接受 beta。预览通道查询最近一页。普通绘图、启动及体检不会联网。check 返回更新提醒，当前没有后台定时通知。

Wheel、Skill、示例和说明进入同一新版本目录。利用独立 venv 从已校验 Wheel 安装，进行依赖、构建和回读检查后原子切换指针。安装失败保留候选现场及旧版本指针。安装前的原环境保留作为备份。active 提供同一代的 Skill 与解释器路径和文件变化信息。现有 Agent 的 Skill 扫描目录需由用户显式登记或切回，更新中心未获得修改宿主配置的权限。因异常断电保留的 .update-lock 需确认更新进程结束后由用户处置。

公网请求仅下载 GitHub 元数据或发布资产，不上传项目或身份数据。托管在线安装要求独立 OpenSSH 签名，生产发布公钥仍待维护者通过可信渠道部署。独立工程验收签名仍使用受控审核端，与软件更新审批分开。

[GitHub Releases API](https://docs.github.com/en/rest/releases/releases) · [独立工程交付授权](release-authority.md)

RC2 新增提醒、HTTP 诊断、宿主路径核对与旧版迁移。见 [RC2 更新说明](update-rc2.md)。

RC3 的指纹、旧候选迁移与中断恢复见 [RC3 资格说明](qualification-rc3.md)。


## 软件发布签名

发布方以独立密钥对 `release_statement(tag, digest)` 返回的原始字节签名，使用 `ssh-keygen -Y sign -n release@omnicad-skill`。声明按 LF 分隔仓库名、精确标签、约定的 managed ZIP 文件名和小写 SHA-256，末尾有 LF。将分离签名作为 ZIP 同名加 `.sig` 的附件提供。维护方从发布源之外配置 OpenSSH allowed-signers 表，主体为 `omnicad-release`，命名空间限定为 `release@omnicad-skill`。公钥表及验签程序由安装管理方保护。更新器在下载 ZIP 前验签，在解包和执行前重新计算 ZIP 摘要。本地 `--bundle` 用于用户通过独立渠道核验过的文件，需要显式提供 SHA-256 并确认。生产密钥保管、撤销与轮换必须由维护者部署验证。

Windows 候选使用较短的安装根目录。安装器在创建虚拟环境前检查 Wheel 文件的目标路径长度。触发 Win32 路径限制时，改用短目录并保留旧版本状态。
