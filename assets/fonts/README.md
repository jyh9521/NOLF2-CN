# 游戏字体

由 `tools/build_fonts.py` 从上游字体生成：固定字重，只保留 GB 2312、译文用字和拉丁字符，并改名。

每个字体对应一个原版字体。英文和数字仍用原版字体显示，中文用同名加 `_SC` 的字体。`BETHHAND_SC.TTF` 例外，英文和数字也用它显示。

| 文件 | 内部名称 | 对应的原版字体 | 来源 | 版权声明 |
| --- | --- | --- | --- | --- |
| `SQR721KN_SC.TTF` | NOLF2 CN Sans Black | `SQR721KN.TTF` | [Noto Sans SC](https://github.com/notofonts/noto-cjk) | © 2014-2021 Adobe，保留字体名称 “Source” |
| `EXPON_SC.TTF` | NOLF2 CN Serif Black | `EXPON.TTF` | [Noto Serif SC](https://github.com/notofonts/noto-cjk) | © 2017-2024 Adobe |
| `TYPIST_SC.TTF` | NOLF2 CN Serif | `TYPIST.TTF` | Noto Serif SC | 同上 |
| `BETHHAND_SC.TTF` | NOLF2 CN Hand | `BETHHAND.TTF` | [霞鹜文楷](https://github.com/lxgw/LxgwWenKai) | © 2021-2026 LXGW，保留字体名称 “霞鹜”“落霞孤鹜”“LXGW”等；基于 Klee，© 2020 The Klee Project Authors |

全部采用 SIL Open Font License 1.1，全文见 [licenses/OFL.txt](../../licenses/OFL.txt)。
