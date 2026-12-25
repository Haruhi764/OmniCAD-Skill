# 第三方依赖与转发说明

本页按 [项目依赖声明](../pyproject.toml) 与本地可见的发行元数据写成，供准备源码、安装包和离线包时核对。清点基准为 SaturnCAD-Skill 1.5.0b1、Windows x64、CPython 3.12。下列版本是一次可复查的安装组合，项目没有将它们全部锁定。本页没有认证某个待发布 ZIP，也不提供法律保证。

**建议优先提供源码和只含自有 wheel 的联网安装包。当前不建议把第三方 wheel 一起转发。** 接收者需要可用的包源，安装说明应明确联网条件。确需离线部署时，先按目标平台复核实际 wheel 和其中的二进制组件。

## 先辨认交付内容

| 交付物 | 实际带出的内容 | 随包保留与核验 |
|---|---|---|
| 项目源码或源码 ZIP | 自有代码、OmniGB 派生数据及所选文档和示例 | 保留根 [LICENSE](../LICENSE)、[OmniGB 许可](../src/saturncad/OMNIGB_LICENSE.txt) 和来源注释。检查实际清单，排除虚拟环境、下载缓存、私有证据及无关二进制 |
| 自有 wheel | 预期为 `saturncad/` 与本项目的 `.dist-info/`，通过 `Requires-Dist` 声明安装依赖 | 解开核对自有许可正文、包内 `OMNIGB_LICENSE.txt`、`omni_gb_standards.json`、包名、版本、依赖和全部额外成员。构建时选择 `--no-deps` 不能替代查包 |
| 只放一枚自有 wheel 的联网安装 ZIP | 自有 wheel、安装说明及可选的自有源码和文件清单 | 核对外层 ZIP 和内层 wheel。安装时由 pip 从配置的包源解析依赖。不要承诺在没有网络、缓存或预装依赖的干净环境里可以离线安装 |
| 受管离线 ZIP | `skill/`、`wheelhouse/*.whl` 和 `bundle.json` | 每枚实际装入的 wheel 都要清点，包含误放的工具。逐包保存许可正文、版权、免责声明、适用的 NOTICE 和组件归属，另查对应源码、运行库转发条件和平台兼容性 |

项目自有部分采用 MIT，版权所有者为 2026 年 SaturnCAD-Skill contributors。[纸幅数据来源注释](../src/saturncad/omnigb.py) 标明对 OmniSolidWorks-Skill 的 OmniGB Core 有改编，另保留 2026 年 Haruhi764 的 MIT 声明。两份声明分别随相关内容保存。标准目录信息、外部规范正文、厂商软件和字体各有权利边界。参见[既有来源记录](provenance.md)。

## 运行依赖和离线清单

只安装基础功能时，直接依赖为 `ezdxf>=1.4,<2`。本地 ezdxf 声明还需要 `pyparsing>=3.0.0`、`typing_extensions>=4.6.0`、NumPy 和 fontTools。项目的字形复核也直接使用 fontTools。`intake` 增加 `pypdf>=5,<7` 和 `Pillow>=10`，`autocad` 在 Windows 上增加 `pywin32>=306`。表内主许可只概括发行元数据，子组件条件另列。转发时以对应制品自带的正文为准，摘要无法替代许可原文。

| 位置 | 本地发行包 | 主许可、归属与需随附的材料 |
|---|---|---|
| 基础 | ezdxf 1.4.5 | MIT，Manfred Moitzi。保留版权、许可及免责文字 |
| 基础 | pyparsing 3.3.3 | MIT，Paul McGuire。保留完整声明 |
| 基础 | typing_extensions 4.16.0 | PSF-2.0。连同许可文件内的历史条款和版权一并保留，有改动时按适用条款说明变更 |
| 基础 | fontTools 4.69.1 | MIT，Just van Rossum。保留 `LICENSE` 和 `LICENSE.external`。后者包括 Adobe AGL/AGLFN、cu2qu、文件系统代码及测试字体的不同条款 |
| 基础 | NumPy 2.5.5 | NumPy Developers，顶层表达式包含 BSD-3-Clause、0BSD、MIT、Zlib、CC0-1.0。保留整棵许可目录及随模块提供的声明，复核所含 DLL |
| PDF | pypdf 6.21.4 | BSD-3-Clause，Mathieu Fenniak、Ashish Kulkarni、Steve Witham 等。保留版权、条件、免责及禁止擅用名称背书的限制 |
| 图像 | Pillow 13.0.0 | MIT-CMU，Secret Labs AB、Fredrik Lundh、Jeffrey “Alex” Clark 及贡献者。保留完整组合许可，将版权和许可声明纳入支持文档，注意宣传用名限制 |
| Windows COM | pywin32 312 | 顶层元数据标注 PSF。保留 Mark Hammond、Greg Stein 等人的分组件声明及附加许可，不能只转录 PSF 标签 |

