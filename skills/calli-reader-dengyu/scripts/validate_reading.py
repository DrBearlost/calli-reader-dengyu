#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate_reading.py — 释读交付的机械校验闸（与站点、CMS、发布通道无关）
================================================================================

它只管一件事：**你声称的交付形态，和你写出来的东西是否自洽。**
不管你要发到哪儿 —— 个人站点、公众号、图录、还是只存本地 —— 先过这一道。

校验五项：
  1. 形态（A/B/C）与读通率是否自洽（A 要求 ≥70% 直读率或 ≥85% 对位覆盖率；B 不许出现释文；C 允许不附释文）
  2. 题名／说明／材质三语是否齐（缺哪语说哪语）
  3. 说明长度是否落在该形态的区间（A 三段常 180–480 字；C 60–90 字），并按 2026-11-30 起的
     A 三段体例查「释文起头」与「说人话：」段在不在
  4. 正文里有没有占位符（〔〕【】<>…）与"待补/待核"这类词，以及未识字 □ —— 三语全字段都查，成品必须能直接印
  5. 照片在不在、长边够不够（<1200px 会糊；按 EXIF 转正后量）

用法：
  python3 validate_reading.py --sheet drafts/fuguan.json            # 校验 + 打确认卡
  python3 validate_reading.py --sheet drafts/fuguan.json --card     # 只打确认卡
  python3 validate_reading.py --sheet drafts/fuguan.json --emit     # 通过后写规范化 JSON
  python3 validate_reading.py --sheet drafts/fuguan.json --allow-missing   # 确有 □ 时放行（慎用）

退出码：0 通过 / 2 有问题（不写任何文件）

本脚本不联网、不上传、不写远端。`--emit` 只写本地一份规范化 JSON。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PLACEHOLDER_RE = re.compile(r'[【】\[\]〔〕{}<>]')
TODO_RE = re.compile(r'(TBD|TODO|待补|待定|待核|占位)')
UNREAD_RE = re.compile(r'□')


def die(msg: str, code: int = 2):
    print(msg, file=sys.stderr)
    sys.exit(code)


def s(v) -> str:
    return v.strip() if isinstance(v, str) else ''


def norm(t: str) -> str:
    t = unicodedata.normalize('NFKC', t or '')
    return re.sub(r'\s+', '', t)


def image_long_edge(path: str):
    """长边像素（按 EXIF 转正后量）。没有 PIL 就返回 None（不因此挡下，只少一道提示）。"""
    try:
        from PIL import Image, ImageOps  # type: ignore
    except Exception:
        return None
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            return max(im.size)
    except Exception:
        return None


