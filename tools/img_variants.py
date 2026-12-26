#!/usr/bin/env python3
"""Уменьшенные копии фото сайта и список размеров IMG_W в data.js.

Добавил или заменил фото в assets/ — запусти из корня сайта, назвав эти фото:
    python3 tools/img_variants.py krabi.webp similan.webp
Без имён — пережимаются все фото (новая версия Pillow даст новые байты у всех копий — так делать, только если нужно).
Проверка без записи — копии и IMG_W сходятся с фото (код выхода 1 и список, если нет):
    python3 tools/img_variants.py --check
Нужен Pillow (pip install Pillow). После него — python3 tools/hero_preload.py (предзагрузка фото шапки туров по
размеру фото), перед коммитом оба с --check.

Для каждого assets/*.webp (верхний уровень, без brand/ и подпапок):
- assets/thumb/ИМЯ.webp — короткая сторона 160 px (кружки направлений), если исходник больше;
- assets/w400/ИМЯ.webp и assets/w640/ИМЯ.webp — ширина 400 и 640 px (карточки и афиша), если исходник шире.
WebP, quality 78, method 6, без EXIF и прочих метаданных. Фото меньше 160 px по короткой стороне — без копий и без
записи в IMG_W: сайт покажет исходник. Копии, у которых больше нет исходника, удаляются. Кроме названных фото
пережимаются те, у кого копии нет или она не того размера (фото добавили, а имя не назвали).

Миниатюры есть у всех фото, хотя кружков направлений 12, а копии — и у hero-cheow-lan, которого нет в карточках:
правило одно на все фото, так новое направление или тур не останутся без копий.

В data.js блок между комментариями «IMG_W: сгенерировано tools/img_variants.py» и «/IMG_W» заменяется строкой
window.IMG_W = {"имя": [ширина, высота], …} (ключи по алфавиту, размеры — по заголовкам всех файлов). Повторный
прогон даёт тот же результат.

--check: размеры копий = расчёт по исходнику, средний цвет 8×8 копии = средний цвет 8×8 исходника (допуск
CHECK_TOL на канал), лишних копий нет, блок IMG_W в data.js = расчёт. Ловит фото, заменённое тем же размером без
прогона скрипта, — размеры такое не выдают. Не ловит замену картинкой того же шаблона, где разница только в надписи
(заглушки ph-*, афиша одного концерта в двух городах): по цвету 8×8 они одинаковы.
"""
import argparse
import json
import re
import sys
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    sys.exit("Нужен Pillow: pip install Pillow")

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
DATA_JS = ROOT / "data.js"
THUMB = 160
WIDTHS = (400, 640)  # те же ширины — COPY_W в app.js (меняются вместе)
FOLDERS = ("thumb",) + tuple(f"w{cw}" for cw in WIDTHS)
SAVE = {"quality": 78, "method": 6}
# средняя разница цвета 8×8 на канал (0–255), замер 25.12.2026: своя копия — до 1,2, другое фото того же размера — от 22
CHECK_TOL = 12
BEGIN = ("/* IMG_W: сгенерировано tools/img_variants.py — не править руками. Добавил или заменил фото в assets/ — "
         "прогони tools/img_variants.py ИМЯ.webp, затем tools/hero_preload.py (предзагрузка фото шапки туров); "
         "проверка — оба с --check */")
END = "/* /IMG_W */"
BLOCK_RE = re.compile(r"/\* IMG_W: сгенерировано tools/img_variants\.py.*?/\* /IMG_W \*/\n?", re.S)


def variants(w, h):
    """{папка: (ширина, высота)} копий для исходника w×h; пусто — фото слишком маленькое."""
    if min(w, h) <= THUMB:
        return {}
    k = THUMB / min(w, h)
    out = {"thumb": (max(THUMB, round(w * k)), max(THUMB, round(h * k)))}
    for cw in WIDTHS:
        if w > cw:
            out[f"w{cw}"] = (cw, max(1, round(h * cw / w)))
    return out


def head_size(path):
    """Ширина и высота по заголовку файла, без декодирования."""
    with Image.open(path) as im:
        return im.size


def plan():
    """{имя файла: {папка: размер}} по заголовкам всех assets/*.webp; фото без копий не входят."""
    out = {}
    for src in sorted(ASSETS.glob("*.webp")):
        todo = variants(*head_size(src))
        if todo:
            out[src.name] = todo
    return out


