#!/usr/bin/env python3
"""glyph_bank.py — 私人草法字形库：把「图片里的一个字」和「它的正字」配对存起来，供下次比对。

为什么需要：同一书写者（默认邓正强）的草法高度个人化。"这位作者怎么写'降/聞/境/風'"比任何标准草书字典都准。
本库就是这类私人字形字典：裁片（64×64 二值）＋ 正字标签 ＋ 坐标出处。

v1.20.0 升级要点：
  1. 结构化比对（默认 --method structural）：
     - 8-连通域去噪剔除石纹颗粒与邻字边角碎屑；
     - 0.35 幂次宽高比柔化归一 + 质心对齐（兼容立轴窄长与横披宽扁的同字异势，同时不把扁「一」拉方）；
     - 提取 Zhang-Suen 中轴骨架 + 零均值 4×4/8×8 四向笔势方向场（横/竖/撇提/捺点）+ ±2px 平移容错对称 Chamfer 距离加权打分；
     - 保留 --method pixel 纯像素余弦点积供对照。
  2. 剥离牵丝切列（seed 默认开启，可传 --no-strip-ligatures 关闭）：列内切字前先滤除细游丝，防连绵字整列粘死。
  3. 新增 preview 子命令：把库内字形拼成带编号预览总表，供人工目验剔脏。

用法：
  python3 glyph_bank.py seed --image 图.jpg --bank ./assets --col 1450:150:准告降一官 --source "复官帖·节临"
  python3 glyph_bank.py add --image 图.jpg --bank ./assets --box 830,60,950,240 --char 覓 --source "杂抄"
  python3 glyph_bank.py match --image 图.jpg --bank ./assets --box 830,60,950,240 --top 8
  python3 glyph_bank.py list --bank ./assets [--char 境]
  python3 glyph_bank.py preview --bank ./assets --out /tmp/bank_preview.png
"""
import argparse
import csv
import datetime
import hashlib
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageOps

SIZE = 64
INDEX = "index.tsv"
HEADER = ["char", "glyph", "source", "box", "quality", "added"]


# ---------- 预处理与归一化 ----------
def load_gray(path, invert=False, drop_red=False):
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


def parse_box(raw_tokens):
    nums = []
    for tok in raw_tokens:
        for part in str(tok).split(","):
            part = part.strip()
            if part:
                try:
                    nums.append(int(part))
                except ValueError:
                    raise SystemExit(f"--box 坐标必须是整数，收到：{tok}")
    if len(nums) != 4:
        raise SystemExit(f"--box 需要 4 个整数 (x0,y0,x1,y1)，收到 {len(nums)} 个：{raw_tokens}")
    x0, y0, x1, y1 = nums
    if x0 >= x1 or y0 >= y1:
        raise SystemExit(f"--box 外框无效（需 x0<x1 且 y0<y1）：{nums}")
    return (x0, y0, x1, y1)


