#!/usr/bin/env python3
"""slice_calligraphy.py — 草书墨迹切图 / 找列界 / 纸边增强

为什么要手动给列中心：
  大草的列与列在 x 方向是互相咬合的（长撇长横会伸进邻列），
  所以"竖向墨量投影"找不出干净的列空白。投影只用来**提示**纸界和大致列距；
  真正切条要按列中心给坐标，一列一张竖图，逐列释读。

用法：
  # 1) 先看整幅 + 纸边增强图，量出纸界与各列中心
  python3 slice_calligraphy.py IMG.jpg OUT --tone

  # 2) 按列中心切条（一次给全，脚本按从右到左自动重编号为 row1..N）
  python3 slice_calligraphy.py IMG.jpg OUT --cols-at 1450,1280,1130,960,690,250 --row-width 130

  # 3) 只切某几列（给了 --y 会裁掉上下留白，字更大）
  python3 slice_calligraphy.py IMG.jpg OUT --cols-at 1450,1280 --row-width 150 --y 250 1250

  # 4) 按纸界先切纸，再按列中心切列
  python3 slice_calligraphy.py IMG.jpg OUT --sheets 470,1190 --cols-at 1210,1300 --row-width 150

输出：sheetK.png / rowN.png（N 从右往左递增，符合传统读序）/ tones.png
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps


def load(path):
    im = Image.open(path)
    if im.mode != "L":
        im = ImageOps.grayscale(im)
    return ImageOps.autocontrast(im, cutoff=1)


def ink_mask(gray, thresh=110):
    return np.array(gray) < thresh


def suggest_bands(ink, min_gap=6, gap_thresh=4, min_width=20):
    """投影找"墨团带"，仅用于提示纸界/大致列位，不能直接当列界用。"""
    prof = ink.sum(axis=0)
    gaps, run = [], None
    for x, v in enumerate(prof):
        if v < gap_thresh:
            run = x if run is None else run
        else:
            if run is not None and x - run >= min_gap:
                gaps.append((run, x))
            run = None
    if run is not None and len(prof) - run >= min_gap:
        gaps.append((run, len(prof)))
    bands, prev = [], 0
    for a, b in gaps:
        if a - prev >= min_width:
            bands.append((prev, a))
        prev = b
    if len(prof) - prev >= min_width:
        bands.append((prev, len(prof)))
    return gaps, bands


def clip_and_scale(gray, box, scale=None, contrast=1.35):
    c = gray.crop(box)
    w, h = c.size
    s = scale or min(4.0, 1400 / max(w, h))
    c = c.resize((int(w * s), int(h * s)), Image.LANCZOS)
    return ImageEnhance.Contrast(c).enhance(contrast)


def tone_map(gray, lo=140, hi=250):
    """把中间调拉满，露出纸的高差、叠压边、折痕。"""
    a = np.array(gray).astype(np.float32)
    b = np.clip((a - lo) / max(1, hi - lo) * 255, 0, 255).astype(np.uint8)
    t = Image.fromarray(b)
    t = ImageEnhance.Contrast(t).enhance(2.2)
    return t.filter(ImageFilter.UnsharpMask(radius=3, percent=120))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("outdir")
    ap.add_argument("--cols-at", default="", help="列中心 x，逗号分隔（建议从右到左书写，脚本会自动重排）")
    ap.add_argument("--row-width", type=int, default=130, help="每列条带宽度 px，默认 130")
    ap.add_argument("--sheets", default="", help="纸界 x，逗号分隔，如 470,1190")
    ap.add_argument("--y", nargs=2, type=int, default=None, help="列条的 y 范围，用于裁掉上下留白")
    ap.add_argument("--tone", action="store_true", help="输出纸边增强图 tones.png")
    ap.add_argument("--ink-thresh", type=int, default=110)
    ap.add_argument("--scale", type=float, default=0, help="放大倍数，默认按尺寸自适应(≤4x)")
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)
    gray = load(args.image)
    W, H = gray.size
    ink = ink_mask(gray, args.ink_thresh)

    gaps, bands = suggest_bands(ink)
    print("投影空白段（提示纸界/列缝）:", gaps)
    print("墨带（提示列位，需人工核对）:", bands)

    if args.sheets:
        bounds = [int(v) for v in args.sheets.split(",") if v.strip()]
        edges = [0] + bounds + [W]
        for i in range(len(edges) - 1):
            p = os.path.join(args.outdir, f"sheet{i + 1}.png")
            clip_and_scale(gray, (edges[i], 0, edges[i + 1], H), scale=args.scale).save(p)
            print("sheet", i + 1, (edges[i], edges[i + 1]), p)

    if args.cols_at:
        centers = sorted({int(v) for v in args.cols_at.split(",") if v.strip()}, reverse=True)
        y0, y1 = args.y if args.y else (0, H)
        for i, cx in enumerate(centers, start=1):
            x0 = max(0, cx - args.row_width // 2)
            x1 = min(W, cx + args.row_width // 2)
            p = os.path.join(args.outdir, f"row{i}.png")
            clip_and_scale(gray, (x0, y0, x1, y1), scale=args.scale).save(p)
            print(f"row{i}  center={cx}  x={x0}-{x1}  {p}")
        print(f"\n共 {len(centers)} 列（row1 为最右列＝起首）。")
    elif not args.sheets and not args.tone:
        print("\n未给 --cols-at，只打印了投影提示。用 --cols-at 指定列中心后再切。", file=sys.stderr)

    if args.tone:
        p = os.path.join(args.outdir, "tones.png")
        tone_map(gray).save(p)
        print("tones", p)


if __name__ == "__main__":
    main()
