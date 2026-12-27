#!/usr/bin/env python3
"""Превью ссылок (og:image) и иконки сайта из логотипа.

Превью — assets/og/ИМЯ.jpg для каждого фото туров из data.js (img тура) и для hero-cheow-lan (главная, каталог,
разделы, оферта, политика, короткие ссылки /ex/): 1200×630, обрезка по центру до 1,905:1 (кадр по вертикали можно
сдвинуть словарём FOCUS), затем LANCZOS. JPEG progressive без EXIF; качество от 85 вниз шагом 5, пока файл больше
200 КБ (204 800 Б); не влезло при 60 — ошибка с именем фото. JPG, а не WebP: WhatsApp не показывает картинку тяжелее
~300 КБ, а WebP понимают не все мессенджеры.

Иконки — из assets/brand/favicon.svg (скруглённый квадрат и знак из двух кривых): /favicon.ico (16, 32 и 48 px),
/apple-touch-icon.png 180×180 — квадрат без прозрачных углов (iPhone скругляет сам), assets/brand/icon-192.png и
icon-512.png и /site.webmanifest с ними. Рисует Pillow: кривые Безье — многоугольником, сглаживание 8×. Логотип
разбирается только для элементов svg, g, rect, path, команд пути M, L, H, C, Z и transform translate, scale, rotate;
встретилось другое — ошибка «логотип поменялся, обнови скрипт».

Запуск из корня сайта:
    python3 tools/share_images.py
— только то, чего нет или что не прошло проверку: другая версия Pillow не перепишет все 34 превью (около 4 МБ в
историю репозитория при каждом прогоне);
    python3 tools/share_images.py krabi.webp hero-cheow-lan
— названные фото заново (icons — иконки заново);
    python3 tools/share_images.py --check
— без записи: код 1 и список, если не сходится. Порядок с другими скриптами сайта — в CLAUDE.md. Нужен Pillow.

--check: превью — JPEG 1200×630 не больше 204 800 Б, progressive, без EXIF, средний цвет 8×8 = обрезке исходника
(допуск CHECK_TOL, как в img_variants.py: ловит фото, заменённое тем же размером без прогона), лишних файлов в
assets/og нет, каждый og:image страниц сайта на assets/og ведёт на существующий файл; иконки — размеры, у
apple-touch-icon нет прозрачности, средний цвет 8×8 = рисунку логотипа; site.webmanifest = расчёт.
"""
import argparse
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path

try:
    from PIL import Image, ImageColor, ImageDraw
except ImportError:
    sys.exit("Нужен Pillow: pip install Pillow")

sys.dont_write_bytecode = True  # без tools/__pycache__ в репозитории сайта
from hero_preload import tour_photos  # noqa: E402 — img туров из data.js, тот же разбор, что у предзагрузки фото шапки

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
OG = ASSETS / "og"
HERO = "hero-cheow-lan"
OG_SIZE = (1200, 630)
OG_MAX = 200 * 1024  # 204 800 Б
QUALITY = range(85, 59, -5)  # 85, 80, … 60
# сдвиг кадра по вертикали у фото выше 1,905:1: 0 — верх, 0,5 — центр (по умолчанию), 1 — низ
FOCUS = {"rafting-atv": 0.25, "avatar-phangnga": 0.3}  # лицо гостя и скалы, а не руль и шляпа
CHECK_TOL = 12  # средняя разница цвета 8×8 на канал (0–255), как в img_variants.py
LOGO = ASSETS / "brand" / "favicon.svg"
SS = 8  # сглаживание: рисуем в 8 раз крупнее и уменьшаем
ICO = ROOT / "favicon.ico"
ICO_SIZES = (16, 32, 48)
APPLE = ROOT / "apple-touch-icon.png"
PNG_ICONS = {192: ASSETS / "brand" / "icon-192.png", 512: ASSETS / "brand" / "icon-512.png"}
MANIFEST = ROOT / "site.webmanifest"
THEME = "#123C3A"
OG_REF_RE = re.compile(r'<meta property="og:image" content="https://sardortravel\.com/assets/og/([^"]+)">')


class LogoChanged(Exception):
    pass


# ---------- превью ----------

def og_names():
    """Имена фото для превью: img туров из data.js и фото главной; исходник — assets/ИМЯ.webp."""
    return sorted({Path(src).stem for src in tour_photos().values()} | {HERO})


def crop_box(w, h, name):
    """Рамка 1,905:1 в исходнике w×h: по ширине — по центру, по высоте — по FOCUS (по умолчанию центр)."""
    ratio = OG_SIZE[0] / OG_SIZE[1]
    if w / h > ratio:
        cw = h * ratio
        return ((w - cw) / 2, 0, (w + cw) / 2, h)
    ch = w / ratio
    top = (h - ch) * FOCUS.get(name, 0.5)
    return (0, top, w, top + ch)


