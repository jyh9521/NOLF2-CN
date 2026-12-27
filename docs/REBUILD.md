# 重建指南

## 准备

| 项目 | 说明 |
| --- | --- |
| Visual Studio Build Tools | 勾选“使用 C++ 的桌面开发”和 MFC，默认使用 v143 工具集 |
| Python 3 | 需要 `pip install numpy opencv-python pillow fonttools` |
| Modernizer 2 Beta 2c 的 `MODERNIZER.REZ` | 提供 `CRES.DLL` 和 `SRES.DLL` |
| 游戏文件夹 | 已升级到 1.3 的游戏 |
| [高清贴图包](https://nolfgirl.net/Unityhq/forums/files/file/194-no-one-lives-forever-2-upscaled-texture-pack/) | 可选。没有它就不会生成 `NOLF2_CN_HD.REZ`，标准版图片的效果也会差一些 |
| `lama_fp32.onnx` | 补全图片底图的 LaMa 模型，约 208 MB，在 Hugging Face 上的 `Carve/LaMa-ONNX`，Apache-2.0 许可。放到 `build\models` 里，或者用 `--model` 指定位置 |

贴图包、模型和其他游戏文件都不放进仓库。

## 步骤

1. 获取 Modernizer 源码并打补丁。补丁以 commit `76cc9cd` 为基线，换成别的版本可能会冲突。

   ```powershell
   git clone https://github.com/haekb/nolf2-modernizer.git
   cd nolf2-modernizer
   git checkout 76cc9cd
   git apply <本仓库>\patches\modernizer.patch
   ```

2. 构建：

   ```powershell
   python tools\build.py --modernizer <源码文件夹> --release <MODERNIZER.REZ> --game "C:\Games\No One Lives Forever 2" --pack <贴图包文件夹>
   ```

   结果在 `dist` 里，复制到游戏根目录就能用；高清版图片单独放在 `dist-hd` 里，是可选的。加上 `--install` 会直接复制过去；只改了译文时加 `--skip-client` 可以跳过编译。重绘图片的时间最长，结果存在 `build/images`，图片文字表、字体和工具没变时不会重做。

## 修改译文

编辑 `translations/NOLF2_en_zh.tsv` 后重新构建，点唱机的曲名在 `translations/JUKEBOX.TXT` 里，片头和片尾名单在 `intro.txt` 和 `credits.txt` 里。格式见 [translations/README.md](../translations/README.md)。

图片里的文字在 `translations/images.txt` 里。只想看某一张的效果时，单独运行图片工具，`--only` 后面写文件名的一部分：

```powershell
python tools\images.py --game "C:\Games\No One Lives Forever 2" --pack <贴图包文件夹> --hd --only SUNI019 --output build\test
```

如果用到了字体里没有的字，需要重新生成字体。先下载 `NotoSansSC-VF.ttf`、`NotoSerifSC-VF.ttf` 和 `LXGWWenKai-Medium.ttf`，放在同一个文件夹里：

```powershell
python tools\build_fonts.py <上游字体文件夹> assets\fonts
```

图片用的字体只包含 `images.txt` 里出现过的字，加了新字就要重新生成。需要的上游字体见 [assets/image-fonts/README.md](../assets/image-fonts/README.md)：

```powershell
python tools\build_fonts.py <上游字体文件夹> assets\image-fonts --images
```

## 修改游戏代码

在打过补丁的源码里修改，然后重新导出：

```powershell
git add -N .
git diff --binary --output=<本仓库>\patches\modernizer.patch
```

导出前确认源码文件夹里没有多余的新文件，编译结果 `Game/built` 不要加进去。
