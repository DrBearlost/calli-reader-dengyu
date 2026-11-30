#!/usr/bin/env python3
"""glyph_bank.py — 字形库：把「图片里的一个字」和「它的正字」配对存起来，供下次比对。

为什么需要：同一书写者的草法高度个人化。"这位作者怎么写'降/聞/靳'"比任何标准草书字典都准。
本库就是这类私人字形字典：裁片（64×64 二值）＋ 正字标签 ＋ 坐标出处。

用法：
  # 1) 建库：给一张图 + 已知释文，按列自动切字并登记
  python3 glyph_bank.py seed --image 图.jpg --bank ./assets \\
      --col 1450:150:准告降一官 --col 1280:150:今已一年 \\
      --col 1130:160:七月十三授告或聞 --col 960:150:以指揮日為始 \\
      --col 690:150:始則是五月初 --col 250:160:告到潤乃七月也 \\
      --source "case:复官帖·节临"

  # 2) 登记单个字（已知精确坐标）
  python3 glyph_bank.py add --image 图.jpg --bank ./assets --box 830,60,950,240 --char 覓 --source "case:杂抄"

  # 3) 比对：给一个待认字的框，返回库中最像的 K 个
  python3 glyph_bank.py match --image 图.jpg --bank ./assets --box 830,60,950,240 --top 8

  # 4) 总览 / 导出
  python3 glyph_bank.py list --bank ./assets
  python3 glyph_bank.py list --bank ./assets --char 鵝

索引文件：<bank>/index.tsv（char, glyph, source, box, added）
每个字形另存为 <bank>/glyphs/<char>/<hash>.png（64×64 归一化二值）
"""
import argparse
import csv
import hashlib
import os
import sys

import numpy as np
from PIL import Image, ImageOps

SIZE = 64
INDEX = "index.tsv"
HEADER = ["char", "glyph", "source", "box", "quality", "added"]


# ---------- 归一化 ----------
def load_gray(path):
    im = Image.open(path)
    if im.mode != "L":
        im = ImageOps.grayscale(im)
    return ImageOps.autocontrast(im, cutoff=1)


