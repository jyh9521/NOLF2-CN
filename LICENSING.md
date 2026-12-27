# 许可说明

本仓库中的文件**并非采用单一许可**。项目同时包含自研代码、上游源码的衍生补丁、开源字体以及从游戏导出的原文，下面逐层说明。

> [!IMPORTANT]
> 在复制、fork 或再分发本仓库内容之前，请先完整阅读本页。

## 许可一览

| 部分 | 许可 | 能否自由使用 |
| --- | --- | --- |
| `src/`、`tools/`、构建脚本 | **MIT**（见 [`LICENSE`](LICENSE)） | 可以 |
| `patches/modernizer.patch` | **NOLF 2 Tools EULA**（见下文） | **不可以**，受限 |
| `assets/fonts/`、`assets/image-fonts/` 里的字体 | **SIL OFL 1.1**（见 [`licenses/OFL.txt`](licenses/OFL.txt)） | 可以，但需遵守条件 |
| `translations/NOLF2_en_zh.tsv` 的 `english` 列、`images.txt` 里的原文 | 游戏原文，版权归原权利人所有 | **不可以** |
| `translations/NOLF2_en_zh.tsv` 的 `chinese` 列、`images.txt` 里的译文 | 本项目译作 | 见下文 |
| `docs/` | 本项目文档 | 可以 |

## 1. 本项目自研代码 —— MIT

包括：

- `src/launcher.cpp` / `.rc`、`src/engine/lithtech.manifest`：启动器和引擎清单
- `tools/`：构建脚本、REZ / CRES 工具、图片重绘工具和字体生成脚本

这些代码均从零编写，不含上游源码，采用 **MIT** 许可。使用、修改和再分发只需保留版权声明。

## 2. `patches/` —— 受 NOLF 2 Tools EULA 约束

这是最需要注意的一层。

[nolf2-modernizer](https://github.com/haekb/nolf2-modernizer) 的 readme 明确写着：

> This code is still bound to the original EULA found in the NOLF 2 Tools (VERSION 1.0).

也就是说，上游**并非** OSI 意义上的开源项目，而是受《无人永生2》官方工具包的 EULA 约束。`patches/modernizer.patch`（包括补丁里新增的文件）是那份源码的**衍生作品**，因此：

- 它们**不能**被重新授权为 MIT、GPL 或任何自由许可 —— 本项目没有这项权利；
- 使用、修改、再分发它们，必须遵守原始 EULA 的条款；
- EULA 只允许免费分发由它产生的修改版本；
- 该 EULA 全文见 Modernizer 源码包里的 `EULA.htm`。

**仓库里只放 patch、不放上游源码，一部分原因正是如此**：上游代码应由使用者自行从上游获取，并在上游条款下使用。

好消息是，上游作者 haekb 在 readme 中**专门写了一节 Localization**，说明并鼓励社区制作本地化补丁。本项目正是沿这条路径实现的。

## 3. 字体 —— SIL Open Font License 1.1

`assets/fonts/` 里的四个字体由 Noto Sans SC、Noto Serif SC 和霞鹜文楷修改而来，来源和版权声明见 [assets/fonts/README.md](assets/fonts/README.md)。

`assets/image-fonts/` 里的十套字体见 [assets/image-fonts/README.md](assets/image-fonts/README.md)。

- 许可全文见 [`licenses/OFL.txt`](licenses/OFL.txt)。
- 字体经过裁剪，属于衍生版本，所以改用了 `NOLF2 CN` 开头的名称，没有使用保留字体名称。
- OFL 允许再分发，但字体不能单独出售。

## 4. 译文 —— 两列两种性质

`translations/NOLF2_en_zh.tsv` 是四列表，其中两列性质完全不同：

- **`english` 列**：从游戏资源导出的**原文**，著作权属于原作者与发行方。收录于此仅为对照翻译之用，**不授予任何权利**。
- **`chinese` 列**：本项目的翻译作品。作为受版权保护作品的译作，它在法律上属于衍生作品 —— 本项目可以许可自己的劳动成果，但无法授予原作权利。实际使用中，欢迎在非商业的《无人永生2》本地化用途里使用和改进，注明来源即可。

## 5. 不在本仓库中的内容

**本仓库不含任何游戏本体文件。** 这里没有 REZ 封包、没有 `CRES.dll`、没有 `CSHELL.dll`，也没有任何贴图、音频或视频。所有游戏派生产物都必须由使用者在**自己的正版安装**上本地生成。

这不只是许可要求，也是本仓库的设计前提，详见 [`docs/REBUILD.md`](docs/REBUILD.md)。

高清纹理包同理 —— 它们属于第三方作品，请从 [nolfgirl.net](https://nolfgirl.net/Unityhq/forums/files/file/194-no-one-lives-forever-2-upscaled-texture-pack/) 自行下载。

## 简明速查

- 想用这里的**工具和代码** → MIT，放心用
- 想用 **`patches/`** → 请查阅 NOLF 2 Tools EULA，本项目无权另行授权
- 想用**字体** → SIL OFL 1.1，注意保留字体名称条款
- 想要**游戏文件** → 这里没有，以后也不会有

拿不准的话，欢迎开个 Issue 询问。
