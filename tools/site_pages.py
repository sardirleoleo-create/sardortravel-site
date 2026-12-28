#!/usr/bin/env python3
"""Шапки страниц, английские страницы и sitemap по каталогу data.js.

Google и мессенджеры читают страницу без скриптов, поэтому заголовок, описание, каноническая ссылка, hreflang и превью
стоят прямо в коде страниц. Источник — data.js: в нём код (цена «от» — расчёт по PRICES, туры добавляет tour(), unit
ставится присваиванием), поэтому node его исполняет и отдаёт каталог скрипту; регулярки по тексту data.js тут не
годятся. Исполняется он в пустом контексте vm: без объектов node (window создаётся внутри), без eval и new Function,
окружение процесса — только PATH, 10 с на исполнение, наружу — только строка JSON. vm node — не песочница: доступ к
системе так закрыт, но data.js всё равно код с правами того, кто запускает скрипт, — чужую правку data.js смотри до
прогона. Из каталога скрипт берёт пути файлов: id и img тура — только [a-z0-9-]+ (как в tools/hero_preload.py), price —
целое от 0, иначе ошибка до записи. node дольше 60 с — остановлен, ошибка; текст ошибок из data.js печатается без
управляющих символов.

Что пишет скрипт (остальное в страницах — руками):
- русские index, catalog, afisha, reviews, favorites, 404 и tour/*: блок от <title> до og:type — title (у тура
  «{ru.name} — экскурсия от {цена} | Sardor Travel»), canonical, hreflang ru, en и x-default (у избранного и 404 их
  нет — там noindex), og:title, og:description = description, og:image — превью assets/og/ИМЯ.jpg с размерами, og:url,
  og:locale. Описание пишется только у каталога («{N} программ: … Цены от {мин. цена}.»), у остальных страниц оно
  ручное (og:description скрипт копирует из description). Строку предзагрузки фото шапки (её ставит
  tools/hero_preload.py) скрипт переносит как есть — сразу под og:image. У тура — цена в каждом «от N ฿» страницы и
  "price":N разметки; у index и catalog — статический список туров (для поисковика без скриптов);
- строки иконок (ico, SVG, apple-touch-icon, manifest) — у этих страниц, оферты и политики;
- en/: английская версия главной, каталога, афиши, отзывов, избранного и каждого тура со страницей — копия русской
  с английскими мета, разметкой TouristTrip и блоком <main> из полей en; шапку и подвал переводит app.js. Тур убрали
  из data.js — его en/tour/*.html удаляется;
- sitemap.xml целиком (пары RU/EN, у каждого адреса три xhtml:link; оферта и политика; без lastmod — повторный прогон
  даёт те же байты), в robots.txt — строку Disallow: /en/favorites; у ex/*/index.html — только og:image с размерами.

Тур есть в data.js, а tour/{id}.html нет — скрипт его называет; английской страницы, строки sitemap и строки в списке
главной у него нет (русскую страницу тура скрипт не создаёт: её копируют с другой и правят текст — CLAUDE.md сайта).
Страница tour/*.html без тура в data.js — названа и не тронута. Описание тура обязано быть полным: кончается на «Бронь
в Telegram.» и содержит «от {цена}» — иначе ошибка с именем страницы (поправь description руками). Ошибка у любой
страницы — скрипт её называет и ничего не пишет и не удаляет (английская копия сломанной страницы остаётся на месте).

Запуск из корня сайта (порядок с другими скриптами — CLAUDE.md сайта):
    python3 tools/site_pages.py
Проверка без записи — код 1 и список файлов, которые разошлись с data.js:
    python3 tools/site_pages.py --check
Нужен Node.js 18+ (команда node).
"""
import argparse
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://sardortravel.com"
NBSP = " "
HERO = "hero-cheow-lan"  # превью главной, разделов и /ex/
# Исполнение data.js (докстрока выше). Ошибку разбора (new vm.Script) печатаем с номером строки — код data.js тогда
# ещё не исполнялся; ошибку исполнения — только текстом, без stack: его формат data.js может подменить
NODE_JS = r"""'use strict';
const fs = require('fs'), vm = require('vm');
const fail = (m) => { process.stderr.write(String(m).slice(0, 1500)); process.exit(1); };
let script;
try { script = new vm.Script(fs.readFileSync(process.argv[1], 'utf8'), {filename: 'data.js'}); }
catch (e) { fail(String(e.stack).split('\n    at ')[0]); }  // место ошибки, без строк node
const ctx = vm.createContext(Object.create(null), {codeGeneration: {strings: false, wasm: false}});
let out;
try {
  vm.runInContext('var window = {};', ctx);
  script.runInContext(ctx, {timeout: 10000});
  out = vm.runInContext(`(() => {
    const pick = (l) => ({name: l.name, place: l.place, duration: l.duration, tag: l.tag, desc: l.desc, route: l.route});
    return JSON.stringify((window.TOURS || []).map((t) => ({id: t.id, img: t.img, price: t.price,
      unit: t.unit ? {ru: t.unit.ru, en: t.unit.en} : null, ru: pick(t.ru), en: pick(t.en)})));
  })()`, ctx, {timeout: 10000});
} catch (e) {
  let m = 'ошибка без текста';
  try { m = String(e); } catch (_) {}
  fail(m);
}
if (typeof out !== 'string') fail('каталог из data.js не собрался в строку JSON');
process.stdout.write(out);
"""
# разделы: страница → (путь RU, заголовок RU, заголовок EN, описание EN, h1 статического списка EN); те же заголовки
# и формулу заголовка тура ставит app.js (T.ru / T.en: title, title_catalog, title_afisha, title_rev, title_fav,
# title_nf, title_tour) — менять оба места (CLAUDE.md сайта)
SECTIONS = {
    "index": ("/", "Sardor Travel — экскурсии в Таиланде", "Sardor Travel — tours in Thailand",
              "Tours in Thailand: islands, jungle, jet skis, overnight trips in Phuket, Krabi, Phi Phi and Phang Nga. "
              "Book with a manager on Telegram, 24/7 support.", "Tours in Thailand"),
    "catalog": ("/catalog", "Все экскурсии в Таиланде — Sardor Travel", "All tours in Thailand — Sardor Travel", None,
                "All tours"),
    "afisha": ("/afisha", "Афиша концертов на Пхукете и в Паттайе — Sardor Travel",
               "Concerts in Phuket and Pattaya — Sardor Travel",
               "Concerts by Russian-speaking artists in Phuket and Pattaya: dates, venues, prices and tickets.", None),
    "reviews": ("/reviews", "Отзывы гостей — Sardor Travel", "Guest reviews — Sardor Travel",
                "Real guest reviews from the open Telegram chat «ПХУКЕТ | без переплат»: photos, videos and impressions "
                "of our tours.", None),
    "favorites": ("/favorites", "Избранное — Sardor Travel", "Saved — Sardor Travel", "Saved tours.", None),
    "404": ("/404", "Страница не найдена — Sardor Travel", None, None, None),
}
NOINDEX = {"favorites", "404"}  # noindex: без hreflang
LEGAL = ("oferta.html", "privacy.html")  # только строки иконок
ICONS = ('<link rel="icon" href="/favicon.ico" sizes="32x32">\n'
         '<link rel="icon" href="/assets/brand/favicon.svg" type="image/svg+xml">\n'
         '<link rel="apple-touch-icon" href="/apple-touch-icon.png">\n'
         '<link rel="manifest" href="/site.webmanifest">\n')