def validate(sheet: dict, allow_missing: bool = False):
    problems, notes = [], []

    slug = re.sub(r'[^a-z0-9-]+', '-', s(sheet.get('slug')).lower()).strip('-') or 'new-work'
    reading = sheet.get('reading') or {}
    mode = s(reading.get('mode')).upper()
    form = s(reading.get('form'))
    base = s(reading.get('base'))
    transcription = s(reading.get('transcription'))
    rate = reading.get('readRate', None)
    if isinstance(rate, str):
        try:
            rate = float(rate)
        except ValueError:
            rate = None

    # --- 1. 形态与读通率 ---
    if mode not in {'A', 'B', 'C'}:
        problems.append('reading.mode 只能是 A／B／C（形态判定见 delivery-formats.md）')
    if mode == 'A':
        if not transcription:
            problems.append('A 形态必须有 reading.transcription（释文）')
        if rate is None or not (0 <= float(rate) <= 1):
            problems.append('A 形态必须给 reading.readRate（0–1，直读率或整段逐列对位覆盖率），算式写进 reading.notes')
        elif rate < 0.7:
            problems.append(f'A 形态的读通率 {rate:.0%} 不到七成 —— 改成 B（只交报告）或 C（只交展签）')
    if mode == 'B' and transcription:
        problems.append('B 形态只交九节解读报告，不该附释文 —— 要附释文就说明已读通七成，改 A')
    if mode == 'C' and rate is not None and rate >= 0.7:
        notes.append(f'读通率 {rate:.0%} 已经够 A，却只交 C 展签：确认是否为题匾／梗字／摘字而刻意不附释文')

    # --- 2. 题名与三语 ---
    title, title_en, title_ja = s(sheet.get('title')), s(sheet.get('titleEn')), s(sheet.get('titleJa'))
    desc, desc_en, desc_ja = s(sheet.get('description')), s(sheet.get('descEn')), s(sheet.get('descJa'))
    medium, medium_en, medium_ja = s(sheet.get('medium')), s(sheet.get('mediumEn')), s(sheet.get('mediumJa'))

    alt_titles = [s(x) for x in (sheet.get('altTitles') or []) if s(x)]

    if not title:
        problems.append('没有题名（title）')
    elif len(title) > 10:
        notes.append(f'题名 {len(title)} 字，偏长（自书常取 2–4 字；「临〇〇《帖名》」这类专名题可长）')
    for label, cn, en, ja in (('题名', title, title_en, title_ja),
                              ('说明', desc, desc_en, desc_ja),
                              ('材质', medium, medium_en, medium_ja)):
        if cn and not (en and ja):
            problems.append(f'{label}缺{"英" if not en else ""}{"日" if not ja else ""}文 —— 三语齐了再用')

    # --- 3. 说明长度与未识符 ---
    if not desc:
        problems.append('没有说明（description）')
    else:
        n = len(norm(desc))
        if n < 60:
            notes.append(f'说明 {n} 字，偏短（A 形态三段常 180–480 字；C 形态 60–90 字）')
        if n > 520:
            notes.append(f'说明 {n} 字，偏长（A 形态含释文＋白话＋背景评价常 ≤500 字；C 形态 60–90 字）')
        if mode == 'A' and transcription:
            head = norm(transcription)[:10]
            if head and head not in norm(desc):
                notes.append('说明里没看到释文起头 —— A 形态第一段须为整段释文加引号')
            if '说人话' not in desc:
                notes.append('A 形态说明未见「说人话：」—— 2026-11-30 起默认三段（释文＋说人话白话＋背景评价），确认是否刻意省略')

    # --- 3b. 未识字 □（三语全字段；A 形态连释文一起查） ---
    unread_fields = [('说明(中)', desc), ('说明(英)', desc_en), ('说明(日)', desc_ja)]
    if mode == 'A':
        unread_fields.insert(0, ('reading.transcription', transcription))
    for label, text in unread_fields:
        if text and UNREAD_RE.search(text):
            msg = (f'{label}里有未识字「□」：带 □ 的释文不该当成品交付'
                   '（先补图，或改 C 形态／节选已读通的一段）')
            (notes if allow_missing else problems).append(msg)

    # --- 4. 占位符（三语全字段） ---
    all_fields = (
        ('题名(中)', title), ('题名(英)', title_en), ('题名(日)', title_ja),
        ('说明(中)', desc), ('说明(英)', desc_en), ('说明(日)', desc_ja),
        ('材质(中)', medium), ('材质(英)', medium_en), ('材质(日)', medium_ja),
    )
    for label, text in all_fields:
        if not text:
            continue
        hits = PLACEHOLDER_RE.findall(text) + TODO_RE.findall(text)
        if hits:
            problems.append(f'{label}里有方括号／尖括号／占位符（{" ".join(sorted(set(hits)))}）—— 正文写出来就要能直接印')
    if mode == 'A' and transcription:
        thits = PLACEHOLDER_RE.findall(transcription) + TODO_RE.findall(transcription)
        if thits:
            problems.append(f'reading.transcription 里有方括号／占位符（{" ".join(sorted(set(thits)))}）—— 异文请用全角圆括号如「皇（惶）」')

    # --- 5. 照片 ---
    photos = [s(p) for p in (sheet.get('photos') or []) if s(p)]
    if not photos:
        notes.append('没给照片（photos[]，第一张当主图）：只交文字也成立，但形态 A／C 通常要图')
    for p in photos:
        if not os.path.isfile(p):
            problems.append(f'照片不存在：{p}')
            continue
        edge = image_long_edge(p)
        if edge is not None and edge < 1200:
            problems.append(f'照片长边 {edge}px < 1200：放大后笔画边缘会糊，先要到原图（{os.path.basename(p)}）')

    data = {
        'slug': slug,
        'reading': {'mode': mode, 'form': form, 'base': base, 'readRate': rate,
                    'transcription': transcription, 'notes': s(reading.get('notes'))},
        'photos': photos,
        'title': title, 'titleEn': title_en, 'titleJa': title_ja,
        'altTitles': alt_titles,
        'medium': medium, 'mediumEn': medium_en, 'mediumJa': medium_ja,
        'dimensions': s(sheet.get('dimensions')), 'year': s(sheet.get('year')),
        'description': desc, 'descEn': desc_en, 'descJa': desc_ja,
    }
    return data, problems, notes


