#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slice_calligraphy.py — 书法墨迹切图 / 找列界 / 纸边增强 / 枯湿双通道显影 / 单字遮罩盲读

为什么要手动给列中心：
  大草的列与列在 x 方向是互相咬合的（长撇长横会伸进邻列），
  所以"竖向墨量投影"找不出干净的列空白。投影只用来**提示**纸界和大致列距；
  真正切条要按列中心给坐标，一列一张竖图，逐列释读。

用法：
  # 1) 先看整幅 + 纸边增强图，量出纸界与各列中心
  python3 slice_calligraphy.py IMG.jpg OUT --tone

  # 2) 按列中心切条（一次给全，脚本按从右到左自动重编号为 row1..N）
  python3 slice_calligraphy.py IMG.jpg OUT --cols-at 1450,1280,1130,960,690,250 --row-width 130

  # 3) 开启枯湿双通道显影（并排输出 标准 / 浓墨骨线BONE / 枯笔弥合BRIDGE 三联图 rowN_dual.png）
  python3 slice_calligraphy.py IMG.jpg OUT --cols-at 1450,1280 --row-width 150 --dual --drop-red

  # 4) 疑难字单字遮罩盲读（保留 10% 入出锋引带，纸色遮盖邻字，防上下文脑补；可叠 --dual）
  python3 slice_calligraphy.py IMG.jpg OUT --blind-box 455,390,528,472 --blind-out OUT/blind_bo.png --dual