[受管打包器](../scripts/build_managed_bundle.py) 收集给定目录内所有 `*.whl`。[更新程序](../src/saturncad/update.py) 逐枚安装，使用 `--no-index` 和 `--no-deps`。健康检查导入 PIL 与 pypdf，在 Windows 还导入 win32com.client。因此本次 Windows 组合需要**一枚自有 wheel 加八枚第三方 wheel**。非 Windows 的同一功能组合按标记少一枚 pywin32，仍须重新选取目标平台的 wheel。当前组合的 NumPy 要求 Python 3.12 及以上，fontTools 与 Pillow 要求 3.11 及以上。项目支持 Python 3.10 不代表这组具体二进制可直接复用。

## 离线转发前尚需处理

- **NumPy** 的本地 `LICENSE.txt` 列出 OpenBLAS、LAPACK 和带 GCC Runtime Library Exception 3.1 的 GCC 运行库。需保留相应条款并核查例外适用性。还发现 `numpy.libs/msvcp140-*.dll`，未从本次 NumPy 许可材料确认该文件的转发依据。其他包的 Microsoft 说明不能代替该文件的依据。
- **Pillow** 的组合许可还覆盖 FreeType、HarfBuzz、libjpeg-turbo、libavif 等。对实际使用 FreeType License 的二进制，在随附文档中注明其中部分基于 FreeType 团队的工作。涉及所列 IJG 二进制条款时，文档需包含 “This software is based in part on the work of the Independent JPEG Group.” 另按所含 TurboJPEG 等组件检查 Modified BSD 正文要求。保留 `PIL/IcoImagePlugin.py` 等文件的原有声明。
- **pywin32** 还包含 Pythonwin、Scintilla、IDLE、ISAPI、MAPIStubLibrary 和 adodbapi。MAPI 目录的 `NOTICE.md` 与 MIT 正文应同时保留。adodbapi 的源码头指明 LGPL 2.1 或后续版本。按实际交付的源码、二进制及组合方式复核库源码、修改说明和替换机制等适用条件。
- **fontTools** 的附加许可涉及 BSD、Apache-2.0、MIT 和 SIL OFL。核对实际所含文件和适用的归属、NOTICE、改动说明。提到测试字体的许可不表示另有权分发系统字体。
- 当前打包器不会自动生成逐件归属清单。建议把可阅读的许可证副本和索引放在已纳入打包规则的 `skill/references/` 下，例如 `skill/references/third-party-notices/`。使用安装器允许的文件名并纳入包内校验。不要只在 ZIP 根目录另放一份清单。未核清的组件留给接收者通过其获准的软件来源安装。

## 开发工具与外部程序

| 范围 | 本地观察与处理建议 |
|---|---|
| 构建与安装 | 构建后端声明 `setuptools>=68`。本地 setuptools 84.2.1、wheel 0.48.0、pip 25.0.1 主许可为 MIT，packaging 26.4 为 Apache-2.0 或 BSD-2-Clause。工具本身还能包含其他依赖，例如 setuptools 内的 autocommand 采用 LGPLv3。无需把这些工具加入运行包 |
| 开发与复核 | 可选脚本使用 Shapely 2.2.0 和 resvg_py 0.6.0。前者主许可 BSD-3-Clause，另含 GEOS 的 LGPL 2.1 和 Windows 运行库说明。后者元数据为 MIT，尚未逐项核实 Rust 组件。本地另有 PyYAML 6.0.5，MIT，未见被列为项目运行依赖。三者均不建议捎带 |
| 独立软件与素材 | Poppler 的 `pdftoppm`、OpenSSH 验证工具、Python 解释器、AutoCAD、驱动和系统字体不属于上述八枚 wheel。按需在使用端单独取得。示例 PDF 内嵌字体仍须按具体文件与授权核对，保留字体自身归属 |

维护者应在每次变更版本、操作系统、Python ABI 或附带文件时重新核对实际制品。文件哈希能确认字节是否相同，无法证明许可授权、来源真实性或已完成开源分发审查。