def img_w_block(todo):
    sizes = {Path(name).stem: list(head_size(ASSETS / name)) for name in todo}
    return BEGIN + "\nwindow.IMG_W = " + json.dumps(sizes, sort_keys=True, separators=(",", ":")) + ";\n" + END + "\n"


def copy_ok(name, folder, size):
    path = ASSETS / folder / name
    return path.is_file() and head_size(path) == size


def mean8(im):
    """Средний цвет 8×8: 192 байта RGB."""
    return im.convert("RGB").resize((8, 8), Image.BOX).tobytes()


def check(todo):
    """Список расхождений копий и IMG_W с фото; пусто — всё сходится. Ничего не пишет."""
    bad = []
    for name, want in todo.items():
        with Image.open(ASSETS / name) as im:
            ref = mean8(im)
        for folder, size in want.items():
            path = ASSETS / folder / name
            if not path.is_file():
                bad.append(f"{folder}/{name}: копии нет")
                continue
            with Image.open(path) as c:
                if c.size != size:
                    bad.append(f"{folder}/{name}: {c.size[0]}×{c.size[1]}, по исходнику {size[0]}×{size[1]}")
                    continue
                diff = sum(abs(a - b) for a, b in zip(ref, mean8(c))) / len(ref)
            if diff > CHECK_TOL:
                bad.append(f"{folder}/{name}: копия не от этого фото (цвет 8×8 расходится на {diff:.0f} > {CHECK_TOL})")
    for folder in FOLDERS:
        for f in sorted((ASSETS / folder).glob("*.webp")):
            if folder not in todo.get(f.name, {}):
                bad.append(f"{folder}/{f.name}: лишняя копия — исходника нет или он меньше копии")
    m = BLOCK_RE.search(DATA_JS.read_text(encoding="utf-8"))
    if not m or m.group(0).rstrip("\n") != img_w_block(todo).rstrip("\n"):
        bad.append("data.js: блок IMG_W не совпадает с размерами фото")
    return bad


def build(todo, names):
    """Пережать копии названных фото и тех, у кого копии нет или она не того размера; убрать лишние; IMG_W в data.js."""
    for folder in FOLDERS:
        (ASSETS / folder).mkdir(exist_ok=True)
    redo = [n for n, want in todo.items()
            if names is None or n in names or not all(copy_ok(n, f, s) for f, s in want.items())]
    for name in redo:
        with Image.open(ASSETS / name) as im:
            im.load()
            for folder, size in todo[name].items():
                im.resize(size, Image.LANCZOS).save(ASSETS / folder / name, "WEBP", **SAVE)
    gone = 0
    for folder in FOLDERS:
        for f in (ASSETS / folder).glob("*.webp"):
            if folder not in todo.get(f.name, {}):
                f.unlink()
                gone += 1
    text = DATA_JS.read_text(encoding="utf-8")
    block = img_w_block(todo)
    text = BLOCK_RE.sub(lambda m: block, text, count=1) if BLOCK_RE.search(text) else text.rstrip("\n") + "\n" + block
    DATA_JS.write_text(text, encoding="utf-8", newline="\n")
    print(f"фото с копиями: {len(todo)}; пережато: {len(redo)} ({', '.join(redo) or '—'}); "
          f"лишних копий удалено: {gone}; data.js — IMG_W обновлён")


def main():
    ap = argparse.ArgumentParser(description="Копии фото сайта (thumb, w400, w640) и IMG_W в data.js.")
    ap.add_argument("names", nargs="*", help="фото из assets/ (krabi или krabi.webp); без имён — все")
    ap.add_argument("--check", action="store_true", help="только проверить копии и IMG_W, ничего не писать")
    args = ap.parse_args()
    if args.check and args.names:
        ap.error("--check проверяет все фото, имена с ним не указываются")
    todo = plan()
    if args.check:
        bad = check(todo)
        if bad:
            print("Копии или IMG_W не сходятся с фото — прогони tools/img_variants.py с именами этих фото:",
                  *bad, sep="\n  ", file=sys.stderr)
            sys.exit(1)
        print(f"фото с копиями: {len(todo)} — копии и IMG_W сходятся")
        return
    names = None
    if args.names:
        names = {n if n.endswith(".webp") else n + ".webp" for n in (Path(a).name for a in args.names)}
        unknown = sorted(n for n in names if not (ASSETS / n).is_file())
        if unknown:
            sys.exit(f"нет таких фото в assets/: {', '.join(unknown)}")
    build(todo, names)


if __name__ == "__main__":
    main()
