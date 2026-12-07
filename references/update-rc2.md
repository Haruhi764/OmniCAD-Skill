# V1.4.0rc2 更新与验收增量

更新提醒默认关闭。显式启动入口提供首次选择提示。开启后可让用户自己的启动脚本调用 startup --online。普通绘图命令和无 --online 的 startup 不请求网络。缓存按通道与当前版本区分，受配置的周期及 GitHub 的重试时间约束。安装始终重新确认官方版本和摘要。提醒缓存不能授权安装。

    python update.py --root ROOT preferences on --channel rc --hours 24
    python update.py --root ROOT startup --online
    python update.py --root ROOT preferences off
    python update.py --root ROOT active --skill-path <实际Skill目录> --interpreter <实际Python路径>

最后一条比对用户提供的宿主路径及候选文件指纹。各 Agent 的实际注册仍由用户操作。无权修改宿主配置。用于 V1.3.0 旧资产的迁移路径为保留旧包和解释器，以已校验的候选包另装。GitHub 返回旧资产时展示可人工核验的文件，旧包不会被自动执行。发布端以后可选择 GitHub Artifact Attestation，并按固定仓库和工作流验证；当前未部署独立签名或证明。

安装归档只允许 Skill、Wheel 和清单条目。解包读取与 SHA-256 校验同一份私有快照。新增运行时预检，拒绝不匹配的 Python 小版本、系统及平台。旧 RC1 格式仍在本机安装链经 Wheel 检查。失败发生在活动指针切换前时保留原版本。

[GitHub REST 限流说明](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) · [GitHub Artifact Attestation](https://docs.github.com/en/actions/security-for-github-actions/using-artifact-attestations/using-artifact-attestations-to-establish-provenance-for-builds)
