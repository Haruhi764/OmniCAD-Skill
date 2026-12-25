# V1.4 RC3 发布资格与恢复

正式版为 V1.3.0。RC3 延续候选分支。更新器为健康检查通过的 Skill、Wheel 和持久运行环境记录指纹。激活及回滚前核对相应文件，回滚检查不启动被修改的旧解释器。指纹范围排除 Python 运行缓存，运行目录及活动指针由用户本机权限保护。先前没有安装指纹的候选不能作为自动回滚目标，应保留原目录并用已验证的原安装包在新目录重装。

进程非正常退出时保留 .update-lock。确认没有连续更新操作并读取记录的 PID 后，可运行 python update.py --root ROOT recover-lock PID --confirm。仍存在或无法判断的 PID 阻止恢复。死进程的锁文件归档，保留中断候选、日志及原活动指针。该命令不会结束应用进程。卸载使用该版本专用解释器的 pip uninstall；先退出其中的应用并切回保留版本，避免破坏活动环境。若需重装同一版本，可使用新的托管目录。

正式签名仍需独立操作员、可信配置和仅审核方可写的暂存区。报告必含未签认的专业完整性、目视和版面复核。审查前后的哈希核对可发现同一过程中的普通文件替换；对主动并发写入，使用受保护的工程快照。未部署隔离的生产授权环境，禁止将测试台账当成工程签认。

Autodesk 将 IsQuiescent 定义为只读的宿主状态，读取成功不能保证随后写操作的完成。保留单次写入和保存重开证据。ObjectARX 的 setOblique 使用相对轴线的弧度参数，不能将其直接作为 WCS 角或用缓存代替 DWG 再生成验证。托管 .NET 的 Database.ReadDwgFile 支持隔离数据库路线，需核对惰性加载、代码页转换和宿主版本，本轮未部署该后端。

[Autodesk IsQuiescent](https://help.autodesk.com/cloudhelp/2024/KOR/AutoCAD-ActiveX-Reference/files/GUID-7537010D-4A81-48CA-BF03-86AFFF09653D.htm) · [Autodesk setOblique](https://help.autodesk.com/cloudhelp/2027/ENU/OARX-RefGuide/files/OARX-RefGuide-AcDbRotatedDimension__setOblique_double.html) · [Autodesk ReadDwgFile](https://help.autodesk.com/cloudhelp/2024/ENU/OARX-ManagedRefGuide/files/OARX-ManagedRefGuide-Autodesk_AutoCAD_DatabaseServices_Database_ReadDwgFile_string_FileOpenMode__MarshalAsUnmanagedType_U1__bool_string.html)
