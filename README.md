<p align="center">
  <img src="src/boyo/assets/boyo.svg" width="88" height="88" alt="Boyo 图标">
</p>

# Boyo

Windows 本地筛片工具。拍完一批照片后，用 Boyo 找出构图相近的照片和废片，再从中挑选需要保留的素材。也可以整理 RAW 文件和生成图集。

## 下载

在 Releases 中下载 `Boyo-v0.8.7-Windows-x64-portable.zip`，解压后双击 `Boyo.exe`。便携版自带依赖和 DINOv2 Small 权重，不需要另外安装 Python。

第一次打开时先阅读图库选择提示，点击“选择图库”后选中图库根目录。以后会直接打开上次的图库。数据库、缓存和学习记录都在程序目录的 `local` 中，不会在图库里生成数据库或定位文件。

换图库在设置里操作。如果原图库换了盘符或目录，选择“重新定位原图库”即可继续使用原来的记录。更新程序前先关闭 Boyo，替换 `Boyo.exe` 和 `app`，保留 `local`。

## 图库目录

Boyo 将图库里的一级文件夹视为一个拍摄组。下面是一个完整的例子，JPG 也可以直接放在拍摄组根目录。

```text
摄影/
  一次旅行/
    jpg/
    raw/
    精选/
      jpg/
      raw/
    成片/
```

精选 JPG 可以手动复制到 `精选/jpg`，筛片时会保护精选、对应原片及成片。重命名过的成片可手动关联原片。

## 筛片

选择一个拍摄组，点击“扫描并分析”。相似复核按构图分组，废片筛查列出疑似虚焦、拖影、曝光异常等照片。分析结果会缓存下来，之后只需处理新增或改动的文件。

双击缩略图可以放大，按 **K** 保留、**D** 标记待删、**U** 或 **Ctrl+Z** 撤销。需要再筛一轮时，从“更多”里选择高强度二次筛查。

标记待删不会移动文件。复核后点击“执行删除”，JPG 会移入图库的 `已删除备份`，匹配的 RAW 和 XMP 移到拍摄组下的 `deleteraw`。配对不明确或发生冲突的文件会暂缓处理。可在操作记录里恢复；备份仍占磁盘空间。

日常筛片的留删结果会用于学习个人偏好，通过验证后参与后续筛查。

## 文件整理与图集

- **文件工具**：补齐精选 JPG 对应的 RAW，整理没有对应 JPG 的孤立 RAW/XMP。
- **自动图集**：从成片和普通 JPG 中选图，调整顺序、锁定或替换部分照片，默认约 9 张。
- **一键修图**：参考封面的色调和 XMP。渲染 RAW 需本机安装 Photoshop / Camera Raw；找不到唯一对应的 RAW 时使用 JPG 匹配。图集和修图结果均导出副本到拍摄组的 `图集`。

## 从源码运行

需要 Windows x64、Python 3.11。在源码目录打开 PowerShell：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\安装环境.ps1
```

安装结束后双击 `启动Boyo.cmd`。首次安装需要联网下载依赖和模型，环境位于源码目录同级的 `local`。

[开发与打包](docs/DEVELOPMENT.md) · [算法](docs/ALGORITHM.md) · [图库备份](docs/MIGRATION.md)

[MIT License](LICENSE) · [第三方组件](THIRD_PARTY.md) · [二进制发行说明](docs/BINARY_DISTRIBUTION.md)
