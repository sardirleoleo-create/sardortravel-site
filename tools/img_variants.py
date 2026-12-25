#!/usr/bin/env python3
"""Уменьшенные копии фото сайта и список размеров IMG_W в data.js.

Добавил или заменил фото в assets/ — запусти из корня сайта:
    python3 tools/img_variants.py
Нужен Pillow (pip install Pillow).

Для каждого assets/*.webp (верхний уровень, без brand/ и подпапок):
- assets/thumb/ИМЯ.webp — короткая сторона 160 px (кружки направлений), если исходник больше;
- assets/w400/ИМЯ.webp и assets/w640/ИМЯ.webp — ширина 400 и 640 px (карточки и афиша), если исходник шире.
WebP, quality 78, method 6, без EXIF и прочих метаданных. Фото меньше 160 px по короткой стороне — без копий и без
записи в IMG_W: сайт покажет исходник. Копии, у которых больше нет исходника, удаляются.

В data.js блок между комментариями «IMG_W: сгенерировано tools/img_variants.py» и «/IMG_W» заменяется на
window.IMG_W = {"имя": [ширина, высота], …} (ключи по алфавиту). Повторный прогон даёт тот же результат.
"""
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
WIDTHS = (400, 640)
SAVE = {"quality": 78, "method": 6}
BEGIN = "/* IMG_W: сгенерировано tools/img_variants.py — не править руками. Добавил или заменил фото в assets/ — прогони tools/img_variants.py */"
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


def main():
    sizes, wanted = {}, {"thumb": set(), "w400": set(), "w640": set()}
    for src in sorted(ASSETS.glob("*.webp")):
        with Image.open(src) as im:
            im.load()
            w, h = im.size
            todo = variants(w, h)
            if not todo:
                continue
            sizes[src.stem] = [w, h]
            for folder, size in todo.items():
                (ASSETS / folder).mkdir(exist_ok=True)
                im.resize(size, Image.LANCZOS).save(ASSETS / folder / src.name, "WEBP", **SAVE)
                wanted[folder].add(src.name)
    for folder, names in wanted.items():
        for f in (ASSETS / folder).glob("*.webp") if (ASSETS / folder).is_dir() else ():
            if f.name not in names:
                f.unlink()
    block = BEGIN + "\nwindow.IMG_W = " + json.dumps(sizes, sort_keys=True, separators=(",", ":")) + ";\n" + END + "\n"
    text = DATA_JS.read_text(encoding="utf-8")
    text = BLOCK_RE.sub(lambda m: block, text, count=1) if BLOCK_RE.search(text) else text.rstrip("\n") + "\n" + block
    DATA_JS.write_text(text, encoding="utf-8")
    print(f"фото: {len(sizes)}, копий: {sum(len(v) for v in wanted.values())}; data.js — IMG_W обновлён")


if __name__ == "__main__":
    main()