def norm_glyph(gray, box, thresh=110, band=1.0):
    """裁切 → 取墨迹外框 → 等比缩放到 SIZE×SIZE → 二值。"""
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
    sub = sub.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.Resampling.LANCZOS)
    canvas = Image.new("L", (SIZE, SIZE), 0)
    canvas.paste(sub, ((SIZE - sub.size[0]) // 2, (SIZE - sub.size[1]) // 2))
    real_box = (box[0] + int(x0), box[1] + int(y0), box[0] + int(x1), box[1] + int(y1))
    return np.array(canvas) > 96, real_box


# ---------- 去噪、骨架、距离变换与四向笔势场 ----------
def remove_small_cc(arr: np.ndarray, min_area: int = 8) -> np.ndarray:
    """8-连通域滤噪：剔除石纹颗粒、纸斑与框边孤立碎屑。"""
    H, W = arr.shape
    visited = np.zeros_like(arr, dtype=bool)
    out = np.zeros_like(arr, dtype=bool)
    ys, xs = np.where(arr)
    for sy, sx in zip(ys, xs):
        if visited[sy, sx]:
            continue
        comp = [(sy, sx)]
        visited[sy, sx] = True
        head = 0
        while head < len(comp):
            cy, cx = comp[head]
            head += 1
            for ny in range(max(0, cy - 1), min(H, cy + 2)):
                for nx in range(max(0, cx - 1), min(W, cx + 2)):
                    if arr[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        comp.append((ny, nx))
        if len(comp) >= min_area:
            for cy, cx in comp:
                out[cy, cx] = True
    return out if out.sum() >= 12 else arr


def adaptive_norm_64(arr: np.ndarray) -> np.ndarray:
    """连通域去噪 + 0.35 幂次宽高比柔化归一 + 质心微调居中。"""
    clean = remove_small_cc(arr, min_area=8)
    ys, xs = np.where(clean)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    sub = Image.fromarray((clean[y0:y1, x0:x1] * 255).astype(np.uint8))
    w, h = sub.size
    m = max(w, h)
    nw = max(6, int(round(56.0 * ((w / m) ** 0.35))))
    nh = max(6, int(round(56.0 * ((h / m) ** 0.35))))
    sub = sub.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("L", (SIZE, SIZE), 0)
    canvas.paste(sub, ((SIZE - nw) // 2, (SIZE - nh) // 2))
    c_arr = np.array(canvas) > 96
    if c_arr.any():
        cy, cx = np.where(c_arr)
        dy = int(np.clip(round(31.5 - cy.mean()), -5, 5))
        dx = int(np.clip(round(31.5 - cx.mean()), -5, 5))
        c_arr = np.roll(c_arr, (dy, dx), axis=(0, 1))
    return c_arr


def chamfer_dt(mask: np.ndarray) -> np.ndarray:
    """两遍扫描 Chamfer (3,4) 距离变换。"""
    H, W = mask.shape
    INF = 1e6
    d = np.where(mask, 0.0, INF).astype(np.float32)
    for y in range(H):
        row = d[y]
        if y > 0:
            prev = d[y - 1]
            row[:] = np.minimum(row, prev + 1.0)
            row[1:] = np.minimum(row[1:], prev[:-1] + 1.4142)
            row[:-1] = np.minimum(row[:-1], prev[1:] + 1.4142)
        for x in range(1, W):
            if row[x - 1] + 1.0 < row[x]:
                row[x] = row[x - 1] + 1.0
    for y in range(H - 1, -1, -1):
        row = d[y]
        if y + 1 < H:
            nxt = d[y + 1]
            row[:] = np.minimum(row, nxt + 1.0)
            row[1:] = np.minimum(row[1:], nxt[:-1] + 1.4142)
            row[:-1] = np.minimum(row[:-1], nxt[1:] + 1.4142)
        for x in range(W - 2, -1, -1):
            if row[x + 1] + 1.0 < row[x]:
                row[x] = row[x + 1] + 1.0
    return d


def skeletonize_64(binary: np.ndarray) -> np.ndarray:
    """Zhang-Suen 二值中轴骨架细化。"""
    img = np.pad(binary.astype(np.uint8), 1, mode="constant")
    for _ in range(24):
        changed = False
        for step in (0, 1):
            P2 = img[:-2, 1:-1]
            P3 = img[:-2, 2:]
            P4 = img[1:-1, 2:]
            P5 = img[2:, 2:]
            P6 = img[2:, 1:-1]
            P7 = img[2:, :-2]
            P8 = img[1:-1, :-2]
            P9 = img[:-2, :-2]
            C = img[1:-1, 1:-1]
            B = P2 + P3 + P4 + P5 + P6 + P7 + P8 + P9
            A = ((P2 == 0) & (P3 == 1)).astype(np.uint8) + \
                ((P3 == 0) & (P4 == 1)).astype(np.uint8) + \
                ((P4 == 0) & (P5 == 1)).astype(np.uint8) + \
                ((P5 == 0) & (P6 == 1)).astype(np.uint8) + \
                ((P6 == 0) & (P7 == 1)).astype(np.uint8) + \
                ((P7 == 0) & (P8 == 1)).astype(np.uint8) + \
                ((P8 == 0) & (P9 == 1)).astype(np.uint8) + \
                ((P9 == 0) & (P2 == 1)).astype(np.uint8)
            if step == 0:
                m1 = P2 * P4 * P6
                m2 = P4 * P6 * P8
            else:
                m1 = P2 * P4 * P8
                m2 = P2 * P6 * P8
            rem = (C == 1) & (B >= 2) & (B <= 6) & (A == 1) & (m1 == 0) & (m2 == 0)
            if rem.any():
                img[1:-1, 1:-1][rem] = 0
                changed = True
        if not changed:
            break
    out = img[1:-1, 1:-1].astype(bool)
    return out if out.any() else binary


def _unit(v: np.ndarray, zero_mean: bool = False) -> np.ndarray:
    v = v.astype(np.float32).ravel()
    if zero_mean:
        v = v - v.mean()
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-8 else v


def extract_features(arr: np.ndarray) -> dict:
    c = adaptive_norm_64(arr)
    skel = skeletonize_64(c)
    dt = chamfer_dt(skel)
    soft = np.exp(-(dt ** 2) / 4.0).astype(np.float32)
    p = np.pad(soft, 1, mode="edge")
    gx = (p[:-2, 2:] + 2.0 * p[1:-1, 2:] + p[2:, 2:]) - (p[:-2, :-2] + 2.0 * p[1:-1, :-2] + p[2:, :-2])
    gy = (p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]) - (p[:-2, :-2] + 2.0 * p[:-2, 1:-1] + p[:-2, 2:])
    s2 = 0.70710678
    ori = np.stack([np.abs(gy), np.abs(s2 * (gx + gy)), np.abs(gx), np.abs(s2 * (gx - gy))], axis=-1)
    h8 = _unit(ori.reshape(8, 8, 8, 8, 4).sum(axis=(1, 3)), zero_mean=True)
    h4 = _unit(ori.reshape(4, 16, 4, 16, 4).sum(axis=(1, 3)), zero_mean=True)
    pool = _unit(soft.reshape(8, 8, 8, 8).mean(axis=(1, 3)), zero_mean=True)
    sy, sx = np.where(skel)
    return {
        "sy": sy,
        "sx": sx,
        "dt": dt,
        "h8": h8,
        "h4": h4,
        "pool": pool,
        "pix": _unit(arr, zero_mean=False),
    }


def structural_similarity(fa: dict, fb: dict, sigma: float = 3.2) -> tuple[float, float, float]:
    """返回 (综合分, 折向场分, 骨架距离分)。"""
    s_dir = 0.55 * float(np.dot(fa["h8"], fb["h8"])) + 0.45 * float(np.dot(fa["h4"], fb["h4"]))
    ay, ax = fa["sy"], fa["sx"]
    by, bx = fb["sy"], fb["sx"]
    if len(ay) == 0 or len(by) == 0:
        s_ch = 0.0
    else:
        best_d = 32.0
        for dy in (-2, 0, 2):
            for dx in (-2, 0, 2):
                yy_b = np.clip(by + dy, 0, SIZE - 1)
                xx_b = np.clip(bx + dx, 0, SIZE - 1)
                yy_a = np.clip(ay - dy, 0, SIZE - 1)
                xx_a = np.clip(ax - dx, 0, SIZE - 1)
                d = 0.5 * (float(fa["dt"][yy_b, xx_b].mean()) + float(fb["dt"][yy_a, xx_a].mean()))
                if d < best_d:
                    best_d = d
        s_ch = float(np.exp(-0.5 * (best_d / sigma) ** 2))
    s_pool = float(np.dot(fa["pool"], fb["pool"]))
    total = 0.45 * s_dir + 0.40 * s_ch + 0.15 * s_pool
    return total, s_dir, s_ch


def strip_ligature_mask(ink: np.ndarray) -> np.ndarray:
    """剥离细牵丝游丝：保留宽度高于主笔阈值 30% 的字心骨肉，供列切分找字间低谷。"""
    if not ink.any():
        return ink
    half_w = chamfer_dt(~ink)
    vals = half_w[ink]
    if len(vals) < 16:
        return ink
    p75 = float(np.percentile(vals, 75))
    if p75 <= 1.6:
        return ink
    cut = max(1.05, p75 * 0.30)
    core = half_w >= cut
    return core if core.any() else ink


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
    existing = {(r["char"], r["glyph"]) for r in rows(bank)}
    Image.fromarray((arr * 255).astype(np.uint8)).save(os.path.join(bank, rel))
    if (char, rel) not in existing:
        today = datetime.date.today().isoformat()
        with open(index_path(bank), "a", newline="", encoding="utf-8") as f:
            csv.writer(f, delimiter="\t").writerow(
                [char, rel, source, "%d,%d,%d,%d" % tuple(box), quality, today])
    return rel


def load_bank(bank, include_est=False):
    out = []
    for r in rows(bank):
        q = (r.get("quality") or "exact").strip()
        if not include_est and q != "exact":
            continue
        p = os.path.join(bank, r["glyph"])
        if not os.path.exists(p):
            continue
        arr = np.array(Image.open(p)) > 96
        out.append((r["char"], r["source"], q, extract_features(arr)))
    return out


# ---------- 列的自动切字 ----------
def split_column(gray, x0, x1, expect, thresh=110, strip_ligatures=True):
    """在 [x0,x1) 内按行墨量切出 expect 个字（默认先剥离细牵丝游丝）。"""
    xm0 = x0 + int((x1 - x0) * 0.2)
    xm1 = x1 - int((x1 - x0) * 0.2)
    a = np.array(gray.crop((xm0, 0, xm1, gray.size[1]))).astype(np.int32)
    raw_ink = a < thresh
    ink_mask = strip_ligature_mask(raw_ink) if strip_ligatures else raw_ink
    ink = ink_mask.sum(axis=1)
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
    while len(segs) > expect:
        gaps = [segs[i + 1][0] - segs[i][1] for i in range(len(segs) - 1)]
        i = int(np.argmin(gaps))
        segs[i:i + 2] = [[segs[i][0], segs[i + 1][1]]]
    while len(segs) < expect:
        i = int(np.argmax([b - a2 for a2, b in segs]))
        a2, b = segs[i]
        mid = (a2 + b) // 2
        segs[i:i + 1] = [[a2, mid], [mid, b]]
    return [((x0, int(a2), x1, int(b))) for a2, b in segs], exact


def cmd_seed(args):
    ensure_index(args.bank)
    gray = load_gray(args.image, invert=args.invert, drop_red=args.drop_red)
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
        boxes, exact = split_column(
            gray, x0, x1, len(text), thresh=args.thresh,
            strip_ligatures=not args.no_strip_ligatures
        )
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
    box = parse_box(args.box)
    gray = load_gray(args.image, invert=args.invert, drop_red=args.drop_red)
    arr, rb = norm_glyph(gray, box, args.thresh)
    rel = save_glyph(args.bank, args.char, arr, args.source, rb, args.quality)
    print("已登记", args.char, "→", rel, "实际外框", rb)


def cmd_match(args):
    bank = load_bank(args.bank, include_est=args.include_est)
    if not bank and not args.include_est:
        bank = load_bank(args.bank, include_est=True)
        if bank:
            print("提示：库中暂无 exact 样本，已回退使用 est 样本", file=sys.stderr)
    if not bank:
        print("库是空的，先 seed/add", file=sys.stderr)
        return
    box = parse_box(args.box)
    gray = load_gray(args.image, invert=args.invert, drop_red=args.drop_red)
    arr, rb = norm_glyph(gray, box, args.thresh)
    qf = extract_features(arr)
    scored = []
    for ch, src, q, bf in bank:
        if args.method == "pixel":
            sc = float(np.dot(qf["pix"], bf["pix"]))
            scored.append((sc, sc, sc, ch, src, q))
        else:
            sc, s_dir, s_ch = structural_similarity(qf, bf)
            scored.append((sc, s_dir, s_ch, ch, src, q))
    scored.sort(reverse=True)
    scope = "exact+est" if args.include_est else "仅exact"
    print(f"待认字外框: {rb}  比对样本({scope}): {len(bank)}  算法: {args.method}")
    print("Top%d:" % args.top)
    for sc, s_dir, s_ch, ch, src, q in scored[:args.top]:
        q_tag = "" if q == "exact" else f" ({q})"
        if args.verbose and args.method == "structural":
            print(f"  {sc:.3f} (折向{s_dir:.2f}/骨架{s_ch:.2f})  {ch}{q_tag}   [{src}]")
        else:
            print(f"  {sc:.3f}  {ch}{q_tag}   [{src}]")


def cmd_list(args):
    rs = rows(args.bank)
    if args.char:
        rs = [r for r in rs if r["char"] == args.char]
    chars = {}
    for r in rs:
        chars[r["char"]] = chars.get(r["char"], 0) + 1
    est = sum(1 for r in rs if r.get("quality") == "est")
    exact_n = len(rs) - est
    exact_chars = len({r["char"] for r in rs if r.get("quality") != "est"})
    print(f"共 {len(rs)} 个字形，{len(chars)} 个不同字（exact {exact_n} 个覆盖 {exact_chars} 字；近似框 est {est} 个，match 默认跳过 est）")
    for ch, c in sorted(chars.items(), key=lambda kv: -kv[1])[:50]:
        print(f"  {ch} ×{c}")


def cmd_preview(args):
    rs = [r for r in rows(args.bank) if args.include_est or r.get("quality") == "exact"]
    if args.source_filter:
        rs = [r for r in rs if args.source_filter in r.get("source", "")]
    if args.limit > 0:
        rs = rs[-args.limit:]
    if not rs:
        print("没有匹配的字形可预览", file=sys.stderr)
        return
    cols = 10
    cw, ch = 84, 96
    nrows = (len(rs) + cols - 1) // cols
    canvas = Image.new("RGB", (cols * cw + 16, nrows * ch + 16), (246, 244, 238))
    dr = ImageDraw.Draw(canvas)
    for idx, r in enumerate(rs):
        p = os.path.join(args.bank, r["glyph"])
        if not os.path.exists(p):
            continue
        g = ImageOps.invert(Image.open(p).convert("L")).convert("RGB")
        x = 8 + (idx % cols) * cw + 10
        y = 8 + (idx // cols) * ch + 4
        canvas.paste(g, (x, y))
        dr.rectangle((x - 1, y - 1, x + SIZE, y + SIZE), outline=(210, 205, 195))
        dr.text((x + 2, y + SIZE + 4), f"{idx+1}", fill=(20, 20, 20))
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    canvas.save(args.out)
    print(f"已生成预览图（{len(rs)} 字形）→ {args.out}")


def add_img_flags(p):
    p.add_argument("--invert", action="store_true", help="反白稿（浅字压红底／黑底）先反相再取墨")
    p.add_argument("--drop-red", action="store_true", help="先滤除朱印（红印压字时用）")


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
    s.add_argument("--no-strip-ligatures", action="store_true", help="关闭切列前的细牵丝剥离")
    add_img_flags(s)

    a = sub.add_parser("add", help="登记单个字")
    a.add_argument("--image", required=True)
    a.add_argument("--bank", required=True)
    a.add_argument("--box", nargs="+", required=True,
                   help="坐标外框：支持 830,60,950,240 或 830 60 950 240")
    a.add_argument("--char", required=True)
    a.add_argument("--quality", default="exact", choices=["exact", "est"])
    a.add_argument("--source", default="")
    a.add_argument("--thresh", type=int, default=110)
    add_img_flags(a)

    m = sub.add_parser("match", help="比对（默认结构化骨架+四向折向场比对，只查 exact 样本）")
    m.add_argument("--image", required=True)
    m.add_argument("--bank", required=True)
    m.add_argument("--box", nargs="+", required=True,
                   help="坐标外框：支持 830,60,950,240 或 830 60 950 240")
    m.add_argument("--top", type=int, default=8)
    m.add_argument("--thresh", type=int, default=110)
    m.add_argument("--method", default="structural", choices=["structural", "pixel"],
                   help="比对算法：structural（骨架+四向笔势场，默认）或 pixel（像素点积）")
    m.add_argument("--verbose", action="store_true", help="输出折向与骨架子分数")
    m.add_argument("--include-est", action="store_true", help="把等分粗框 est 样本也纳入比对")
    add_img_flags(m)

    l = sub.add_parser("list", help="总览")
    l.add_argument("--bank", required=True)
    l.add_argument("--char", default="")

    pv = sub.add_parser("preview", help="生成库内字形拼图预览以便目验")
    pv.add_argument("--bank", required=True)
    pv.add_argument("--out", required=True)
    pv.add_argument("--limit", type=int, default=0, help="只预览最近 N 个（默认全部）")
    pv.add_argument("--source-filter", default="", help="按出处子串筛选")
    pv.add_argument("--include-est", action="store_true")

    args = ap.parse_args()
    {
        "seed": cmd_seed,
        "add": cmd_add,
        "match": cmd_match,
        "list": cmd_list,
        "preview": cmd_preview,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