输出：sheetK.png / rowN.png / rowN_dual.png / blind_crop.png / tones.png
"""
import argparse
import os
import re
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps


def load(path, drop_red=False, invert=False):
    im = ImageOps.exif_transpose(Image.open(path))
    if drop_red:
        rgb = np.array(im.convert("RGB")).astype(np.int32)
        red = (rgb[:, :, 0] > 110) & (rgb[:, :, 0] - rgb[:, :, 1] > 35) & (rgb[:, :, 0] - rgb[:, :, 2] > 35)
        rgb[red] = 255
        im = Image.fromarray(rgb.astype(np.uint8))
    if im.mode != "L":
        im = ImageOps.grayscale(im)
    if invert:
        im = ImageOps.invert(im)
    return ImageOps.autocontrast(im, cutoff=1)


def parse_box(s):
    nums = [int(x) for x in re.split(r"[\s,]+", s.strip()) if x]
    if len(nums) != 4:
        raise SystemExit(f"--blind-box 需要 4 个整数 x0,y0,x1,y1，收到: {s!r}")
    return tuple(nums)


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


def scale_factor(w, h, scale=0):
    return scale if scale and scale > 0 else min(4.0, 1400 / max(1, max(w, h)))


def clip_and_scale(gray, box, scale=None, contrast=1.35):
    c = gray.crop(box)
    w, h = c.size
    s = scale_factor(w, h, scale or 0)
    c = c.resize((max(1, int(w * s)), max(1, int(h * s))), Image.Resampling.LANCZOS)
    return ImageEnhance.Contrast(c).enhance(contrast)


def bone_channel(crop_gray):
    """浓墨骨线通道（专克宿墨/涨墨团）：
    将暗部 [0, 155] 做 γ=0.45 拉伸并叠局部高通锐化，把糊成一团的浓墨内部笔锋叠压脊线显影出来。
    """
    a = np.array(crop_gray).astype(np.float32)
    # 将暗部拉开，纸底推白
    norm = np.clip(a / 165.0, 0.0, 1.0)
    stretched = (np.power(norm, 0.45) * 255.0).astype(np.uint8)
    im = Image.fromarray(stretched, mode="L")
    im = im.filter(ImageFilter.UnsharpMask(radius=2, percent=220, threshold=2))
    return ImageEnhance.Contrast(im).enhance(1.35)


def bridge_channel(crop_gray):
    """枯笔弥合通道（专克飞白散锋）：
    在原分辨率先做灰度闭运算（MinFilter 扩张暗笔 → MaxFilter 收回外沿），
    弥合因枯笔飞白裂成多股细丝的单笔，防止视觉上把一笔飞白误拆为两笔。
    """
    closed = crop_gray.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    # 与原图轻度融合保留主干层次
    a = np.array(crop_gray).astype(np.float32)
    b = np.array(closed).astype(np.float32)
    merged = np.clip(0.35 * a + 0.65 * b, 0, 255).astype(np.uint8)
    return ImageEnhance.Contrast(Image.fromarray(merged, mode="L")).enhance(1.35)


def render_dual_panel(gray, box, scale=0):
    """生成 RAW | BONE(浓墨骨线) | BRIDGE(枯笔弥合) 三联同步对照图。"""
    raw_crop = gray.crop(box)
    w, h = raw_crop.size
    s = scale_factor(w, h, scale)
    target = (max(1, int(w * s)), max(1, int(h * s)))

    p_raw = ImageEnhance.Contrast(raw_crop.resize(target, Image.Resampling.LANCZOS)).enhance(1.35)
    p_bone = bone_channel(raw_crop).resize(target, Image.Resampling.LANCZOS)
    p_bridge = bridge_channel(raw_crop).resize(target, Image.Resampling.LANCZOS)

    tw, th = target
    gap = 8
    header = 24
    canvas = Image.new("RGB", (tw * 3 + gap * 2, th + header), (242, 240, 234))
    dr = ImageDraw.Draw(canvas)
    panels = [
        (0, "RAW", p_raw),
        (tw + gap, "BONE (wet-ink ridge)", p_bone),
        ((tw + gap) * 2, "BRIDGE (dry-brush close)", p_bridge),
    ]
    for x, title, pim in panels:
        canvas.paste(pim.convert("RGB"), (x, header))
        dr.text((x + 4, 5), title, fill=(40, 40, 40))
    return canvas


def make_blind_patch(gray, box, thresh=110, collar_ratio=0.10):
    """构造单字遮罩盲读灰度图：保留 box + 10% 入出锋引带，外围邻字一律替换为纸底中位灰度。"""
    W, H = gray.size
    x0, y0, x1, y1 = box
    x0, x1 = max(0, min(x0, x1)), min(W, max(x0, x1))
    y0, y1 = max(0, min(y0, y1)), min(H, max(y0, y1))
    bw, bh = max(4, x1 - x0), max(4, y1 - y0)
    cx_pad = max(3, int(round(bw * collar_ratio)))
    cy_pad = max(3, int(round(bh * collar_ratio)))
    ox_pad = max(cx_pad + 10, int(round(bw * 0.32)))
    oy_pad = max(cy_pad + 10, int(round(bh * 0.32)))

    wx0, wy0 = max(0, x0 - ox_pad), max(0, y0 - oy_pad)
    wx1, wy1 = min(W, x1 + ox_pad), min(H, y1 + oy_pad)
    kx0, ky0 = max(0, x0 - cx_pad), max(0, y0 - cy_pad)
    kx1, ky1 = min(W, x1 + cx_pad), min(H, y1 + cy_pad)

    arr = np.array(gray)
    paper_vals = arr[arr >= thresh]
    paper_med = int(np.median(paper_vals)) if paper_vals.size else 238

    patch = np.full((wy1 - wy0, wx1 - wx0), paper_med, dtype=np.uint8)
    patch[(ky0 - wy0) : (ky1 - wy0), (kx0 - wx0) : (kx1 - wx0)] = arr[ky0:ky1, kx0:kx1]
    return Image.fromarray(patch, mode="L"), (x0 - wx0, y0 - wy0, x1 - wx0, y1 - wy0)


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
    ap.add_argument("--dual", action="store_true", help="额外输出枯湿双通道显影三联图（RAW / BONE浓墨骨线 / BRIDGE枯笔弥合）")
    ap.add_argument("--blind-box", default="", help="单字遮罩盲读外框 x0,y0,x1,y1（保留 10%% 引带、纸色遮盖邻字，防整句脑补）")
    ap.add_argument("--blind-out", default="", help="盲读图输出路径（默认 <outdir>/blind_crop.png）")
    ap.add_argument("--collar", type=float, default=0.10, help="盲读图保留入出锋引带比例，默认 0.10")
    ap.add_argument("--drop-red", action="store_true", help="先滤除朱印，防止红印干扰列投影")
    ap.add_argument("--invert", action="store_true", help="反白稿（浅字压深底）先反相再切")
    ap.add_argument("--ink-thresh", type=int, default=110)
    ap.add_argument("--scale", type=float, default=0, help="放大倍数，默认按尺寸自适应(≤4x)")
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)
    gray = load(args.image, drop_red=args.drop_red, invert=args.invert)
    W, H = gray.size
    ink = ink_mask(gray, args.ink_thresh)

    gaps, bands = suggest_bands(ink)
    print(f"图像尺寸（EXIF转正后）: {W}×{H}")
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
            msg = f"row{i}  center={cx}  x={x0}-{x1}  {p}"
            if args.dual:
                pd = os.path.join(args.outdir, f"row{i}_dual.png")
                render_dual_panel(gray, (x0, y0, x1, y1), scale=args.scale).save(pd)
                msg += f"  dual={pd}"
            print(msg)
        print(f"\n共 {len(centers)} 列（row1 为最右列＝起首）。")
    elif not args.sheets and not args.tone and not args.blind_box:
        print("\n未给 --cols-at，只打印了投影提示。用 --cols-at 指定列中心后再切。", file=sys.stderr)

    if args.blind_box:
        bx = parse_box(args.blind_box)
        blind_im, inner = make_blind_patch(gray, bx, thresh=args.ink_thresh, collar_ratio=args.collar)
        out_p = args.blind_out or os.path.join(args.outdir, "blind_crop.png")
        os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
        if args.dual:
            vis = render_dual_panel(blind_im, (0, 0, blind_im.width, blind_im.height), scale=args.scale or 3.0)
        else:
            s = scale_factor(blind_im.width, blind_im.height, args.scale or 3.0)
            vis = blind_im.resize(
                (max(1, int(blind_im.width * s)), max(1, int(blind_im.height * s))),
                Image.Resampling.LANCZOS,
            ).convert("RGB")
            dr = ImageDraw.Draw(vis)
            ix0, iy0, ix1, iy1 = [int(round(v * s)) for v in inner]
            # 四角短刻度提示本字核框（不画满框以免遮挡 10% 引带走向）
            tk = 8
            for cx, cy, dx, dy in [(ix0, iy0, 1, 1), (ix1, iy0, -1, 1), (ix0, iy1, 1, -1), (ix1, iy1, -1, -1)]:
                dr.line((cx, cy, cx + dx * tk, cy), fill=(185, 115, 75), width=1)
                dr.line((cx, cy, cx, cy + dy * tk), fill=(185, 115, 75), width=1)
        vis.save(out_p)
        print("blind", bx, out_p)

    if args.tone:
        p = os.path.join(args.outdir, "tones.png")
        tone_map(gray).save(p)
        print("tones", p)


if __name__ == "__main__":
    main()