BLOCK_RE = re.compile(r'<title>.*?<meta property="og:type" content="website">\n', re.S)
DESC_RE = re.compile(r'<meta name="description" content="([^"]*)">')
PRELOAD_RE = re.compile(r'<link rel="preload" as="image"[^>]*>\n')
ICON_RE = re.compile(r'<link rel="(?:icon|apple-touch-icon|manifest)"[^>]*>\n')
PRICE_RE = re.compile(r"(?<!\w)от \d{1,3}(?:[  ]\d{3})*[  ]฿")
JSON_PRICE_RE = re.compile(r'"price":\d+')
LD_RE = re.compile(r'(<script type="application/ld\+json">)(.*?)(</script>)', re.S)
MAIN_RE = re.compile(r'<main id="main">.*?</main>', re.S)
LIST_RE = re.compile(r'(<main id="main"><div class="wrap section static"><h1>)([^<]*)(</h1>)<ul>.*?</ul>(</div></main>)',
                     re.S)
DATA_HREF_RE = re.compile(r'data-href="([^"]*)" href="[^"]*"')
OG_LINE_RE = re.compile(r'<meta property="og:image" content=')
EX_OG_RE = re.compile(r'<meta property="og:image" content="[^"]*">\n(?:<meta property="og:image:(?:width|height)" '
                      r'content="[^"]*">\n)*')
