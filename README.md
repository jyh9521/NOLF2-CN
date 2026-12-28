# 《无人永生2：谍入险境》简体中文汉化

*No One Lives Forever 2: A Spy in H.A.R.M.'s Way*（NOLF2）的简体中文汉化，基于 [NOLF 2 Modernizer](https://github.com/haekb/nolf2-modernizer)。

2.0 重新校对了全部译文，文字显示部分全部重做。

## 当前状态

- **2.0.1**：当前版本，修复了 2.0 里敌人对话有时没有字幕的问题，在[发布页](https://github.com/jyh9521/NOLF2-CN/releases/tag/2.0.1)下载。2.0 已通关测试。
- **1.1**：旧方案的最后一个版本，见 [v1.1 发布页](https://github.com/jyh9521/NOLF2-CN/releases/tag/1.1)和[当时的文档](docs/history/v1.1/)。
- **支持的游戏**：已升级到 1.3 的游戏。启动器会检查 `Lithtech.exe`，版本不对会直接提示。
- **系统**：Windows 10 1903 或更高版本。

## 2.0 改了什么

| 项目 | 1.1 | 2.0 |
| --- | --- | --- |
| 中文文本 | 代理 DLL 在绘制时按英文原文查表替换，漏掉的仍是英文 | 直接写进字符串资源，游戏进程使用 UTF-8 |
| 文字绘制 | 黑体字形图集，字号固定 | 按屏幕的实际像素大小生成字形，由显卡绘制 |
| 字体 | 全部用黑体 | 按原版英文字体的风格配了四套开源字体，英文和数字仍是原版字体（手写体除外） |
| 图片文字 | 保留英文 | 按原有风格重绘成中文，另有高清版 |
| 译文 | 有少量漏译 | 全文校对，统一人名、武器和道具名称 |
| 分辨率 | 1280×720 窗口 | 按显示器的分辨率无边框运行 |
| 操作 | 2002 年的默认键位 | 改成现在常见的射击游戏键位 |
| 安装 | 覆盖游戏文件，用批处理启动 | 只新增文件，一个启动器 |

存档名、聊天和控制台支持输入中文。装不装[高清贴图包](https://nolfgirl.net/Unityhq/forums/files/file/194-no-one-lives-forever-2-upscaled-texture-pack/)都能用，启动器会自动识别。

## 使用

1. 把压缩包里的所有文件放进游戏根目录（和 `Lithtech.exe` 同级）。
2. 运行 `无人永生2.exe`。

不需要另外安装 Modernizer。详细说明、已知问题、高清贴图和作弊码见[玩家说明](RELEASE-zh.md)。

## 仓库结构

| 路径 | 说明 |
| --- | --- |
| `translations/` | 译文表、图片文字表、制作人员名单和格式说明 |
| `patches/modernizer.patch` | 对 Modernizer 的全部改动 |
| `src/` | 启动器 |
| `assets/Default.prf` | 默认键位和设置 |
| `assets/fonts/` | 四套游戏字体 |
| `assets/image-fonts/` | 重绘图片用的九套字体 |
| `tools/` | 构建脚本、REZ 封包工具、字符串表工具、图片重绘工具、字体生成工具 |
| `docs/` | [重建指南](docs/REBUILD.md)、[技术说明](docs/technical-zh.md)、1.1 的历史文档 |

## 许可

各部分许可不同，不是整体 MIT，详见 [LICENSING.md](LICENSING.md)。仓库不包含任何游戏本体文件。

感谢 Monolith Productions、[NOLF 2 Modernizer](https://github.com/haekb/nolf2-modernizer) 的作者 haekb、高清贴图包的作者 Madmaxgamer，以及[各套开源字体](licenses/THIRD-PARTY.txt)的作者。