def source(name):
    return ASSETS / f"{name}.webp"


def preview(name):
    with Image.open(source(name)) as im:
        rgb = im.convert("RGB")
    return rgb.resize(OG_SIZE, Image.LANCZOS, box=crop_box(*rgb.size, name))


def encode(im, name):
    """JPEG progressive без EXIF: качество от 85 вниз, пока файл больше OG_MAX."""
    for q in QUALITY:
        buf = BytesIO()
        im.save(buf, "JPEG", quality=q, optimize=True, progressive=True)
        if buf.tell() <= OG_MAX:
            return buf.getvalue()
    sys.exit(f"{name}.webp: превью тяжелее {OG_MAX} Б даже при качестве {QUALITY[-1]} — нужно другое фото или FOCUS")


def mean8(im, box=None):
    """Средний цвет 8×8 (192 байта RGB); RGBA — на белом фоне."""
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im)
    return im.convert("RGB").resize((8, 8), Image.BOX, box=box).tobytes()


def diff(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def og_problems(name):
    """Что не так с превью name; пусто — сходится с исходником."""
    path = OG / f"{name}.jpg"
    if not source(name).is_file():
        return [f"og/{name}.jpg: нет исходника assets/{name}.webp"]
    if not path.is_file():
        return [f"og/{name}.jpg: превью нет"]
    with Image.open(path) as im:
        bad = []
        if im.format != "JPEG" or im.size != OG_SIZE:
            bad.append(f"og/{name}.jpg: {im.format} {im.size[0]}×{im.size[1]}, нужно JPEG {OG_SIZE[0]}×{OG_SIZE[1]}")
        if "exif" in im.info or not (im.info.get("progressive") or im.info.get("progression")):
            bad.append(f"og/{name}.jpg: с EXIF или не progressive")
        if path.stat().st_size > OG_MAX:
            bad.append(f"og/{name}.jpg: {path.stat().st_size} Б, больше {OG_MAX}")
        if bad:
            return bad
        got = mean8(im)
    with Image.open(source(name)) as src:
        ref = mean8(src, crop_box(*src.size, name))
    d = diff(got, ref)
    return [f"og/{name}.jpg: превью не от этого фото (цвет 8×8 расходится на {d:.0f} > {CHECK_TOL})"] if d > CHECK_TOL else []


def page_refs():
    """[(страница, имя файла превью)] — og:image страниц сайта на assets/og."""
    pages = sorted(list(ROOT.glob("*.html")) + list(ROOT.glob("tour/*.html")) + list(ROOT.glob("en/**/*.html"))
                   + list(ROOT.glob("ex/*/index.html")))
    return [(str(p.relative_to(ROOT)), m.group(1)) for p in pages for m in OG_REF_RE.finditer(p.read_text(encoding="utf-8"))]


# ---------- иконки ----------

def mul(p, q):
    """Произведение аффинных матриц (a, b, c, d, e, f): сначала q, потом p."""
    a1, b1, c1, d1, e1, f1 = p
    a2, b2, c2, d2, e2, f2 = q
    return (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2, a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)


def apply(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def matrix(transform):
    """Матрица атрибута transform: translate, scale, rotate; другое — LogoChanged."""
    m = (1, 0, 0, 1, 0, 0)
    if not transform:
        return m
    if not re.fullmatch(r"\s*(?:[a-z]+\s*\([^)]*\)[\s,]*)+", transform):
        raise LogoChanged(f"transform «{transform}»")
    for name, args in re.findall(r"([a-z]+)\s*\(([^)]*)\)", transform):
        v = [float(x) for x in re.split(r"[\s,]+", args.strip()) if x]
        if name == "translate" and len(v) in (1, 2):
            t = (1, 0, 0, 1, v[0], v[1] if len(v) == 2 else 0)
        elif name == "scale" and len(v) in (1, 2):
            t = (v[0], 0, 0, v[-1], 0, 0)
        elif name == "rotate" and len(v) in (1, 3):
            a = math.radians(v[0])
            cos, sin = math.cos(a), math.sin(a)
            cx, cy = (v[1], v[2]) if len(v) == 3 else (0, 0)
            t = (cos, sin, -sin, cos, cx - cos * cx + sin * cy, cy - sin * cx - cos * cy)
        else:
            raise LogoChanged(f"transform {name}({args})")
        m = mul(m, t)
    return m


def bezier(p0, p1, p2, p3, steps=32):
    out = []
    for i in range(1, steps + 1):
        t = i / steps
        u = 1 - t
        out.append(tuple(u ** 3 * a + 3 * u * u * t * b + 3 * u * t * t * c + t ** 3 * d
                         for a, b, c, d in zip(p0, p1, p2, p3)))
    return out


def subpaths(d):
    """Подпути атрибута d многоугольниками; команды только M, L, H, C, Z (абсолютные), другое — LogoChanged."""
    tokens = re.findall(r"[A-Za-z]|-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d)
    if re.sub(r"[A-Za-z]|-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[\s,]", "", d):
        raise LogoChanged(f"путь «{d[:40]}…»")
    out, cur, pos, start, cmd, i = [], [], (0.0, 0.0), (0.0, 0.0), None, 0

    def num():
        nonlocal i
        if i >= len(tokens) or tokens[i].isalpha():
            raise LogoChanged(f"путь «{d[:40]}…»: не хватает чисел")
        i += 1
        return float(tokens[i - 1])

    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
            if cmd not in "MLHCZ":
                raise LogoChanged(f"команда пути {cmd}")
            if cmd == "Z":
                if cur:
                    out.append(cur)
                cur, pos = [], start
                continue
        if cmd in (None, "Z"):
            raise LogoChanged(f"путь «{d[:40]}…»: число без команды")
        if cmd == "M":
            if cur:
                out.append(cur)
            pos = start = (num(), num())
            cur, cmd = [pos], "L"  # пары чисел после M — это L
        elif cmd == "L":
            pos = (num(), num())
            cur.append(pos)
        elif cmd == "H":
            pos = (num(), pos[1])
            cur.append(pos)
        elif cmd == "C":
            p1, p2, p3 = (num(), num()), (num(), num()), (num(), num())
            cur.extend(bezier(pos, p1, p2, p3))
            pos = p3
    if cur:
        out.append(cur)
    return out


ALLOWED = {"svg": {"xmlns", "width", "height", "viewBox"}, "g": {"fill", "transform"},
           "rect": {"x", "y", "width", "height", "rx", "fill"}, "path": {"d", "fill", "transform"}}


def draw_logo(size, square=False):
    """Логотип favicon.svg size×size, RGBA; square — квадрат фона без скругления (apple-touch-icon)."""
    try:
        root = ET.parse(LOGO).getroot()
        vb = [float(x) for x in (root.get("viewBox") or "").split()]
        if len(vb) != 4 or vb[0] or vb[1] or vb[2] != vb[3]:
            raise LogoChanged(f"viewBox «{root.get('viewBox')}»")
        big = size * SS
        canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        pen = ImageDraw.Draw(canvas)
        k = big / vb[2]

        def walk(el, m, fill):
            tag = el.tag.split("}")[-1]
            if tag not in ALLOWED or set(el.attrib) - ALLOWED[tag]:
                raise LogoChanged(f"элемент {tag} {sorted(el.attrib)}")
            m = mul(m, matrix(el.get("transform")))
            fill = el.get("fill", fill)
            color = ImageColor.getrgb(fill) if fill else (0, 0, 0)
            if tag == "rect":
                if m[1] or m[2]:
                    raise LogoChanged("повёрнутый rect")
                x, y = float(el.get("x", 0)), float(el.get("y", 0))
                x0, y0 = apply(m, x, y)
                x1, y1 = apply(m, x + float(el.get("width")), y + float(el.get("height")))
                r = 0 if square else float(el.get("rx", 0)) * m[0]
                pen.rounded_rectangle([x0, y0, x1 - 1, y1 - 1], radius=r, fill=color)
            elif tag == "path":
                for poly in subpaths(el.get("d", "")):
                    pen.polygon([apply(m, *p) for p in poly], fill=color)
            for child in el:
                walk(child, m, fill)

        walk(root, (k, 0, 0, k, 0, 0), None)
    except LogoChanged as e:
        sys.exit(f"assets/brand/favicon.svg: логотип поменялся ({e}), обнови tools/share_images.py")
    return canvas.resize((size, size), Image.BOX)


def apple_icon():
    return draw_logo(180, square=True).convert("RGB")


def manifest_text():
    data = {"name": "Sardor Travel", "short_name": "Sardor Travel", "start_url": "/", "display": "browser",
            "theme_color": THEME, "background_color": THEME,
            "icons": [{"src": "/" + str(PNG_ICONS[s].relative_to(ROOT)), "sizes": f"{s}x{s}", "type": "image/png"}
                      for s in sorted(PNG_ICONS)]}
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def icon_problems():
    """Что не так с иконками и manifest; пусто — сходится с логотипом."""
    bad = []

    def same(label, im, want):
        d = diff(mean8(im), mean8(want))
        if d > CHECK_TOL:
            bad.append(f"{label}: не похоже на логотип (цвет 8×8 расходится на {d:.0f} > {CHECK_TOL})")

    if not ICO.is_file():
        bad.append("favicon.ico: нет")
    else:
        with Image.open(ICO) as ico:
            sizes = set(ico.info.get("sizes", ()))
            if sizes != {(s, s) for s in ICO_SIZES}:
                bad.append(f"favicon.ico: размеры {sorted(sizes)}, нужно {ICO_SIZES}")
            else:
                for s in ICO_SIZES:
                    same(f"favicon.ico {s}px", ico.ico.getimage((s, s)), draw_logo(s))
    if not APPLE.is_file():
        bad.append("apple-touch-icon.png: нет")
    else:
        with Image.open(APPLE) as im:
            if im.size != (180, 180) or im.convert("RGBA").getchannel("A").getextrema() != (255, 255):
                bad.append("apple-touch-icon.png: нужен 180×180 без прозрачности")
            else:
                same("apple-touch-icon.png", im, apple_icon())
    for s, path in sorted(PNG_ICONS.items()):
        label = str(path.relative_to(ROOT))
        if not path.is_file():
            bad.append(f"{label}: нет")
            continue
        with Image.open(path) as im:
            if im.size != (s, s):
                bad.append(f"{label}: {im.size[0]}×{im.size[1]}, нужно {s}×{s}")
            else:
                same(label, im, draw_logo(s))
    if not MANIFEST.is_file() or MANIFEST.read_text(encoding="utf-8") != manifest_text():
        bad.append("site.webmanifest: не совпадает с расчётом")
    return bad


def write_icons():
    draw_logo(48).save(ICO, format="ICO", sizes=[(s, s) for s in ICO_SIZES],
                       append_images=[draw_logo(s) for s in ICO_SIZES if s != 48])
    apple_icon().save(APPLE, "PNG", optimize=True)
    for s, path in PNG_ICONS.items():
        draw_logo(s).save(path, "PNG", optimize=True)
    MANIFEST.write_text(manifest_text(), encoding="utf-8", newline="\n")


# ---------- запуск ----------

def check(names):
    bad = [p for n in names for p in og_problems(n)]
    want = {f"{n}.jpg" for n in names}
    bad += [f"og/{f.name}: лишний файл — такого фото нет у туров и главной" for f in sorted(OG.glob("*"))
            if f.name not in want] if OG.is_dir() else []
    bad += [f"{page}: og:image на assets/og/{name} — файла нет" for page, name in page_refs()
            if not (OG / name).is_file()]
    return bad + icon_problems()


def build(names, asked):
    OG.mkdir(exist_ok=True)
    redo = [n for n in names if n in asked or og_problems(n)]
    for n in redo:
        (OG / f"{n}.jpg").write_bytes(encode(preview(n), n))
    gone = [f.name for f in sorted(OG.glob("*")) if f.name not in {f"{n}.jpg" for n in names}]
    for name in gone:
        (OG / name).unlink()
    icons = "icons" in asked or bool(icon_problems())
    if icons:
        write_icons()
    print(f"превью: {len(names)}, пересобрано: {len(redo)} ({', '.join(redo) or '—'}); лишних удалено: {len(gone)}; "
          f"иконки: {'пересобраны' if icons else 'сходятся'}")
    missing = [f"{page}: og:image на assets/og/{name}" for page, name in page_refs() if not (OG / name).is_file()]
    if missing:
        print("og:image страниц ведёт на несуществующее превью — прогони tools/site_pages.py:", *missing,
              sep="\n  ", file=sys.stderr)
        sys.exit(1)


def main():
    ap = argparse.ArgumentParser(description="Превью ссылок assets/og/*.jpg и иконки сайта из логотипа.")
    ap.add_argument("names", nargs="*", help="фото из assets/ (krabi или krabi.webp) или icons; без имён — "
                                             "только отсутствующие и не прошедшие проверку")
    ap.add_argument("--check", action="store_true", help="только проверить, ничего не писать")
    args = ap.parse_args()
    if args.check and args.names:
        ap.error("--check проверяет всё, имена с ним не указываются")
    names = og_names()
    missing = [n for n in names if not source(n).is_file()]
    if missing:
        sys.exit("нет исходника фото в assets/: " + ", ".join(f"{n}.webp" for n in missing))
    if args.check:
        bad = check(names)
        if bad:
            print("Превью или иконки не сходятся с фото и логотипом — прогони tools/share_images.py:", *bad,
                  sep="\n  ", file=sys.stderr)
            sys.exit(1)
        print(f"превью: {len(names)}, иконки и manifest — сходятся")
        return
    asked = {Path(a).name.removesuffix(".webp") for a in args.names}
    unknown = sorted(asked - set(names) - {"icons"})
    if unknown:
        sys.exit(f"нет таких фото у туров и главной: {', '.join(unknown)}")
    build(names, asked)


if __name__ == "__main__":
    main()