OG_SIZE = '<meta property="og:image:width" content="1200">\n<meta property="og:image:height" content="630">\n'
ROBOTS_LINE = "Disallow: /en/favorites"
FIX_HINT = ("Пока есть ошибки, скрипт ничего не пишет и не удаляет. Недостающую строку верни по образцу другой страницы "
            "того же вида (например, tour/krabi.html) и прогони снова.")
NAME_RE = re.compile(r"[a-z0-9-]+")  # id тура — имя tour/{id}.html, img — имя фото assets/{img}.webp
CTRL_RE = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")  # управляющие символы, кроме \n
NODE_TIMEOUT = 60


class PageError(Exception):
    pass


def esc(s):
    """Текст в атрибут или тело страницы: & < > " (апостроф и кавычки «» — как есть)."""
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def fmt(n):
    """Цена, как fmt() в app.js и код страниц: разряды и «฿» через неразрывный пробел — «2 800 ฿»."""
    return f"{n:,}".replace(",", NBSP) + NBSP + "฿"


def plural(n, forms):
    a, b = n % 10, n % 100
    return forms[0 if a == 1 and b != 11 else 1 if 2 <= a <= 4 and not 12 <= b <= 14 else 2]


def en_path(path):
    return "/en/" if path == "/" else "/en" + path


def printable(s):
    """Текст из data.js — в терминал без управляющих символов: data.js не перекрасит и не сотрёт вывод."""
    return CTRL_RE.sub("", s)


def catalog_problems(tours):
    """Ошибки полей, из которых скрипт собирает пути файлов и цены: id, img — [a-z0-9-]+, price — целое от 0."""
    if not isinstance(tours, list) or not all(isinstance(t, dict) for t in tours):
        return ["node вернул не список туров JSON (data.js подменил window.TOURS, Array.prototype.map или "
                "JSON.stringify)"]

    def field(t, key):
        return f"{key} {json.dumps(t.get(key), ensure_ascii=False)[:80]}"
    out = []
    for n, t in enumerate(tours, 1):
        bad = [key for key in ("id", "img") if not (isinstance(t.get(key), str) and NAME_RE.fullmatch(t[key]))]
        name = f"тур №{n}" + ("" if "id" in bad else f" ({t['id']})")
        out += [f"{name}: {field(t, key)} — только строчные латинские буквы, цифры и дефис" for key in bad]
        if type(t.get("price")) is not int or t["price"] < 0:
            out.append(f"{name}: {field(t, 'price')} — цена «от» целым числом от 0")
    return out


def load_tours():
    """Каталог из data.js исполнением в node: [{id, img, price, unit, ru, en}] в порядке window.TOURS."""
    try:
        out = subprocess.run(["node", "--disallow-code-generation-from-strings", "-e", NODE_JS, str(ROOT / "data.js")],
                             capture_output=True, text=True, timeout=NODE_TIMEOUT,
                             env={"PATH": os.environ.get("PATH", "")})
    except FileNotFoundError:
        sys.exit("Нужен Node.js 18+ (команда node): каталог считается исполнением data.js. Установи Node.js и запусти "
                 "снова.")
    except subprocess.TimeoutExpired:
        sys.exit(f"data.js исполнялся в node дольше {NODE_TIMEOUT} с, node остановлен — проверь последнюю правку "
                 "data.js (цикл без конца или ожидание). Ничего не записано и не удалено.")
    if out.returncode:
        sys.exit(f"data.js не исполнился в node — проверь последнюю правку data.js:\n{printable(out.stderr[-1500:])}")
    try:
        tours = json.loads(out.stdout)
    except ValueError:
        tours = None
    problems = catalog_problems(tours)
    if problems:
        sys.exit(printable("Каталог в data.js не годится — поправь data.js и запусти снова (ничего не записано и не "
                           "удалено):\n  " + "\n  ".join(problems)))
    return tours


