#!/usr/bin/env python3
"""edge_ink_test.py — 判断纸边是"叠压"还是"折缝"（断墨 vs 跨折）

用法：
  python3 edge_ink_test.py IMG.jpg 1190            # 检验 x≈1190 处的竖边
  python3 edge_ink_test.py IMG.jpg 1190 --half 14  # 两侧各取 14px
  python3 edge_ink_test.py IMG.jpg 1190 --crop out.png --y 1000 1200 --drop-red

判读口径：
  · 若该处墨被直线齐口切断、断口另一侧为干净纸面  → 两纸叠压（有笔画被压住，释文必缺字）
  · 若墨跨过该线而连续（同一笔两侧都浓、形态吻合）→ 同一张纸的折缝（折叠信/册页展开）
  · 若两侧都有大量墨但形态无关 → 只是相邻两列的墨在同一 y 上重叠，不能据此判定，需裁图人工看

输出：左右两侧有墨的行数、两侧同时有墨的 y 区段、以及（可选）裁图放大。
"""
import argparse

import numpy as np
from PIL import Image, ImageEnhance, ImageOps


def load(path, drop_red=False):
    im = ImageOps.exif_transpose(Image.open(path))
    if drop_red:
        rgb = np.array(im.convert("RGB")).astype(np.int32)
        red = (rgb[:, :, 0] > 110) & (rgb[:, :, 0] - rgb[:, :, 1] > 35) & (rgb[:, :, 0] - rgb[:, :, 2] > 35)
        rgb[red] = 255
        im = Image.fromarray(rgb.astype(np.uint8))
    if im.mode != "L":
        im = ImageOps.grayscale(im)
    return ImageOps.autocontrast(im, cutoff=1)


def groups(ys, tol=6):
    out = []
    if len(ys) == 0:
        return out
    s = p = ys[0]
    for y in ys[1:]:
        if y - p > tol:
            out.append((int(s), int(p)))
            s = y
        p = y
    out.append((int(s), int(p)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("x", type=int, help="纸边的 x 坐标")
    ap.add_argument("--half", type=int, default=14)
    ap.add_argument("--ink-thresh", type=int, default=110)
    ap.add_argument("--gap", type=int, default=0, help="(保留) 预留：两纸边间距")
    ap.add_argument("--crop", default="", help="另存裁图路径")
    ap.add_argument("--y", nargs=2, type=int, default=None, help="裁图 y 范围")
    ap.add_argument("--drop-red", action="store_true", help="先滤除骑缝朱印，只检验黑墨是否跨缝")
    args = ap.parse_args()

    gray = load(args.image, drop_red=args.drop_red)
    ink = np.array(gray) < args.ink_thresh
    x0 = max(0, args.x - args.half)
    x1 = args.x + args.gap
    left = ink[:, x0:args.x]
    right = ink[:, x1:x1 + args.half]
    lrows, rrows = left.any(axis=1), right.any(axis=1)
    both = lrows & rrows

    print(f"边 x={args.x}  左取 {x0}-{args.x}  右取 {x1}-{x1 + args.half}")
    print(f"左侧有墨行 {int(lrows.sum())}，右侧有墨行 {int(rrows.sum())}")
    segs = groups(np.where(both)[0])
    print(f"两侧同时有墨的 y 区段 {len(segs)} 段：")
    for a, b in segs:
        print(f"   y {a}–{b}  (长 {b - a + 1})")

    if args.crop:
        y0, y1 = (args.y if args.y else (0, gray.size[1]))
        c = gray.crop((max(0, args.x - 120), y0, min(gray.size[0], args.x + 140), y1))
        w, h = c.size
        s = min(8.0, 1200 / max(w, h))
        c = c.resize((max(1, int(w * s)), max(1, int(h * s))), Image.Resampling.LANCZOS)
        c = ImageEnhance.Contrast(c).enhance(1.2)
        c.save(args.crop)
        print("裁图", args.crop, c.size)

    print("\n人工判读：取上面最长的一段去看裁图——墨是被齐口切断（叠压），还是跨线连续（折缝）。")


if __name__ == "__main__":
    main()
