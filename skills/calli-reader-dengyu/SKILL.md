---
name: calli-reader-dengyu
description: 释读行草／狂草书法墨迹，判断「这件临的是哪一本帖」：版式判读、异部同形按组读法（归并组＋《草诀百韵歌》＋合体符）、误读台账、锚字反查、双源复核；另判串写（纯视觉）、通临／节临／截临、和様草書与変体仮名，出中英日三语展签。用于发来书法照片问「写的什么／什么帖／谁的临本」，或要写展签、作品说明；未公开的件走确认闸（释读→确认卡→委托方原话放行才落正式文本）。
metadata:
  version: "2.0.0"
  date: "2026-11-30"
  repo: "https://github.com/DrBearlost/calli-reader-dengyu"
  license: "CC BY-NC-SA 4.0"
---

# 草书墨迹释读与定帖

目标：把一张草书照片变成 **可信释文 + 明确的出处（若为临帖）+ 未定项清单**。

核心洞见来自一次实战：三纸叠压的狂草，逐字硬抠六行全部读错，最后靠 4 个字串锚点反查，锁定为米芾《复官帖》的节临。**顺序错了，读得越多错得越多。**

## 先读哪一份

| 要做的事 | 打开 |
|---|---|
| 判型：自书／临帖／串写／印刷复制品／通临还是节临 | `references/judging-copy-vs-excerpt.md` ＋ `references/iron-rules.md` |
| 动手读一件东西（切图、判纸、一稿、归并、反查、复核） | `references/pipeline.md` |
| 写展签／解读报告／三语说明；未公开件的确认闸 | `references/delivery-formats.md`；闸门见 `references/mode-confirm-gate.md` |
| 读不准、总在同形字上翻车 | `references/yibu-tongxing.md`、`references/caozhue-baiyun-ge.md`、`references/calligraphy-confusables.md` |
| 查同类以前怎么判的 | `references/case-index.md`、`references/misreadings-ledger.md` |
| 用私人字形库比对 | `references/glyph-bank.md` |
| 任务收尾要不要回写、怎么推 | `references/rewrite-protocol.md`、`references/versioning.md` |

## 判据速查（一行版；推理与反例在 `references/iron-rules.md`）

1. **先判版式，再读字。** 版式没定，释文一定错。
2. **不逐字死抠，也不预设底本。** 先直读一稿；查不到出处，不能拿来否定直读结果。
3. **作者可问就问，问不到就双源为上限。** 整句先于单字：先拿到整句，再用字形验边界。（原表述「作者在场，作者就是 ground truth」只对作者本人经手的件成立 —— 条件分支见 `iron-rules.md` 第 3 条。）
4. **先找锚字再反查。** 罕见搭配＞常见字（专名、官文书语、日期组合）。
5. **两处独立来源核对**，一字不差才算定稿。
6. **分清「原帖字形」与「临者改写」。** 意临会放大、省笔、改章法。
7. **字形同构 ≠ 原件。** 定件另看款、印位（错位＝最硬反证）、纸墨层次、笔锋边缘。
8. **读不到七成只交报告**，不交半成品释文；置信度逐条标：确／较确／存疑／未识。
9. **先判书体语言，再认字。** 和様草書里大量「字」是変体仮名，按字义读必错。
10. **印刷复制品在定件前先判，只看墨色**：纯黑无层次＋米色喷点纸＋朱印被直边切断。
11. **一个字只决定「组」，不决定「字」。** 先定组 → 枚举候选 → 用词裁断 → 微差收尾。
12. **有一路根本没有释文：串写（纯视觉）。** 只出展签，不附释文、不写内容大意。
13. **未公开的件：释读 → 确认卡 → 委托方原话放行才落正式文本。** 没有「先建后补」。

## 尺牍三判据（2026-11 立，最常用，详版见 `references/judging-copy-vs-excerpt.md`）

- **先找套语**（芾再启／顿首／再拜／状上）；没有套语的件，硬抠不超过一刻钟。
- **通临看断行**：列的起结与释文分行一处不差＝通临；并两行为一列＝改写；列不齐＝截临。
- **意临放大件微差失效**，改向作者取「一句」，用整句配字形定界。
- **先判这一件该不该读**：串写、设计稿、印刷复制页、局部特写，四类各有转道（见 `references/judging-copy-vs-excerpt.md` 四、五两节）。

## 脚本

| 脚本 | 用途 |
|---|---|
| `scripts/validate_reading.py` | 交付前的机械校验：形态与读通率自洽、三语齐不齐、说明长度、占位符、照片长边；出确认卡。**不联网、不写远端。** |
| `scripts/split_line.py` | 列切分（大草列间互咬，自动投影切不准，手工定位列中心） |
| `scripts/slice_calligraphy.py` | 按列切片导出 |
| `scripts/edge_ink_test.py` | 墨色取样与边缘检测（判印刷复制品、判做旧） |
| `scripts/glyph_bank.py` | 私人字形库比对（组标签双打，见 `references/glyph-bank.md`） |

## 版本

本仓为公开版，权威副本就是仓库自身。改动只做增量叠加，冲突「上游优先、新增补位」；提交前自查 `git diff` 有无上游内容消失。全文见 `references/versioning.md`。
