#!/usr/bin/env python3
"""Цены из каталога CRM в блок PRICES файла data.js.

Цены и варианты туров меняют в CRM: Админка → Каталог экскурсий → карточка позиции → блок «На сайте». CRM отдаёт
открытую выгрузку {"version", "tours": {тур: [{ru, en, a, c, o[, x]}]}, "problems": {тур: текст}}; скрипт переносит её
в блок между метками /* PRICES: BEGIN … */ и /* PRICES: END */ (тур на строку, ключи ru, en, a, c, o, x, m) и пишет новое
?v= у style.css, app.js и data.js во всех русских страницах. Дальше — tools/site_pages.py (цены в страницах, en/).

Правила:
- Строгая схема выгрузки: только version, tours, problems; вариант — только ru, en, a, c, o, x; a — целое
  1…1 000 000, c — целое того же диапазона или null, o — 0…999, x — 1 или нет; подписи 1–120 знаков без служебных
  символов, < > " \\ `, «/*» и «*/»; id тура — [a-z0-9-]{1,60}. Нарушение — код 1, ничего не записано.
- Ручные варианты ("m": 1) скрипт не трогает: остаются байт в байт. Порядок на карточке — o, затем подпись RU.
- Тур из problems, тур без вариантов в выгрузке (все связи в CRM сняты) и тур, где подпись CRM-варианта совпала с
  подписью ручного, — остаются как есть и называются в сводке (problems, unlinked); остальные туры пишутся.
  Тур выгрузки, которого нет в data.js (window.TOURS), — предупреждение и пропуск.
- Подозрительный тур (решение по туру целиком): a или c варианта изменились больше чем вдвое; «от» тура (самый
  дешёвый вариант без x, ручные тоже) изменилось больше чем вдвое — так ловится и снятие x; детская больше взрослой
  того же варианта (равна — норма), в том числе «уточните» → число; добавленный вариант с a вне [наименьшая / 2,
  наибольшая × 2] прежних a тура без x (ручные тоже) или с c вне того же диапазона прежних детских; переименование
  (пара «убран, добавлен» за запуск с тем же o, при неоднозначности — с той же подписью EN) — как изменение цены
  этой пары; в туре есть удаление, а за запуск убрано больше 5 CRM-вариантов или больше 20 % CRM-вариантов сайта, или
  блок ещё ни разу не публиковался из CRM («Версия CRM: —»). Ровно вдвое — не подозрительно; null ↔ число у детской —
  не скачок.
- «Версия CRM: —» держится, пока safe-запуск оставляет подозрительное: такой запуск пишет безопасное, но в заголовке
  оставляет «—»; версию ставит запуск без подозрительного или --mode all (ветка PR).
- Режимы: --mode safe — подозрительный тур остаётся целиком как был (все его изменения — только через PR), остальные
  пишутся; --mode all — всё; --check — без записи, код 1 и список, если блок не равен выгрузке.
- --branch data.js ветки PR: в сводке keep_branch — почему ветку PR не удалять, если подозрительного нет: выгрузка
  похожа на сбой (без туров или туров в ней меньше половины туров с CRM-вариантами в блоке ветки, без ветки — в блоке
  main); пусто — ветку можно удалить. branch_unlinked — туры, которые ветка меняет, а в CRM у них сняты все связи (их
  правка в ветке устарела: при сохранённой ветке — предупреждение в сводке и теле PR).
- Правило «подозрительно» то же у полосы статуса «На сайте» в CRM; общий набор случаев — тесты CRM.
- ?v= — «c» и первые 8 знаков sha256 записанного блока PRICES (не версии CRM): safe и all одной выгрузки дают разные
  ?v=. Версия CRM в заголовке блока — справка. Без изменений вариантов — ни одного файла.

Источник — переменная CRM_PRICES_URL (по умолчанию выгрузка CRM ниже) или --file путь.json; не больше 1 МБ, 15 с.
Сводка — --summary путь.json и текст в $GITHUB_STEP_SUMMARY, если он задан.
Коды: 0 — записано или без изменений; 1 — данные или схема; 2 — сеть или ответ CRM (не 200, не JSON, больше 1 МБ,
дольше 15 с).
"""
import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True                    # импорт site_pages — без tools/__pycache__ в копии сайта
sys.path.insert(0, str(Path(__file__).resolve().parent))
import site_pages  # noqa: E402

