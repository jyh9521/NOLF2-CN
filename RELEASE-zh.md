# 玩家说明

适用于 2.0。1.1 的说明见 [docs/history/v1.1](docs/history/v1.1/README.md)。

## 安装

1. 准备已升级到 1.3 的游戏。
2. 解压 `NOLF2_CN_2.0.7z`，把里面的所有文件放进游戏根目录（和 `Lithtech.exe` 同级）。
3. 运行 `无人永生2.exe`。

启动器不改动任何原版文件，也不需要另外安装 Modernizer。第一次启动时，它会在 `NOLF2_CN` 里生成一份打过补丁的 `Lithtech.exe` 副本，以后都运行这份副本。游戏以显示器的分辨率无边框运行。

如果之前装过 1.0 或 1.1，请先还原成原版游戏，再安装 2.0。

### 卸载

删除 `无人永生2.exe`、`无人永生2中文版说明.txt`、`JServerInfo.txt` 和 `NOLF2_CN` 文件夹。存档在游戏根目录的 `Save` 里，不受影响。

## 设置

- **按键**：改键后在界面里返回即可保存，任何语言的系统都一样。
- **帧率**：“解锁帧率”关闭时（默认），按显示器的刷新率同步，例如 144 Hz 显示器上游戏内是 72 帧。
- **启动参数**：写在 `无人永生2.exe` 后面的参数会原样传给游戏，例如 `+ScreenWidth 1920 +ScreenHeight 1080`。

## 高清贴图

启动器会自动识别[高清贴图包](https://nolfgirl.net/Unityhq/forums/files/file/194-no-one-lives-forever-2-upscaled-texture-pack/)，不需要设置。把下面三个文件放进 `Custom\Mods\Modernizer` 文件夹，没有这个文件夹就新建一个：

- `Upscale.PART1.REZ`
- `Upscale.PART2.REZ`
- `Upscale.PART3.REZ`

三个文件齐全时才会加载。直接放在 `Custom` 里也能识别。

图片里的中文有两版。标准版在 `NOLF2_CN.REZ` 里，随汉化包安装。高清版 `NOLF2_CN_HD.REZ` 是单独的可选下载，只在使用贴图包时需要：下载 `NOLF2_CN_HD_2.0.7z`，解压到游戏根目录，它会和贴图包放在同一个文件夹里。没有它也能用贴图包，只是图片里的中文是标准清晰度。

## 已知问题

- **主菜单开场**：凯特走过主菜单的动画只在 16:9 或更窄的屏幕上播放，带鱼屏会直接显示菜单。
- **图片里的英文**：游戏标志、品牌标志、公式和原本就看不清的小字保留原样。

## 作弊码

单人游戏中按聊天键（默认 `T`），输入代码后回车。代码必须全小写。

| 代码 | 效果 |
| --- | --- |
| `mpgod` | 上帝模式 |
| `mphealth` | 生命全满 |
| `mparmor` | 护甲全满 |
| `mpammo` | 弹药全满 |
| `mpguns` | 获得所有武器 |
| `mpkfa` | 上帝模式 + 所有武器 |
| `mptears` | 所有武器 + 无限弹药 |
| `mpgear` | 获得所有道具装备 |
| `mpmods` | 现有武器的全部改装件 |
| `mpskillz` | 获得技能点 |
| `mppoltergeist` | 敌人看不见你，但仍能听见 |
| `mpclip` | 穿墙模式 |
| `mpteleport` | 回到本关起点 |
| `mpmaphole` | 直接通过当前场景 |
| `mpnextmission` | 直接通过当前任务 |
| `mpendgame` | 解锁全部章节 |
| `mpboyisuck` | 清除本关所有敌人 |
| `mpasscam` | 切换第三人称视角 |
| `mprosebud` | 召唤雪地摩托 |
| `mpbaddaboom` | 爆炸时尸体飞得更远 |
| `mppos` | 显示坐标 |
| `mptriggers` | 显示触发区域 |
| `mpbuild` | 显示版本信息 |
