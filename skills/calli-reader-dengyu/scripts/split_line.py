#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""split_line.py — 把一行字（横披／长卷的一条）按墨量切成一字一段，供逐字核对与入库。

为什么不用等分：大草的字距从不均匀，两字常连成一笔，等分二十格只有一半落在字上
（2026-11-30「录余丛诗」就是这么卡住的）。这里改走**动态规划切分**：
把切点放在 x 方向的墨量低谷，同时约束每段宽度，使二十段各自咬住一个字。

用法：
  python3 split_line.py --image 条.jpg --chars 20 --rtl --out seg/
      --chars N        字数（已知释文就数得出来）
      --rtl            右起（横披、尺牍横写）；不给则左起
      --pad 6          每段左右多留的像素
      --min-ratio .55  最窄段＝均宽 × 该值
      --max-ratio 1.9  最宽段＝均宽 × 该值
      --thresh 110     判墨阈值（灰度）
      --mark           额外输出一张画了切线的整图

输出：seg/01.png … seg/NN.png（从起首字编号）＋ seg/_lines.png（划线图，--mark 时）

口径与注意：
- 切的依据是**墨量低谷**，不是字的重心；字与字若完全粘连（一笔到底），低谷不存在，
  脚本会把两字切在一段里——这时**宁可少切，不要硬切**，人工补一刀即可。
- 落在纸边的字（末字常常向右带出）会被 pad 拉宽，属正常。
"""
import argparse
import os

import numpy as np
from PIL import Image, ImageEnhance, ImageOps


def load_gray(path, drop_red=False):
    im = Image.open(path).convert("RGB")
    if drop_red:
        # 朱印：R 高而 G/B 低。混在图里会占掉一整段的墨量，先洗掉再切。
        a = np.array(im).astype(np.int32)
        red = (a[:, :, 0] > 110) & (a[:, :, 0] - a[:, :, 1] > 35) & (a[:, :, 0] - a[:, :, 2] > 35)
        a[red] = 255
        im = Image.fromarray(a.astype(np.uint8))
    g = im.convert("L")
    return g, np.array(g).astype(np.int32)


def profile_of(arr, thresh, smooth=5):
    ink = (arr < thresh).astype(np.float32)
    prof = ink.sum(axis=0)
    if smooth > 1:
        k = np.ones(smooth, np.float32) / smooth
        prof = np.convolve(prof, k, mode="same")
    return prof


def split_dp(prof, n, min_w, max_w):
    """把 [0,W] 切成 n 段，切点尽量落在墨量低谷；返回 n+1 个边界（含两端）。"""
    W = len(prof)
    cost = prof / (prof.max() + 1e-6)
    INF = 1e18
    # dp[k][x]：前 k 段刚好盖到 x
    dp = np.full((n + 1, W + 1), INF, dtype=np.float64)
    back = np.zeros((n + 1, W + 1), dtype=np.int32)
    dp[0][0] = 0.0
    for k in range(1, n + 1):
        for x in range(1, W + 1):
            lo = max(0, x - max_w)
            hi = x - min_w
            if hi < lo:
                continue
            xs = np.arange(lo, hi + 1)
            prev = dp[k - 1][xs]
            if not np.isfinite(prev).any():
                continue
            # 落点代价 = 该处墨量（越低越好） + 极小的宽度惩罚，避免全挤在窄段
            tot = prev + cost[x - 1] * 1.0
            j = int(np.argmin(tot))
            dp[k][x] = tot[j]
            back[k][x] = xs[j]
    if dp[n][W] >= INF:
        raise SystemExit("切分失败：字数与图宽不匹配，调 --min-ratio/--max-ratio 或 --chars")
    cuts = [W]
    x = W
    for k in range(n, 0, -1):
        x = int(back[k][x])
        cuts.append(x)
    cuts.reverse()
    return cuts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--chars", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--rtl", action="store_true", help="右起")
    ap.add_argument("--pad", type=int, default=6)
    ap.add_argument("--min-ratio", type=float, default=0.55)
    ap.add_argument("--max-ratio", type=float, default=1.9)
    ap.add_argument("--thresh", type=int, default=110)
    ap.add_argument("--mark", action="store_true")
    ap.add_argument("--cuts", default="", help="人工切点，逗号分隔的 x 值（含 0 与 W，共 N+1 个）；给了就不跑 DP")
    ap.add_argument("--drop-red", action="store_true", help="先滤掉朱印再切（印在纸上时几乎是必需的）")
    a = ap.parse_args()

    im, arr = load_gray(a.image, drop_red=a.drop_red)
    W, H = im.size
    prof = profile_of(arr, a.thresh)
    mean_w = W / a.chars
    if a.cuts.strip():
        cuts = [int(v) for v in a.cuts.replace(" ", "").split(",") if v != ""]
        if len(cuts) != a.chars + 1:
            raise SystemExit(f"--cuts 要给 {a.chars + 1} 个边界，收到 {len(cuts)} 个")
    else:
        cuts = split_dp(prof, a.chars, max(6, int(mean_w * a.min_ratio)), int(mean_w * a.max_ratio))
    widths = [cuts[i + 1] - cuts[i] for i in range(a.chars)]
    print(f"切点 {cuts}")
    print(f"段宽 {widths}  (均宽 {mean_w:.0f}，最窄 {min(widths)}，最宽 {max(widths)})")

    os.makedirs(a.out, exist_ok=True)
    # 起首在右 → 从右往左编号
    order = list(range(a.chars))
    if a.rtl:
        order = list(reversed(order))
    for idx, seg in enumerate(order, 1):
        x0, x1 = cuts[seg], cuts[seg + 1]
        box = (max(0, x0 - a.pad), 0, min(W, x1 + a.pad), H)
        im.crop(box).save(os.path.join(a.out, f"{idx:02d}.png"))

    if a.mark:
        vis = ImageOps.autocontrast(im, cutoff=1)
        vis = ImageEnhance.Contrast(vis).enhance(1.2).convert("RGB")
        px = vis.load()
        for c in cuts:
            cc = min(max(c, 0), W - 1)
            for y in range(H):
                px[cc, y] = (220, 40, 40)
        vis.save(os.path.join(a.out, "_lines.png"))
    print(f"已切 {a.chars} 段 → {a.out}")


if __name__ == "__main__":
    main()