ROOT = site_pages.ROOT
DEFAULT_URL = "https://sardb.alexai.company/api/v1/public/site-prices"
MAX_BYTES = 1_000_000
TIMEOUT = 15
PRICE_MAX = 1_000_000
SORT_MAX = 999
LABEL_MAX = 120
TOUR_RE = re.compile(r"[a-z0-9-]{1,60}")
HEX_RE = re.compile(r"[0-9a-f]{64}")
BAD_CATS = {"Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"}
BAD_CHARS = set('<>"\\`')
VARIANT_KEYS = ("ru", "en", "a", "c", "o", "x")
BLOCK_KEYS = VARIANT_KEYS + ("m",)
JUMP = 2
MASS_COUNT, MASS_SHARE = 5, 0.2
BEGIN, END = "/* PRICES: BEGIN", "/* PRICES: END */"
OPEN = "window.PRICES = {"
HEADER = ('/* PRICES: BEGIN — пишет tools/crm_prices.py из каталога CRM (Админка → Каталог экскурсий → «На сайте»). '
          'Варианты без "m" руками не править; "m": 1 — ручной вариант, скрипт его не трогает. a — взрослый, c — ребёнок '
          '(null — «уточните»; возраст — kidAge), o — порядок на карточке, x: 1 — не участвует в «от». '
          'Версия CRM (справка, ни с чем не сверяется): {version} */')
FIRST = "Версия CRM (справка, ни с чем не сверяется): — */"     # блок ещё ни разу не публиковался из CRM
V_RE = re.compile(r"(/(?:style\.css|app\.js|data\.js)\?v=)[A-Za-z0-9._-]+")


class DataError(Exception):
    """Код 1: выгрузка или блок не годятся."""


class FetchError(Exception):
    """Код 2: сеть или ответ CRM; code — HTTP-код ответа (None — сеть или таймаут)."""

    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code


def label_ok(s):
    return (isinstance(s, str) and 1 <= len(s) <= LABEL_MAX and s == s.strip() and "/*" not in s and "*/" not in s
            and not any(ch in BAD_CHARS or unicodedata.category(ch) in BAD_CATS for ch in s))


def is_int(v, low, high):
    return type(v) is int and low <= v <= high


def check_export(data):
    """Строгая схема выгрузки; нарушение — DataError со списком."""
    errors = []
    if not isinstance(data, dict) or set(data) != {"version", "tours", "problems"}:
        raise DataError("выгрузка — не объект ровно с полями version, tours, problems")
    if not (isinstance(data["version"], str) and HEX_RE.fullmatch(data["version"])):
        errors.append("version — не 64 знака hex")
    if not isinstance(data["tours"], dict) or not isinstance(data["problems"], dict):
        raise DataError("tours или problems — не объект")
    for tour, text in data["problems"].items():
        if not TOUR_RE.fullmatch(tour) or not isinstance(text, str) or not 1 <= len(text) <= 300 \
                or any(ch == "`" or unicodedata.category(ch) in BAD_CATS for ch in text):
            errors.append(f"problems: {tour[:70]!r} — не по схеме")
    for tour, variants in data["tours"].items():
        if not TOUR_RE.fullmatch(tour):
            errors.append(f"tours: id тура {tour[:70]!r} не по схеме")
            continue
        if not isinstance(variants, list) or not variants:
            errors.append(f"{tour}: варианты — не непустой список")
            continue
        seen = set()
        for n, v in enumerate(variants, 1):
            where = f"{tour}, вариант {n}"
            if not isinstance(v, dict) or not set(v) <= set(VARIANT_KEYS) or not {"ru", "en", "a", "c", "o"} <= set(v):
                errors.append(f"{where}: поля не ru, en, a, c, o[, x]")
                continue
            if not (label_ok(v["ru"]) and label_ok(v["en"])):
                errors.append(f"{where}: подпись не по правилам (1–{LABEL_MAX} знаков, без служебных символов, "
                              f"< > \" \\ `, «/*» и «*/»)")
            if not is_int(v["a"], 1, PRICE_MAX) or not (v["c"] is None or is_int(v["c"], 1, PRICE_MAX)):
                errors.append(f"{where}: цена не целое 1…{PRICE_MAX}")
            if not is_int(v["o"], 0, SORT_MAX) or ("x" in v and (type(v["x"]) is not int or v["x"] != 1)):
                errors.append(f"{where}: o не 0…{SORT_MAX} или x не 1")
            if v.get("ru") in seen:
                errors.append(f"{where}: подпись {v['ru']!r} дважды")
            seen.add(v.get("ru"))
    if errors:
        raise DataError("выгрузка не по схеме:\n  " + "\n  ".join(errors))


