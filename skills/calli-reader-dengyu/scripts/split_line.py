#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""split_line.py — 把一行字（横披／长卷的一条）按墨量切成一字一段，供逐字核对、盲读与入库。

为什么不用等分：大草的字距从不均匀，两字常连成一笔，等分二十格只有一半落在字上
（2026-11-30「录余丛诗」就是这么卡住的）。这里走**牵丝剥离 + 动态规划切分**：
先把横向细牵丝从投影掩膜里临时剥掉，再把切点放在 x 方向的墨量低谷，同时约束每段宽度。

用法：
  python3 split_line.py --image 条.jpg --chars 20 --rtl --out seg/
      --chars N             字数（已知释文或点算字头数）
      --rtl                 右起（横披、尺牍横写）；不给则左起
      --pad 6               每段左右多留的像素
      --min-ratio .55       最窄段＝均宽 × 该值
      --max-ratio 1.9       最宽段＝均宽 × 该值
      --thresh 110          判墨阈值（灰度）
      --drop-red            滤掉朱印再切
      --invert              反白稿先反相再切
      --no-strip-ligatures  关闭投影前的细牵丝剥离
      --blind-crops         额外输出 blind/01.png…NN.png（保留 10% 入出锋引带、纸色遮罩邻字，防上下文脑补）
      --mark                额外输出一张画了切线的整图

