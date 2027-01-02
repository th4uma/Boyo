# 开发说明

## 运行环境

Boyo 是 Python / PySide6 原生 Windows 应用，源码位于 `src/boyo`。当前验证环境为 Windows x64、Python 3.11。开发时将源码签出到一个独立目录下的 `source`（例如 `Boyo-dev/source`）；旁边的 `local` 只给这份源码使用。第一次安装见仓库 README。

```powershell
..\local\environment\Scripts\python.exe .\launcher.py
```

通过 `launcher.py` 或 `启动Boyo.cmd` 启动，会把临时文件、字节码和模型缓存放到 `local`，保持源码目录整洁。

## 模块划分

| 模块 | 职责 |
| --- | --- |
| `gui`、`ui`、`group_navigation` | 界面组合、信号与交互、工作区布局和分组导航 |
| `library_loader` | 异步图库快照、读取代次、丢弃过期结果、决策覆盖 |
| `task_scheduler` | 最多两个独立图库并行，同库、目录重叠或全局维护互斥；取消运行与排队任务 |
| `decision_writer` | 串行保存决策、逐图库计数与重叠请求 |
| `file_workflow` | 文件检查、执行、恢复、图集导出及计划状态管理 |
| `review_workflow` | 扫描/分析、复核建议采用、二次筛查与组内重分类 |
| `view_models` | 纯数据投影、复核锚点、待删本轮救回列表、缓存统计 |
| `photo_widgets`、`thumbnail_loader`、`review_viewer` | 独立大图窗口、缩略图加载和文件配对预览 |
| `scanner`、`analysis`、`grouping`、`screening` | 扫描、特征缓存、相似构图及候选 |
| `quality`、`motion_quality` | 清晰度、曝光和方向性模糊测量 |
| `operations`、`matching`、`protection_watch` | 文件配对、保护校验、移动与复制日志 |
| `collections` | 图集成员、占用、自动选图和导出 |
| `preferences`、`embeddings`、`auto_learning` | 反馈、小模型与后台验证 |
| `xmp_style`、`photoshop_renderer`、`colour_match` | XMP 参考渲染与色调匹配 |
| `config`、`store`、`portability` | 本机数据、SQLite 和图库定位 |

应用名称与图标配置位于 `branding.py`。发行版始终使用实际 `Boyo.exe` 旁的 `local`，不读取外部运行时目录变量；源码开发默认使用 `source` 同级的 `local`，仅开发和隔离测试可通过 `BOYO_LOCAL` 另行指定。

## 测试

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\运行检查.ps1
```

脚本将临时目录设为 `local/tmp`，运行 `unittest` 全集。测试涵盖保护关系、移动与恢复、图集去重、习惯学习、图库定位及界面交互；测试照片在临时目录创建。

XMP 自动化测试使用替代渲染器检查参数传递、源文件保护和导出校验；Adobe 渲染效果由单独的集成验证覆盖。

## 只读扫描与分析

```powershell
..\local\environment\Scripts\python.exe .\launcher.py --workspace 'E:\照片工作区' --scan 'E:\照片工作区\一次旅行'
```

加 `--analyze` 可在扫描后分析。扫描与分析读取照片，将结果和工作区设置写入 `local`。文件移动通过桌面界面执行。

## 依赖和打包

`requirements.txt` 是基础依赖的兼容范围，不是发行锁。Windows x64 / CPython 3.11 的基础和视觉依赖分别在 `requirements-lock.txt`、`requirements-learning.txt`；打包工具单列在 `requirements-build.txt`。三份清单只接受 wheel，固定版本并校验 SHA-256。CPU 版 PyTorch 和 torchvision 使用官方 CPU 源的具体 wheel 链接，不从混合索引挑包。修改依赖后先在干净环境重装并运行测试，再更新锁；不要为通过安装而关闭哈希校验。

`pyproject.toml` 定义基础 Python 包及图标、Adobe 脚本资源。运行 `安装环境.ps1` 使用现有 64 位 CPython 3.11 建立标准 venv，并安装锁定依赖和模型。已可用的旧开发环境可以继续使用。虚拟环境不是便携程序；移动源码目录时在新位置重新安装依赖，不复制或修补原 Python。普通用户仅需要独立便携包。

在源码目录安装打包依赖并构建Windows便携版。

```powershell
..\local\environment\Scripts\python.exe -m pip install -r requirements-build.txt --target ..\local\tmp\build-tools
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

`Boyo.spec` 将启动模块集中存放，构建产物位于 `local/tmp/package-output/Boyo`。构建只生成待验证的独立程序包，不把另一套程序部署到源码父级，也不替换用户的便携版。后台学习与主程序使用同一个入口和运行时配置。

构建后先用 `(Get-Item ..\local\tmp\package-output\Boyo\Boyo.exe).VersionInfo` 核对产品名和版本；再从空目录解压、启动、退出并重开。版本资源与数字签名不同：没有有效 Authenticode 签名时不能标为“已签名”。GitHub 工作流在 Windows 上安装锁定依赖并运行测试，不创建 Release。公开分发便携包前另检查 [二进制发行须知](BINARY_DISTRIBUTION.md)。

便携版包含构建目录内的 `Boyo.exe`、`app`，以及 `local/models/dinov2-small` 中的官方固定预训练权重和校验清单。禁止附带图库数据库、个人学习模型、用户设置和运行缓存。

## 源码结构

```text
src/boyo/          桌面界面与业务模块
tests/             自动化测试
docs/              技术与使用文档
launcher.py        启动入口与运行环境配置
```