def card_of(d: dict) -> str:
    """确认卡：只放成品，不放流程。读不通的、排除掉的候选、档案里的事，一律不进卡。"""
    r = d['reading']
    rate = r['readRate']
    rate_txt = f'{float(rate):.0%}' if isinstance(rate, (int, float)) else '未给'
    what = '＋'.join(x for x in [r['form'], (f'底本 {r["base"]}' if r['base'] else '自书'),
                                 f'读通率 {rate_txt}'] if x)
    body = r['transcription'] if r['mode'] == 'A' and r['transcription'] else '正文不附全篇释文，本次交 C 形态展签'
    alt_txt = f"；备选：{'、'.join(d['altTitles'])}" if d.get('altTitles') else ''
    n_photos = len(d['photos'])
    photo_txt = '主图 1 张' if n_photos == 1 else f'主图 1 张＋局部／副图 {n_photos - 1} 张'
    return f"""**「{d['title']}」·交付确认**

1. **这件是什么**：{what}
2. **释文／读法**：{body}
3. **题名**：主选「{d['title']}」（{d['titleEn']}／{d['titleJa']}）{alt_txt}
4. **说明**
   - 中文：{d['description']}
   - English：{d['descEn']}
   - 日本語：{d['descJa']}
5. **著录要素**：材质 {d['medium'] or '未给'}／尺寸 {d['dimensions'] or '留空'}／年份 {d['year'] or '留空'}／图 {photo_txt}
6. **缺项与要你定的**：{'尺寸、年份、印文先留空' if (not d['dimensions'] or not d['year']) else '无'}

（停在卡上，等委托方回话再落任何正式文本。）"""


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument('--sheet', required=True, help='工作单 drafts/<slug>.json')
    ap.add_argument('--emit', action='store_true', help='校验通过后写出规范化 JSON（不含任何站点字段）')
    ap.add_argument('--out', default='', help='输出路径（默认 drafts/normalized-<slug>.json）')
    ap.add_argument('--card', action='store_true', help='只打确认卡（仍然会校验，问题照报）')
    ap.add_argument('--allow-missing', action='store_true', help='说明里确有未识字 □ 时放行（慎用）')
    args = ap.parse_args()

    if not os.path.isfile(args.sheet):
        die(f'找不到工作单：{args.sheet}')
    try:
        sheet = json.load(open(args.sheet, encoding='utf-8'))
    except Exception as e:
        die(f'工作单不是合法 JSON：{e}')

    data, problems, notes = validate(sheet, args.allow_missing)

    if problems:
        print('✗ 没过（一个文件都没写）：')
        for p in problems:
            print(f'  - {p}')
        if notes:
            print('提示：')
            for n in notes:
                print(f'  · {n}')
        sys.exit(2)

    print('✓ 释读层校验通过')
    for n in notes:
        print(f'  · {n}')

    out_path = args.out or os.path.join('drafts', f'normalized-{data["slug"]}.json')
    if args.emit:
        os.makedirs(os.path.dirname(out_path) or '.', exist_ok=True)
        with open(out_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write('\n')
        print(f'\n已写规范化 JSON：{out_path}')
    else:
        print(f'\n（没写文件；加 --emit 写出 {out_path}）')

    if not args.card:
        print('\n' + card_of(data))


if __name__ == '__main__':
    main()