def head(title, desc, path, pair, og, preload, locale, noindex):
    """Блок от <title> до og:type. desc — уже в виде атрибута (экранирован), pair — (путь RU, путь EN) или None."""
    url = SITE + path
    lines = [f"<title>{esc(title)}</title>", f'<meta name="description" content="{desc}">',
             ('<meta name="robots" content="noindex">' if noindex else "") + '<meta name="theme-color" content="#123C3A">',
             f'<link rel="canonical" href="{url}">']
    if pair:
        lines += [f'<link rel="alternate" hreflang="{lang}" href="{SITE}{p}">'
                  for lang, p in (("ru", pair[0]), ("en", pair[1]), ("x-default", pair[0]))]
    lines += [f'<meta property="og:title" content="{esc(title)}">', f'<meta property="og:description" content="{desc}">',
              f'<meta property="og:image" content="{SITE}/assets/og/{og}.jpg">']
    if preload:
        lines.append(preload.rstrip("\n"))
    lines += [OG_SIZE.rstrip("\n"), f'<meta property="og:url" content="{url}">',
              f'<meta property="og:locale" content="{locale}">', '<meta property="og:type" content="website">']
    return "\n".join(lines) + "\n"


def parts(text):
    """(описание как в странице, строка предзагрузки или None) из блока мета."""
    block = BLOCK_RE.search(text)
    if not block:
        raise PageError("нет блока мета от <title> до og:type")
    desc = DESC_RE.search(block.group(0))
    if not desc:
        raise PageError('нет <meta name="description">')
    pre = PRELOAD_RE.search(block.group(0))
    return desc.group(1), pre and pre.group(0)


def with_head(text, new):
    block = BLOCK_RE.search(text)
    return text[:block.start()] + new + text[block.end():]


def with_icons(text):
    """Строки иконок — на месте первой из прежних (ico, SVG, apple-touch-icon, manifest)."""
    m = ICON_RE.search(text)
    if not m:
        raise PageError('нет строки <link rel="icon">')
    text = ICON_RE.sub("", text)
    return text[:m.start()] + ICONS + text[m.start():]


def to_en(text):
    """Общее для английской копии: lang="en" и ссылки с data-href сразу на /en/… (без скриптов тоже)."""
    if '<html lang="ru">' not in text:
        raise PageError('нет <html lang="ru">')
    text = text.replace('<html lang="ru">', '<html lang="en">', 1)
    return DATA_HREF_RE.sub(lambda m: f'data-href="{m.group(1)}" href="{en_path(m.group(1))}"', text)


def tour_list(text, items, h1=None):
    m = LIST_RE.search(text)
    if not m:
        raise PageError("нет статического списка туров в <main>")
    return text[:m.start()] + m.group(1) + (esc(h1) if h1 else m.group(2)) + m.group(3) + "<ul>" + "".join(items) + \
        "</ul>" + m.group(4) + text[m.end():]


def ru_items(tours):
    return [f'<li><a href="/tour/{t["id"]}">{esc(t["ru"]["name"])}</a> — {esc(t["ru"]["place"])}, от {fmt(t["price"])}</li>'
            for t in tours]


def en_items(tours):
    return [f'<li><a href="/en/tour/{t["id"]}">{esc(t["en"]["name"])}</a> — {esc(t["en"]["place"])}, from '
            f'{fmt(t["price"])}</li>' for t in tours]


def catalog_desc(tours, en):
    n, low = len(tours), fmt(min(t["price"] for t in tours))
    if en:
        return (f"{n} tours: Phi Phi and Krabi islands, Similan, Phang Nga jungle, jet skis, shows, beach clubs, flights "
                f"and air tours to Bangkok, Malaysia and Singapore. Prices from {low}.")
    return (f"{n} {plural(n, ('программа', 'программы', 'программ'))}: острова Пхи-Пхи и Краби, Симиланы, джунгли "
            f"Пханг-Нга, гидроциклы, шоу, бич-клубы, полёты и авиатуры в Бангкок, Малайзию и Сингапур. Цены от {low}.")