def get(url, limit, accept="application/json"):
    """Тело ответа CRM (до limit + 1 байт); не 200, сеть или таймаут — FetchError. Общее с tools/crm_reviews.py."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": accept}), timeout=TIMEOUT) as r:
            if r.status != 200:
                raise FetchError(f"CRM ответила {r.status}", r.status)
            return r.read(limit + 1)
    except urllib.error.HTTPError as e:
        raise FetchError(f"CRM ответила {e.code}", e.code) from None
    except (urllib.error.URLError, OSError) as e:
        raise FetchError(f"CRM не ответила: {type(e).__name__}") from None


def fetch(url, limit=MAX_BYTES):
    return _decode(get(url, limit), "ответ CRM", limit)


def _decode(body, what, limit=MAX_BYTES):
    if len(body) > limit:
        raise FetchError(f"{what} больше {limit // 1_000_000} МБ")
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        raise FetchError(f"{what} — не JSON") from None


def load_export(path):
    if path:
        try:
            body = Path(path).read_bytes()
        except OSError as e:
            raise FetchError(f"файл выгрузки не прочитан: {type(e).__name__}") from None
        return _decode(body, "файл выгрузки")
    return fetch(os.environ.get("CRM_PRICES_URL") or DEFAULT_URL)


# ── блок в data.js ───────────────────────────────────────────────────────

def read_block(js):
    """(начало блока, конец блока, {тур: варианты}, блок ещё не публиковался из CRM) текущего data.js."""
    begin = js.find(BEGIN)
    end = js.find(END, begin + 1)
    if begin < 0 or end < 0 or js.count(BEGIN) != 1:
        raise DataError("в data.js нет блока /* PRICES: BEGIN … */ … /* PRICES: END */ (или их несколько)")
    seg = js[begin:end]
    at = seg.find("\n" + OPEN)
    if at < 0:
        raise DataError("в блоке PRICES нет строки window.PRICES = {")
    try:
        block = json.loads(seg[at + len("\nwindow.PRICES = "):].rstrip().rstrip(";"))
    except ValueError as e:
        raise DataError(f"блок PRICES в data.js — не JSON: {e}") from None
    if not isinstance(block, dict) or not all(isinstance(vs, list) and all(isinstance(v, dict) and set(v) <= set(BLOCK_KEYS)
                                                                         for v in vs) for vs in block.values()):
        raise DataError("блок PRICES в data.js не по схеме: туры — списки вариантов с ключами ru, en, a, c, o, x, m")
    return begin, end + len(END), block, FIRST in seg


def render(block, version):
    """Текст блока: заголовок, тур на строку, метка конца. «/» внутри JSON — как «\\/»."""
    rows = []
    for tour, variants in block.items():
        vs = [{k: v[k] for k in BLOCK_KEYS if k in v} for v in variants]
        rows.append(f"  {json.dumps(tour)}: " + json.dumps(vs, ensure_ascii=False, separators=(", ", ": ")))
    body = "\n".join([OPEN, ",\n".join(rows), "};"]).replace("/", "\\/")
    return "\n".join([HEADER.format(version=version), body, END])


# ── слияние ──────────────────────────────────────────────────────────────

def jump(old, new):
    """Больше чем вдвое в любую сторону; ровно вдвое и null ↔ число — нет."""
    return bool(old) and bool(new) and (new > old * JUMP or old > new * JUMP)


def lowest(variants):
    """«от» тура: самый дешёвый вариант без x (ручные — тоже); нет — None."""
    prices = [v["a"] for v in variants if not v.get("x") and isinstance(v.get("a"), int) and v["a"] > 0]
    return min(prices) if prices else None


def same(a, b):
    return {k: a.get(k) for k in VARIANT_KEYS} == {k: b.get(k) for k in VARIANT_KEYS}


def _prices(variants, key):
    """Прежние цены тура для диапазона нового варианта: взрослые — без x, детские — все не null; ручные — тоже."""
    return [v[key] for v in variants if isinstance(v.get(key), int) and v[key] > 0 and not (key == "a" and v.get("x"))]


def in_range(value, prices):
    """value в [наименьшая / 2, наибольшая × 2]; прежних цен нет — да."""
    return not prices or min(prices) / JUMP <= value <= max(prices) * JUMP


def child_over(v):
    """Детская больше взрослой того же варианта (равна — норма)."""
    return v.get("c") is not None and v["c"] > v["a"]


def renames(before, after):
    """Переименования за запуск: {новая подпись: прежний вариант} — пара «убран, добавлен» с тем же o, при
    неоднозначности — с той же подписью EN. Не сопоставилось — вариант новый."""
    left, out = [ru for ru in before if ru not in after], {}
    for ru, v in after.items():
        if ru in before or not left:
            continue
        same_o = [g for g in left if before[g].get("o") == v["o"]]
        pick = same_o if len(same_o) == 1 else [g for g in (same_o or left) if before[g].get("en") == v["en"]]
        if len(pick) == 1:
            out[ru] = before[pick[0]]
            left.remove(pick[0])
    return out


def money(n):
    return "—" if n is None else f"{n:,}".replace(",", " ")


def _clean(v):
    return {k: v[k] for k in VARIANT_KEYS if k in v}


def _change(tour, ru, was, v):
    """(текст изменения варианта, скачок больше чем вдвое)."""
    if was.get("a") != v["a"]:
        text = f"{tour} · {ru}: {money(was.get('a'))} → {money(v['a'])} ฿"
    elif was.get("c") != v["c"]:
        text = f"{tour} · {ru}: детская {money(was.get('c'))} → {money(v['c'])} ฿"
    else:
        text = f"{tour} · {ru}: подпись EN, порядок или «от»"
    return text, jump(was.get("a"), v["a"]) or jump(was.get("c"), v["c"])


def plan(block, export, site_ids, first=False):
    """{тур: (варианты после «all», подозрителен ли тур)} по турам с изменениями и сводка. Ручные — как есть; порядок —
    o, затем подпись. first — блок ещё не публиковался из CRM: любое удаление подозрительно."""
    crm_total = sum(1 for vs in block.values() for v in vs if not v.get("m"))
    summary = {"problems": {}, "unlinked": [], "skipped": [],
               "manual": [f"{t} · {v['ru']}" for t, vs in block.items() for v in vs if v.get("m")]}
    tours, removed = {}, 0
    for tour in list(block) + [t for t in export["tours"] if t not in block]:
        old = block.get(tour, [])
        if tour in export["problems"]:
            summary["problems"][tour] = export["problems"][tour]
            continue
        if tour not in export["tours"]:
            if any(not v.get("m") for v in old):
                summary["unlinked"].append(tour)
            continue
        if tour not in site_ids:
            summary["skipped"].append(tour)
            continue
        manual = [v for v in old if v.get("m")]
        before = {v["ru"]: v for v in old if not v.get("m")}
        after = {v["ru"]: _clean(v) for v in export["tours"][tour]}
        hit = sorted(set(after) & {v["ru"] for v in manual})
        if hit:
            summary["problems"][tour] = f"подпись «{hit[0]}» у CRM-варианта и у ручного — смените подпись в CRM"
            continue
        changes, bad = [], False
        base_a, base_c, renamed = _prices(old, "a"), _prices(old, "c"), renames(before, after)
        for ru, v in after.items():
            was = before.get(ru)
            if was is None and ru in renamed:
                was = renamed[ru]
                changes.append(f"{tour} · {ru}: вместо «{was['ru']}», {money(was.get('a'))} → {money(v['a'])} ฿")
                bad = bad or jump(was.get("a"), v["a"]) or jump(was.get("c"), v["c"]) or child_over(v)
            elif was is None:
                changes.append(f"{tour} · {ru}: добавлен, {money(v['a'])} ฿")
                bad = (bad or not in_range(v["a"], base_a) or (v["c"] is not None and not in_range(v["c"], base_c))
                       or child_over(v))
            elif not same(was, v):
                text, jumped = _change(tour, ru, was, v)
                changes.append(text)
                bad = bad or jumped or child_over(v)
        gone = [ru for ru in before if ru not in after]
        changes += [f"{tour} · {ru}: убран" for ru in gone]
        if not changes:
            continue
        new = sorted(manual + list(after.values()), key=lambda v: (v["o"], v["ru"]))
        if jump(lowest(old), lowest(new)):
            bad = True
            changes.append(f"{tour}: «от» {money(lowest(old))} → {money(lowest(new))} ฿")
        removed += len(gone)
        tours[tour] = {"new": new, "bad": bad, "changes": changes, "gone": bool(gone)}
    mass = removed > MASS_COUNT or (crm_total and removed > crm_total * MASS_SHARE) or (first and removed > 0)
    for t in tours.values():
        t["bad"] = t["bad"] or (bool(mass) and t["gone"])
    summary["changes"] = [c for t in tours.values() if not t["bad"] for c in t["changes"]]
    summary["suspicious"] = [c for t in tours.values() if t["bad"] for c in t["changes"]]
    summary["changed_tours"] = sorted(k for k, t in tours.items() if not t["bad"])
    summary["suspicious_tours"] = sorted(k for k, t in tours.items() if t["bad"])
    return {k: (t["new"], t["bad"]) for k, t in tours.items()}, summary


def branch_block(path):
    """Блок PRICES ветки PR: None — ветки нет; «?» — файл не читается (ветку тогда не трогаем)."""
    if not path:
        return None
    try:
        return read_block(Path(path).read_text(encoding="utf-8"))[2]
    except (OSError, ValueError, DataError):
        return "?"


def keep_branch(export, block, branch):
    """Почему ветку PR не удалять, когда подозрительного нет; пусто — удалять (PR закрывается). Держим только при
    признаке сбоя выгрузки — относительном: тур без связей CRM больше не ведёт, его правка в ветке устарела."""
    if branch == "?":
        return "блок цен ветки не читается"
    if not export["tours"]:
        return "выгрузка CRM без туров — похоже на сбой"
    ref = branch if isinstance(branch, dict) else block
    crm = [t for t, vs in ref.items() if any(not v.get("m") for v in vs)]
    have = len(set(export["tours"]) | set(export["problems"]))
    if have * 2 < len(crm):
        return f"в выгрузке CRM {have} туров из {len(crm)} — похоже на сбой"
    return ""


def branch_unlinked(summary, block, branch):
    """Туры, которые ветка меняет, а в CRM у них сняты все связи."""
    if not isinstance(branch, dict):
        return []
    return sorted(t for t in summary["unlinked"] if branch.get(t) != block.get(t))


def merged(block, result, mode):
    """Новый блок: туры с изменениями — из result; в safe подозрительный тур остаётся как был."""
    take = (lambda t: mode == "all" or not result[t][1])
    new = {t: result[t][0] if t in result and take(t) else vs for t, vs in block.items()}
    new.update({t: vs for t, (vs, _) in result.items() if t not in new and take(t)})
    return {t: vs for t, vs in new.items() if vs}


def pages():
    return sorted([*ROOT.glob("*.html"), *(ROOT / "tour").glob("*.html")])


def set_version(v):
    """?v= у style.css, app.js и data.js во всех русских страницах (английские пишет tools/site_pages.py)."""
    for page in pages():
        html = page.read_text(encoding="utf-8")
        fresh = V_RE.sub(lambda m: m.group(1) + v, html)
        if fresh != html:
            page.write_text(fresh, encoding="utf-8", newline="\n")


def write_summary(path, text, summary):
    """Сводка: текст в вывод и в $GITHUB_STEP_SUMMARY, JSON — в path (если задан)."""
    print(text)
    if path:
        Path(path).write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("```\n" + text + "\n```\n")


def report(summary, wrote, mode, version, v):
    lines = [f"Цены из CRM ({mode}): " + (f"записано, ?v={v}" if wrote else "без изменений")]
    for title, key in (("Изменено", "changes"), ("Подозрительно — только через PR", "suspicious")):
        if summary[key]:
            lines.append(f"{title}:")
            lines += [f"  {x}" for x in summary[key]]
    if summary["problems"]:
        lines.append("Туры с проблемой — на сайте как есть:")
        lines += [f"  {t}: {p}" for t, p in summary["problems"].items()]
    if summary["unlinked"]:
        lines.append("Туры без связей в CRM — на сайте прежние цены: " + ", ".join(summary["unlinked"]))
    if summary["skipped"]:
        lines.append("Туры из CRM, которых нет на сайте (пропущены): " + ", ".join(summary["skipped"]))
    lines.append(f"На сайте без позиции CRM: {len(summary['manual'])} — " + ", ".join(summary["manual"]))
    lines.append(f"Версия CRM: {version}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Цены из каталога CRM в блок PRICES data.js и ?v= страниц.")
    ap.add_argument("--file", help="выгрузка из файла вместо CRM_PRICES_URL")
    ap.add_argument("--mode", choices=("safe", "all"), default="safe")
    ap.add_argument("--check", action="store_true", help="только проверить: код 1, если блок не равен выгрузке")
    ap.add_argument("--summary", help="сводка JSON в этот файл")
    ap.add_argument("--branch", help="data.js ветки PR: решение keep_branch в сводке")
    args = ap.parse_args()
    try:
        export = load_export(args.file)
        check_export(export)
        js = (ROOT / "data.js").read_text(encoding="utf-8")
        begin, end, block, first = read_block(js)
        site_ids = {t["id"] for t in site_pages.load_tours()}
        result, summary = plan(block, export, site_ids, first)
        branch = branch_block(args.branch)
        summary["keep_branch"] = keep_branch(export, block, branch)
        summary["branch_unlinked"] = branch_unlinked(summary, block, branch)
    except FetchError as e:
        print(f"Цены из CRM не получены: {e}. Ничего не записано.", file=sys.stderr)
        sys.exit(2)
    except DataError as e:
        print(f"Цены из CRM не записаны: {e}", file=sys.stderr)
        sys.exit(1)
    mode = "all" if args.check else args.mode
    new_block = merged(block, result, mode)
    wrote, v = False, None
    if args.check:
        if new_block != block:
            print("Блок PRICES не равен выгрузке CRM:", report(summary, False, "check", export["version"], None),
                  sep="\n", file=sys.stderr)
            sys.exit(1)
    elif new_block != block:
        # До первой публикации и с подозрительным, оставленным в PR, — заголовок с «—»: удержанное удаление и дальше
        # подозрительно, пока его не примет человек (слив ветки PR, --mode all) или CRM не уберёт подозрительное
        keep_first = first and args.mode == "safe" and summary["suspicious_tours"]
        text = render(new_block, "—" if keep_first else export["version"])
        v = "c" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
        (ROOT / "data.js").write_text(js[:begin] + text + js[end:], encoding="utf-8", newline="\n")
        set_version(v)
        wrote = True
    text = report(summary, wrote, "check" if args.check else args.mode, export["version"], v)
    write_summary(args.summary, text, {**summary, "wrote": wrote, "v": v, "version": export["version"],
                                       "manual_count": len(summary["manual"])})


if __name__ == "__main__":
    main()
