# Windows 便携版发行须知

Boyo 源仓采用项目原许可证，第三方组件仍适用各自许可。可直接运行的 PyInstaller 目录与源仓是两个独立交付物，不要把 EXE、app、local 或模型提交到源码仓库。

构建产物保留项目 LICENSE、THIRD_PARTY.md、GNU LGPL/GPL 完整文本，并汇集该构建使用的官方 Python 环境发行包的 LICENSE/NOTICE/COPYING 授权文件及元数据许可声明。清单可能包含未被最终打包的已安装组件，属于保守保留，并非声称清单外的文件必然获某一许可。发布者须对最终收集的真实组件核实对应许可与通知。Qt Community Edition 适用 LGPLv3/GPLv3 等各模块许可。Qt Virtual Keyboard 为 GPL-only 可选组件，Windows 桌面程序不使用它，构建从收集清单排除；不是 Windows 系统输入法。

Qt/PySide6 的外部 DLL 与 Python 扩展以可替换文件形式留在 app 目录，没有封死在单个程序文件内。用户可以按相应许可改动/替换与 ABI 兼容的库，并为调试这些改动进行逆向工程。应用不限制这一行为。上游来源与核查依据：

- https://doc.qt.io/qt-6/licensing.html
- https://doc.qt.io/qtforpython-6/licenses.html
- https://doc.qt.io/qt-6/licenses-used-in-qt.html
- https://download.qt.io/archive/qt/
- https://download.qt.io/official_releases/QtForPython/
- https://code.qt.io/cgit/qt/
- https://code.qt.io/cgit/pyside/pyside-setup.git/

公开二进制前，发布者必须根据实际构建清单，确保精确版本的 LGPL/GPL 对应源（包括适用的修改、构建信息及第三方通知）以许可证允许的方式与二进制一同提供，核实源码供应途径可用；不要将仅列上游链接误当成已满足对应源码义务。未完成这一步时，构建可用于本地验证，但不要对外发行该二进制。专有 Photoshop / Adobe Camera Raw 不随包分发。

当前 Windows 验证环境使用 Qt/PySide6 6.12.0。官方源码索引及对应源码包：

- https://download.qt.io/archive/qt/6.12/6.12.0/submodules/
- https://download.qt.io/archive/qt/6.12/6.12.0/single/qt-everywhere-src-6.12.0.tar.xz
- https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/
- https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/pyside-setup-everywhere-src-6.12.0.tar.xz


## 实际发行依赖补充
本候选不收集 QtGui 自动带入、但 Boyo 不使用的 qpdf.dll 与 Qt6Pdf.dll；没有移除其它图像格式插件。

rawpy 0.27.1 的 raw_r.dll 为 LibRaw 0.22.1-Release，随包保留 LGPL 2.1 完整文本。对应候选源：https://www.libraw.org/news/libraw-0-22-1-release 、https://github.com/LibRaw/LibRaw/releases/tag/0.22.1 。rawpy 的实际构建脚本及其可能的补丁从 https://github.com/letmaik/rawpy/releases 核对 v0.27.1。动态库 raw_r.dll 可在兼容 ABI 下替换。

Qt 6.12.0 的完整对应源码候选为 https://download.qt.io/archive/qt/6.12/6.12.0/single/qt-everywhere-src-6.12.0.tar.xz ，模块源码索引同上；PySide6/Shiboken 6.12.0 官方源码 https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/ 。发布者须保留源码、实际构建信息及适用补丁；Qt LGPLv3 §4 与 GPLv3 §6(d)的具体供给条件见 https://doc.qt.io/qt-6/lgpl.html 和 https://doc.qt.io/qt-6/gpl.html 。可用兼容动态库替换外置 Qt/PySide6/LibRaw DLL，不限制为库修改而进行的调试。

精确版本第三方通知及实际构建 SBOM 参考 https://doc.qt.io/qt-6/sbom.html 、https://doc.qt.io/qt-6/licenses-used-in-qt.html ，不把更高版本 SBOM 当实际发行清单。源提供安排仍需发布者验证可用，附带源码下载说明不能自动证明已满足完整许可。

## 实际打包 Qt 模块的上游版本

Windows 0.8.7 便携构建中的 Qt 6.12.0 DLL 与图像、平台插件涉及以下模块。官方源码版本页面也可用于核实下载路径：

- Qt Base：https://github.com/qt/qtbase/releases/tag/v6.12.0
- Qt Declarative：https://github.com/qt/qtdeclarative/releases/tag/v6.12.0
- Qt SVG：https://github.com/qt/qtsvg/releases/tag/v6.12.0
- Qt Image Formats：https://github.com/qt/qtimageformats/releases/tag/v6.12.0
- Qt for Python 6.12.0：https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/
- LibRaw 0.22.1：https://www.libraw.org/news/libraw-0-22-1-release
- rawpy 0.27.1：https://github.com/letmaik/rawpy/releases/tag/v0.27.1

以上页面可确认对应发行版本，不能单凭标签确认 wheel 二进制的实际构建补丁。公开发行者仍须确定所需的完整对应源码与构建资料可获得，并在二进制下载处维护等价源码获取渠道。

便携包内的 DINOv2 Small 权重是固定公开模型，文件 SHA-256 为 04d27f3400d059fc0cfd7d17dd1909a75bf3ea8fb3eeb48b97cb99e57ee20081；上游模型页和对应 Apache-2.0 声明见 THIRD_PARTY.md，Apache 许可证随 timm 第三方许可证一并提供。没有附带个人学习模型、数据库和配置。