输出：seg/01.png … seg/NN.png（从起首字编号）＋ seg/_lines.png（划线图，--mark 时）＋ seg/blind/*.png（--blind-crops 时）
"""
import argparse
import os

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageOps


def load_gray(path, drop_red=False, invert=False):
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    if drop_red:
        # 朱印：R 高而 G/B 低。混在图里会占掉一整段的墨量，先洗掉再切。
        a = np.array(im).astype(np.int32)
        red = (a[:, :, 0] > 110) & (a[:, :, 0] - a[:, :, 1] > 35) & (a[:, :, 0] - a[:, :, 2] > 35)
        a[red] = 255
        im = Image.fromarray(a.astype(np.uint8))
    g = im.convert("L")
    if invert:
        g = ImageOps.invert(g)
    return g, np.array(g).astype(np.int32)


def strip_horizontal_ligatures(ink):
    """剥离横向细牵丝（仅用于投影找谷，不破坏输出原图）：
    逐列扫描纵向连续墨段；横穿字缝的游丝在每一列上的纵向厚度远小于主笔。
    将厚度 ≤ 中位纵向段长 28%（且 ≤ 6px）的细丝置零，让字间低谷重新显露。
    """
    h, w = ink.shape
    runs_all = []
    col_runs = [[] for _ in range(w)]
    for x in range(w):
        col = ink[:, x]
        if not col.any():
            continue
        padded = np.concatenate(([False], col, [False]))
        diff = np.diff(padded.astype(np.int8))
        starts = np.where(diff == 1)[0]
        ends = np.where(diff == -1)[0]
        for s, e in zip(starts, ends):
            ln = int(e - s)
            runs_all.append(ln)
            col_runs[x].append((int(s), int(e), ln))
    if not runs_all:
        return ink
    med = float(np.median(runs_all))
    if med < 5.0:
        return ink
    cutoff = min(6, max(2, int(round(med * 0.28))))
    cleaned = ink.copy()
    for x in range(w):
        # 仅当该列总墨量本就偏少（疑似字缝游丝列）时剥离细丝，避免误伤字心短横
        if len(col_runs[x]) <= 2 and sum(r[2] for r in col_runs[x]) <= cutoff * 2:
            for s, e, ln in col_runs[x]:
                if ln <= cutoff:
                    cleaned[s:e, x] = False
    return cleaned


def profile_of(arr, thresh, smooth=5, strip_ligatures=True):
    ink = arr < thresh
    if strip_ligatures:
        ink = strip_horizontal_ligatures(ink)
    prof = ink.astype(np.float32).sum(axis=0)
    if smooth > 1:
        k = np.ones(smooth, np.float32) / smooth
        prof = np.convolve(prof, k, mode="same")
    return prof


def split_dp(prof, n, min_w, max_w):
    """把 [0,W] 切成 n 段，切点尽量落在墨量低谷；返回 n+1 个边界（含两端）。"""
    W = len(prof)
    cost = prof / (prof.max() + 1e-6)
    INF = 1e18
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


def save_blind_crop(arr, x0, x1, thresh, collar_ratio, out_path):
    """单字遮罩盲读图：保留本字外框 + 10% 入出锋引带，其余邻字区用纸底中位灰度遮盖。"""
    H, W = arr.shape
    seg_w = max(4, x1 - x0)
    collar = max(3, int(round(seg_w * collar_ratio)))
    outer = max(collar + 8, int(round(seg_w * 0.30)))
    cx0, cx1 = max(0, x0 - outer), min(W, x1 + outer)
    kx0, kx1 = max(0, x0 - collar), min(W, x1 + collar)

    paper_vals = arr[arr >= thresh]
    paper_med = int(np.median(paper_vals)) if paper_vals.size else 238

    patch = np.full((H, cx1 - cx0), paper_med, dtype=np.uint8)
    patch[:, (kx0 - cx0) : (kx1 - cx0)] = np.clip(arr[:, kx0:kx1], 0, 255).astype(np.uint8)
    im_b = Image.fromarray(patch, mode="L")
    im_b = ImageOps.autocontrast(im_b, cutoff=1)
    # 标出本字主框上下刻度（不压墨迹），方便区分主笔与 10% 引带区
    rgb = im_b.convert("RGB")
    dr = ImageDraw.Draw(rgb)
    bx0, bx1 = x0 - cx0, x1 - cx0
    for bx in (bx0, bx1):
        if 0 <= bx < rgb.width:
            dr.line((bx, 0, bx, min(8, H - 1)), fill=(180, 120, 80), width=1)
            dr.line((bx, max(0, H - 9), bx, H - 1), fill=(180, 120, 80), width=1)
    rgb.save(out_path)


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
    ap.add_argument("--invert", action="store_true", help="反白稿（浅字压深底）先反相再切")
    ap.add_argument("--no-strip-ligatures", action="store_true", help="关闭投影找谷前的横向细牵丝剥离")
    ap.add_argument("--blind-crops", action="store_true", help="额外输出 blind/01.png…NN.png 遮罩盲读图（防整句脑补）")
    ap.add_argument("--collar", type=float, default=0.10, help="盲读图保留入出锋引带比例，默认 0.10")
    a = ap.parse_args()

    im, arr = load_gray(a.image, drop_red=a.drop_red, invert=a.invert)
    W, H = im.size
    prof = profile_of(arr, a.thresh, strip_ligatures=not a.no_strip_ligatures)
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
    blind_dir = os.path.join(a.out, "blind")
    if a.blind_crops:
        os.makedirs(blind_dir, exist_ok=True)

    order = list(range(a.chars))
    if a.rtl:
        order = list(reversed(order))
    for idx, seg in enumerate(order, 1):
        x0, x1 = cuts[seg], cuts[seg + 1]
        box = (max(0, x0 - a.pad), 0, min(W, x1 + a.pad), H)
        im.crop(box).save(os.path.join(a.out, f"{idx:02d}.png"))
        if a.blind_crops:
            save_blind_crop(arr, x0, x1, a.thresh, a.collar, os.path.join(blind_dir, f"{idx:02d}.png"))

    if a.mark:
        vis = ImageOps.autocontrast(im, cutoff=1)
        vis = ImageEnhance.Contrast(vis).enhance(1.2).convert("RGB")
        px = vis.load()
        for c in cuts:
            cc = min(max(c, 0), W - 1)
            for y in range(H):
                px[cc, y] = (220, 40, 40)
        vis.save(os.path.join(a.out, "_lines.png"))
    msg = f"已切 {a.chars} 段 → {a.out}"
    if a.blind_crops:
        msg += f"（含遮罩盲读图 {blind_dir}）"
    print(msg)


if __name__ == "__main__":
    main()
