#!/usr/bin/env python3
"""Предзагрузка фото шапки в tour/*.html — только у тяжёлых фото (#13306).

Фото шапки тура рисует скрипт (tour() в app.js) после загрузки data.js и app.js. Тяжёлое фото без предзагрузки
приходит позже этой отрисовки и задерживает LCP — ему строка
    <link rel="preload" as="image" href="/assets/ИМЯ.webp" fetchpriority="high">
сразу под og:image. Лёгкое фото и без предзагрузки приходит к отрисовке, а предзагрузка делит канал со скриптами и
шрифтом и отодвигает саму отрисовку. Замер на телефоне (медленный 4G, процессор ×4, медиана 5 прогонов): jetski
(фото 96 КБ) без предзагрузки 2,46 с против 2,65 с с ней, phangnga (190 КБ) с предзагрузкой 2,67 с против 2,89 с без
неё — граница MIN_BYTES между ними, 150 КБ (КБ = 1024 байта); меняется только здесь и только с новым замером.

Фото шапки — og:image страницы (/assets/ИМЯ.webp). Оно обязано быть тем же фото, что img тура в data.js (запись
в window.TOURS или tour("id", "img", …); id — имя страницы): иначе предзагрузка качает не то фото. Страницы, где
og:image не сходится с data.js, скрипт называет и не трогает — поправь фото в head страницы (og:image и image в
ld+json) или img тура в data.js.

Сменил фото тура или добавил тур — запусти из корня сайта (после tools/img_variants.py, если фото новое):
    python3 tools/hero_preload.py
Проверка без записи (код выхода 1 и список страниц, если не сходится):
    python3 tools/hero_preload.py --check
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_BYTES = 150 * 1024  # фото шапки от 150 КБ — с предзагрузкой
OG_RE = re.compile(r'<meta property="og:image" content="https://sardortravel\.com(/assets/[a-z0-9-]+\.webp)">\n')
PRELOAD_RE = re.compile(r'<link rel="preload" as="image"[^>]*>\n')
# туры в data.js: массив window.TOURS — строка «id: "krabi", img: "krabi", …», полный каталог — «tour("id", "img", …»
TOURS_RE = re.compile(r"window\.TOURS = \[(.*?)\n\];", re.S)
ENTRY_RE = re.compile(r'^\s*id: "([a-z0-9-]+)", img: "([a-z0-9-]+)"', re.M)
CALL_RE = re.compile(r'^\s*tour\("([a-z0-9-]+)", "([a-z0-9-]+)"', re.M)


def tour_photos():
    """{id тура: /assets/ИМЯ.webp} — img туров из data.js по формату записей, скрипт сайта не исполняется."""
    text = (ROOT / "data.js").read_text(encoding="utf-8")
    m = TOURS_RE.search(text)
    pairs = (ENTRY_RE.findall(m.group(1)) if m else []) + CALL_RE.findall(text)
    return {tid: f"/assets/{img}.webp" for tid, img in pairs}


def preload_line(src):
    return f'<link rel="preload" as="image" href="{src}" fetchpriority="high">\n'


def fixed(text):
    """Текст страницы с предзагрузкой фото шапки по правилу; None — у страницы нет og:image с фото из assets/."""
    m = OG_RE.search(text)
    photo = m and ROOT / m.group(1).lstrip("/")
    if not m or not photo.is_file():
        return None
    text = PRELOAD_RE.sub("", text)
    if photo.stat().st_size < MIN_BYTES:
        return text
    m = OG_RE.search(text)
    return text[:m.end()] + preload_line(m.group(1)) + text[m.end():]


def main():
    ap = argparse.ArgumentParser(description="Предзагрузка фото шапки в tour/*.html по размеру фото.")
    ap.add_argument("--check", action="store_true", help="только проверить, ничего не писать")
    args = ap.parse_args()
    photos = tour_photos()
    wrong, broken, alien, kept = [], [], [], 0
    for page in sorted((ROOT / "tour").glob("*.html")):
        text = page.read_text(encoding="utf-8")
        og = OG_RE.search(text)
        if og and og.group(1) != photos.get(page.stem):
            alien.append(f"{page.name}: og:image {og.group(1)}, в data.js — {photos.get(page.stem, 'тура нет')}")
            continue
        want = fixed(text)
        if want is None:
            broken.append(page.name)
            continue
        kept += bool(PRELOAD_RE.search(want))
        if want != text:
            wrong.append(page.name)
            if not args.check:
                page.write_text(want, encoding="utf-8", newline="\n")
    if broken:
        print("Нет og:image с фото из assets/ — предзагрузку не определить:", *broken, sep="\n  ", file=sys.stderr)
    if alien:
        print("og:image страницы — не фото тура из data.js: поправь фото в head страницы (og:image и image в ld+json) "
              "или img тура; страница не тронута:", *alien, sep="\n  ", file=sys.stderr)
    if args.check and wrong:
        print(f"Предзагрузка фото шапки не по размеру фото (порог {MIN_BYTES // 1024} КБ) — прогони "
              "tools/hero_preload.py:", *wrong, sep="\n  ", file=sys.stderr)
    if broken or alien or (args.check and wrong):
        sys.exit(1)
    done = f"исправлено страниц: {len(wrong)} ({', '.join(wrong)})" if wrong else "все по правилу"
    print(f"туров с предзагрузкой фото шапки: {kept} (фото от {MIN_BYTES // 1024} КБ); {done}")


if __name__ == "__main__":
    main()