def section(name, text, tours, listed):
    """(русская страница, английская или None) раздела."""
    path, ru_title, en_title, en_desc, en_h1 = SECTIONS[name]
    pair = None if name in NOINDEX else (path, en_path(path))
    desc, _ = parts(text)
    if name == "catalog":
        desc = esc(catalog_desc(tours, False))
    ru = with_icons(with_head(text, head(ru_title, desc, path, pair, HERO, None, "ru_RU", name in NOINDEX)))
    if name in ("index", "catalog"):
        ru = tour_list(ru, ru_items(listed))
    if not en_title:
        return ru, None
    desc_en = esc(catalog_desc(tours, True) if name == "catalog" else en_desc)
    en = to_en(with_head(ru, head(en_title, desc_en, en_path(path), pair, HERO, None, "en_US", name in NOINDEX)))
    if name in ("index", "catalog"):
        en = tour_list(en, en_items(listed), en_h1)
    return ru, en


def ru_title(t):
    return f"{t['ru']['name']} — экскурсия от {fmt(t['price'])} | Sardor Travel"


def en_title(t):
    return f"{t['en']['name']} — tour from {fmt(t['price'])} | Sardor Travel"


def en_desc(t):
    per = (t["unit"] or {}).get("en") or "per adult"
    return f"{t['en']['desc']} {t['en']['duration']}. From {fmt(t['price'])} {per}. Book on Telegram."


def tour_pages(t, text):
    """(русская страница, английская, ошибка описания или None) тура."""
    path, price = f"/tour/{t['id']}", fmt(t["price"])
    pair = (path, en_path(path))
    text = JSON_PRICE_RE.sub(f'"price":{t["price"]}', PRICE_RE.sub("от " + price, text))
    desc, pre = parts(text)
    plain = html.unescape(desc)
    problem = None if plain.endswith("Бронь в Telegram.") and f"от {price}" in plain else plain[-70:]
    ru = with_icons(with_head(text, head(ru_title(t), desc, path, pair, t["img"], pre, "ru_RU", False)))
    en = to_en(with_head(ru, head(en_title(t), esc(en_desc(t)), en_path(path), pair, t["img"], pre, "en_US", False)))
    ld = LD_RE.search(en)
    if not ld:
        raise PageError("нет разметки ld+json")
    data, l10n, url = json.loads(ld.group(2)), t["en"], SITE + en_path(path)
    if "itinerary" not in data or "offers" not in data:
        raise PageError("в разметке ld+json нет itinerary или offers")
    data.update(name=l10n["name"], description=l10n["desc"], touristType=l10n["tag"], url=url)
    data["itinerary"]["itemListElement"] = [{"@type": "ListItem", "position": i, "name": r}
                                            for i, r in enumerate(l10n["route"], 1)]
    data["offers"]["url"] = url
    dumped = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    en = en[:ld.start(2)] + dumped + en[ld.end(2):]
    main = (f'<main id="main"><div class="wrap section static"><h1>{esc(l10n["name"])}</h1><p>{esc(l10n["place"])} · '
            f'{esc(l10n["duration"])} · from {price}</p><p>{esc(l10n["desc"])}</p><ol>'
            + "".join(f"<li>{esc(r)}</li>" for r in l10n["route"]) + "</ol></div></main>")
    if not MAIN_RE.search(en):
        raise PageError('нет <main id="main">')
    en = MAIN_RE.sub(lambda m: main, en, count=1)
    return ru, en, problem


def sitemap(pairs):
    """Один <url> на строку: ручная приёмка считает адреса grep -c '<loc>'."""
    def links(ru, en):
        return "".join(f'<xhtml:link rel="alternate" hreflang="{lang}" href="{SITE}{p}"/>'
                       for lang, p in (("ru", ru), ("en", en), ("x-default", ru)))
    rows = [f"<url><loc>{SITE}{p}</loc>{links(ru, en)}</url>" for ru, en in pairs for p in (ru, en)]
    rows += [f"<url><loc>{SITE}/{name[:-5]}</loc></url>" for name in LEGAL]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
            + "\n".join(rows) + "\n</urlset>\n")


