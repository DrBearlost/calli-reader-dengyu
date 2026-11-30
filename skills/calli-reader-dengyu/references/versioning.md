# 版本与同步

> 公开版说明：本仓**自身就是权威副本**。早先企业/私人部署里的"符号链接指向别处"那套路径已全部移除，
> 任何人 clone 下来改 `skills/calli-reader-dengyu/` 即生效。

## 版本

- 主干：`skills/calli-reader-dengyu/SKILL.md`（判据速查＋索引，< 8192 字符）
- 分册：`references/`（详解、反例、案例、台账）
- 脚本：`scripts/`（纯本地，无网络、无凭证）
- 版本号在 `SKILL.md` 的 `metadata.version`；改动记进 commit message

## 改动基线

一切改动**以远端 `origin/main` 为基线，只做增量叠加**。动手前：

```bash
git fetch && git status -sb
# 本地落后：
git stash -u && git merge --ff-only origin/main && git stash pop
```

冲突一律「上游优先、新增补位」：上游的新条目、新节不许删并不许换个说法重写，
今天的增量接在它后面（铁律编号、节号顺延让位）。

提交前自查 `git diff <上游>..HEAD --stat` 与被删行清单 ——
除失效路径与明确改写句之外，不该有上游内容消失。

## 体积硬线

| 文件 | 上限 | 为什么 |
|---|---|---|
| `SKILL.md` | 8192 字符 | 长会话里超阈值会被工具结果裁剪，主干必须能整份读进上下文 |
| `description`（frontmatter） | 单行 ≤500 字符 | 同上 |
| 任一 `references/*.md` | 400 行 | 超了按题拆册，并在主干留索引行 |

## 分册索引

新增内容一律进 `references/`，主干只加一行索引。判断要不要拆：**主干能不能在 3 秒内读完**。

## 不做什么

- 不在本仓放任何凭证、token、deploy key、私有端点。
- 不放作品编号、图床路径、客户/委托方私人信息（台账只记判据，见 `references/misreadings-ledger.md`）。
- 不放平台写库脚本：本仓只到"成品文本"为止，发布由使用方自己的工具负责。