def norm_glyph(gray, box, thresh=110, band=1.0):
    """裁切 → 取墨迹外框 → 等比缩放到 SIZE×SIZE → 二值。

    band < 1 时，只用框的中央 band 比例来定**纵向**范围（避开邻列长撇长横带来的上下串行），
    横向仍取整框——大草里字与字在 x 上本就互咬，横向裁窄会把笔画切断。
    """
    arr = np.array(gray.crop(box)).astype(np.int32)
    ink = arr < thresh
    if not ink.any():
        raise ValueError("框内没有墨迹: %s" % (box,))
    if band < 1.0:
        w = ink.shape[1]
        m = int(w * (1 - band) / 2)
        core = ink[:, m:w - m] if w - 2 * m > 2 else ink
        if core.any():
            ys = np.where(core.any(axis=1))[0]
            ink = ink[ys.min():ys.max() + 1, :]
    ys, xs = np.where(ink)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    sub = Image.fromarray((ink[y0:y1, x0:x1] * 255).astype(np.uint8))
    w, h = sub.size
    sc = SIZE / max(w, h)
    sub = sub.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.LANCZOS)
    canvas = Image.new("L", (SIZE, SIZE), 0)
    canvas.paste(sub, ((SIZE - sub.size[0]) // 2, (SIZE - sub.size[1]) // 2))
    real_box = (box[0] + int(x0), box[1] + int(y0), box[0] + int(x1), box[1] + int(y1))
    return np.array(canvas) > 96, real_box


def vec(arr):
    v = arr.astype(np.float32).ravel()
    n = np.linalg.norm(v)
    return v / n if n else v


# ---------- 索引 ----------
def index_path(bank):
    return os.path.join(bank, INDEX)


def ensure_index(bank):
    os.makedirs(os.path.join(bank, "glyphs"), exist_ok=True)
    p = index_path(bank)
    if not os.path.exists(p):
        with open(p, "w", newline="", encoding="utf-8") as f:
            csv.writer(f, delimiter="\t").writerow(HEADER)


def rows(bank):
    p = index_path(bank)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def save_glyph(bank, char, arr, source, box, quality="exact"):
    d = os.path.join(bank, "glyphs", char)
    os.makedirs(d, exist_ok=True)
    h = hashlib.sha1(arr.tobytes() + source.encode("utf-8") + str(box).encode()).hexdigest()[:12]
    rel = os.path.join("glyphs", char, h + ".png")
    Image.fromarray((arr * 255).astype(np.uint8)).save(os.path.join(bank, rel))
    with open(index_path(bank), "a", newline="", encoding="utf-8") as f:
        csv.writer(f, delimiter="\t").writerow(
            [char, rel, source, "%d,%d,%d,%d" % tuple(box), quality, ""])
    return rel


def load_bank(bank):
    out = []
    for r in rows(bank):
        p = os.path.join(bank, r["glyph"])
        if not os.path.exists(p):
            continue
        arr = np.array(Image.open(p)) > 96
        out.append((r["char"], r["source"], vec(arr)))
    return out


# ---------- 列的自动切字 ----------
def split_column(gray, x0, x1, expect, thresh=110):
    """在 [x0,x1) 内按行墨量切出 expect 个字。

    做法：只看中央 60% 宽度（避开邻列伸进来的长撇），按行墨量找段，
    段数与 expect 不符时用"合并最小间隙 / 拆分最长段"校正到 expect。
    返回 (boxes, exact)：exact=False 表示是校正后的近似框，需要人工核。
    """
    xm0 = x0 + int((x1 - x0) * 0.2)
    xm1 = x1 - int((x1 - x0) * 0.2)
    a = np.array(gray.crop((xm0, 0, xm1, gray.size[1]))).astype(np.int32)
    ink = (a < thresh).sum(axis=1)
    on = ink > 0
    segs, s0 = [], None
    for y, v in enumerate(on):
        if v and s0 is None:
            s0 = y
        elif not v and s0 is not None:
            if y - s0 >= 6:
                segs.append([s0, y])
            s0 = None
    if s0 is not None and len(on) - s0 >= 6:
        segs.append([s0, len(on)])
    if not segs:
        h = gray.size[1]
        step = h / expect
        return [((x0, int(i * step), x1, int((i + 1) * step))) for i in range(expect)], False

    exact = len(segs) == expect
    # 多了：反复合并"上下间隙最小"的相邻两段
    while len(segs) > expect:
        gaps = [segs[i + 1][0] - segs[i][1] for i in range(len(segs) - 1)]
        i = int(np.argmin(gaps))
        segs[i:i + 2] = [[segs[i][0], segs[i + 1][1]]]
    # 少了：反复拆分"最高"的段
    while len(segs) < expect:
        i = int(np.argmax([b - a2 for a2, b in segs]))
        a2, b = segs[i]
        mid = (a2 + b) // 2
        segs[i:i + 1] = [[a2, mid], [mid, b]]
    return [((x0, int(a2), x1, int(b))) for a2, b in segs], exact


def cmd_seed(args):
    ensure_index(args.bank)
    gray = load_gray(args.image)
    n = 0
    for spec in args.col:
        parts = spec.split(":", 2)
        if len(parts) < 3:
            print("格式应为 列中心:列宽:释文 ——", spec, file=sys.stderr)
            continue
        cx, w, text = int(parts[0]), int(parts[1] or 150), parts[2]
        w = max(40, int(w * args.width_factor))
        if not text:
            print("跳过（无释文）:", spec, file=sys.stderr)
            continue
        x0, x1 = max(0, cx - w // 2), min(gray.size[0], cx + w // 2)
        boxes, exact = split_column(gray, x0, x1, len(text))
        flag = "精确" if exact else "等分待校"
        print(f"列 x={x0}-{x1} 释文「{text}」{len(text)}字 切分:{flag}")
        for ch, box in zip(text, boxes):
            try:
                arr, rb = norm_glyph(gray, box, args.thresh, band=0.55)
            except ValueError:
                continue
            save_glyph(args.bank, ch, arr, args.source, rb,
                       "exact" if exact else "est")
            n += 1
    print(f"入库 {n} 个字形 → {args.bank}")


def cmd_add(args):
    ensure_index(args.bank)
    gray = load_gray(args.image)
    arr, rb = norm_glyph(gray, tuple(args.box), args.thresh)
    rel = save_glyph(args.bank, args.char, arr, args.source, rb, args.quality)
    print("已登记", args.char, "→", rel, "实际外框", rb)


def cmd_match(args):
    bank = load_bank(args.bank)
    if not bank:
        print("库是空的，先 seed/add", file=sys.stderr)
        return
    gray = load_gray(args.image)
    arr, rb = norm_glyph(gray, tuple(args.box), args.thresh)
    v = vec(arr)
    scored = sorted(((float(np.dot(v, bv)), ch, src) for ch, src, bv in bank), reverse=True)
    print("待认字外框:", rb, " 库中字形:", len(bank))
    print("Top%d:" % args.top)
    for sc, ch, src in scored[:args.top]:
        print(f"  {sc:.3f}  {ch}   [{src}]")


def cmd_list(args):
    rs = rows(args.bank)
    if args.char:
        rs = [r for r in rs if r["char"] == args.char]
    chars = {}
    for r in rs:
        chars[r["char"]] = chars.get(r["char"], 0) + 1
    est = sum(1 for r in rs if r.get("quality") == "est")
    print(f"共 {len(rs)} 个字形，{len(chars)} 个不同字（其中近似框 {est} 个，仅供同字粗比对）")
    for ch, c in sorted(chars.items(), key=lambda kv: -kv[1])[:40]:
        print(f"  {ch} ×{c}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("seed", help="按列自动切字入库")
    s.add_argument("--image", required=True)
    s.add_argument("--bank", required=True)
    s.add_argument("--col", action="append", required=True,
                   help="列中心:列宽:释文，例如 1450:150:准告降一官")
    s.add_argument("--source", default="")
    s.add_argument("--thresh", type=int, default=110)
    s.add_argument("--width-factor", type=float, default=0.9,
                   help="列宽系数：实际取样宽度 = 列宽 × 该系数（列间互咬时调小，如 0.7）")

    a = sub.add_parser("add", help="登记单个字")
    a.add_argument("--image", required=True)
    a.add_argument("--bank", required=True)
    a.add_argument("--box", nargs=4, type=int, required=True)
    a.add_argument("--char", required=True)
    a.add_argument("--quality", default="exact", choices=["exact", "est"])
    a.add_argument("--source", default="")
    a.add_argument("--thresh", type=int, default=110)

    m = sub.add_parser("match", help="比对")
    m.add_argument("--image", required=True)
    m.add_argument("--bank", required=True)
    m.add_argument("--box", nargs=4, type=int, required=True)
    m.add_argument("--top", type=int, default=8)
    m.add_argument("--thresh", type=int, default=110)

    l = sub.add_parser("list", help="总览")
    l.add_argument("--bank", required=True)
    l.add_argument("--char", default="")

    args = ap.parse_args()
    {"seed": cmd_seed, "add": cmd_add, "match": cmd_match, "list": cmd_list}[args.cmd](args)


if __name__ == "__main__":
    main()