def robots(text):
    lines = text.splitlines()
    if ROBOTS_LINE in lines:
        return text
    at = lines.index("Disallow: /favorites") + 1 if "Disallow: /favorites" in lines else len(lines)
    return "\n".join(lines[:at] + [ROBOTS_LINE] + lines[at:]) + "\n"


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def plan(tours):
    """{файл: текст}, ошибки, предупреждения."""
    out, errors, warn = {}, [], []
    ids = {t["id"] for t in tours}
    listed = [t for t in tours if (ROOT / "tour" / f"{t['id']}.html").is_file()]
    no_page = [t["id"] for t in tours if t not in listed]
    if no_page:
        warn.append(("Туры из data.js без страницы tour/{id}.html — английской страницы, строки sitemap и строки в списке "
                     "главной у них нет (страницу копируют с другой, CLAUDE.md сайта):", no_page))
    alien = sorted(f"tour/{p.name}" for p in (ROOT / "tour").glob("*.html") if p.stem not in ids)
    if alien:
        warn.append(("Страницы туров без тура в data.js — не тронуты, в sitemap и en/ их нет:", alien))
    broken = []
    for name in SECTIONS:
        try:
            ru, en = section(name, read(f"{name}.html"), tours, listed)
        except PageError as e:
            errors.append(f"{name}.html: {e}")
            continue
        out[f"{name}.html"] = ru
        if en:
            out[f"en/{name}.html"] = en
    for t in listed:
        rel = f"tour/{t['id']}.html"
        try:
            ru, en, problem = tour_pages(t, read(rel))
        except PageError as e:
            errors.append(f"{rel}: {e}")
            continue
        out[rel], out[f"en/{rel}"] = ru, en
        if problem:
            broken.append(f"{rel}: …{problem}")
    if broken:
        errors.append("Описание тура неполное — должно кончаться на «Бронь в Telegram.» и содержать «от {цена}» (цена "
                      "«от» из data.js); поправь description в странице (og:description скрипт копирует из него):\n    "
                      + "\n    ".join(broken))
    for rel in LEGAL:
        try:
            out[rel] = with_icons(read(rel))
        except PageError as e:
            errors.append(f"{rel}: {e}")
    for page in sorted(ROOT.glob("ex/*/index.html")):
        rel = str(page.relative_to(ROOT))
        text = read(rel)
        if len(OG_LINE_RE.findall(text)) != 1 or not EX_OG_RE.search(text):
            errors.append(f"{rel}: нужна ровно одна строка og:image")
            continue
        out[rel] = EX_OG_RE.sub(lambda m: f'<meta property="og:image" content="{SITE}/assets/og/{HERO}.jpg">\n' + OG_SIZE,
                                text)
    pairs = [(SECTIONS[n][0], en_path(SECTIONS[n][0])) for n in ("index", "catalog", "afisha", "reviews")]
    pairs += [(f"/tour/{t['id']}", f"/en/tour/{t['id']}") for t in listed]
    out["sitemap.xml"] = sitemap(pairs)
    out["robots.txt"] = robots(read("robots.txt"))
    return out, errors, warn


def main():
    ap = argparse.ArgumentParser(description="Шапки страниц, английские страницы en/ и sitemap.xml по data.js.")
    ap.add_argument("--check", action="store_true", help="только проверить, ничего не писать")
    args = ap.parse_args()
    tours = load_tours()
    out, errors, warn = plan(tours)
    for title, items in warn:
        print(title, *items, sep="\n  ", file=sys.stderr)
    if errors:  # до записи и удаления: английская копия сломанной страницы не пропадёт, sitemap не поведёт в пустоту
        print(*errors, FIX_HINT, sep="\n", file=sys.stderr)
        sys.exit(1)
    changed = [rel for rel, text in out.items() if not (ROOT / rel).is_file() or read(rel) != text]
    extra = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "en").rglob("*.html")
                   if str(p.relative_to(ROOT)) not in out) if (ROOT / "en").is_dir() else []
    if args.check:
        if changed or extra:
            print("Страницы разошлись с data.js — прогони tools/site_pages.py:", *changed,
                  *(f"{rel} — лишняя: тура нет в data.js или у него нет страницы" for rel in extra), sep="\n  ",
                  file=sys.stderr)
            sys.exit(1)
    else:
        for rel in changed:
            (ROOT / rel).parent.mkdir(parents=True, exist_ok=True)
            (ROOT / rel).write_text(out[rel], encoding="utf-8", newline="\n")
        for rel in extra:
            (ROOT / rel).unlink()
    en_count = sum(rel.startswith("en/") for rel in out)
    done = "проверено, всё сходится" if args.check else (
        f"изменено файлов: {len(changed)}, удалено английских страниц: {len(extra)}")
    print(f"туров в data.js: {len(tours)}; английских страниц: {en_count}; адресов в sitemap: "
          f"{out['sitemap.xml'].count('<loc>')}; {done}")


if __name__ == "__main__":
    main()
