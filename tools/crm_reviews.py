#!/usr/bin/env python3
"""Отзывы из CRM: reviews.json, фото отзывов assets/rv/ и блок чисел REVIEWS файла data.js.

Отзывы разбирают в CRM: Админка → «Отзывы из чата» (кандидаты из чата гостей, «На сайт», текст, фото, туры, закреп).
CRM отдаёт открытую выгрузку {"version", "enabled", "chat_total", "reviews", "files"}; скрипт переносит её на сайт:
- reviews.json — массив записей в формате окна чата (tgMsg в app.js), по записи на строку;
- assets/rv/<msg_id>-<sha8>.webp и a-<sha8>.webp — фото, кадры видео и фото профиля; недостающие качаются из CRM
  (<адрес выгрузки>/files/<имя>, до 4 одновременно — у ручки CRM предел 8; ответ 5xx, таймаут или сеть — ещё до двух
  попыток с паузой; окончательный отказ отменяет очередь), лишние удаляются;
- блок между /* REVIEWS: BEGIN … */ и /* REVIEWS: END */ в data.js: REV_CHAT_TOTAL, REV_COUNT (по полю k записанного
  набора), REV_TOTAL, REV_VER (8 знаков sha256 reviews.json — для ?v=) и REV_CRM (версия выгрузки: по ней CRM видит,
  дошло ли до сайта);
- ?v= у style.css, app.js и data.js во всех русских страницах — «r» и 8 знаков sha256 записанного data.js (у цен —
  «c», значения не пересекаются; одно значение на всех страницах держит site_pages.py, английские пишет он же).

Правила:
- Строгая схема: ключи ровно version, enabled, chat_total, reviews, files; запись — i n c l a t r x k [p] [g]; i уникален
  1…10⁹; n 1–60 и x 1–4 000 знаков без служебных символов (в x можно перевод строки); c 0–6; l — 1 знак; a — 0 или
  a-<8 hex>.webp; t — ISO с Z; r — до 10 строк до 16 знаков с числом в конце; k — до 3 id [a-z0-9-]{1,60}; p 1–99;
  g.w 1–2 000, g.h 1–4 000, g.t — 1–10 плиток [x, y, w, h, 0|"m:ss"|"v", <msg_id>-<8 hex>.webp]; каждое имя файла из
  записей есть в files и наоборот; chat_total ≥ числа записей. Нарушение — код 1, ничего не записано.
- enabled: false — «показ отзывов выключен в CRM», код 0, ни одного файла (сайт остаётся на прежних отзывах).
- reviews пуст при enabled: true — код 1 «похоже на сбой выгрузки» (и на первой публикации: З7 #13349).
- Тур не с сайта (нет в window.TOURS) убирается из записи и называется в сводке.
- Файл: до 1 МБ, sha256 = files[имя], сигнатура RIFF….WEBP, Pillow открыл и проверил, стороны до 2 000 px. Сначала всё
  качается во временную папку, потом переносится: любой сбой — код 2 (сеть) или 1 (файл), ничего не записано.
- --prices-ref REF (шаг workflow — origin/main): блок PRICES в data.js должен совпасть с REF байт в байт, иначе код 1 —
  правки цен, оставшиеся в дереве после красного шага цен, не уйдут в main коммитом отзывов (З1 #13349).
- Без изменений — ни одного файла. --check — без записи: код 1 и список, если сайт не равен выгрузке.
- --legacy REF — откат к прежним отзывам сайта без CRM: блок REVIEWS из data.js коммита REF (до первой публикации из
  CRM — с массивами REVIEWS и TG_MSGS), reviews.json и assets/rv удаляются, новое ?v=. Сеть не нужна.

Источник — CRM_REVIEWS_URL (по умолчанию — тот же хост CRM, что у цен: tools/crm_prices.py) или --file путь.json;
выгрузка до 5 МБ, 15 с. Сводка — --summary путь.json и текст в $GITHUB_STEP_SUMMARY.
Коды: 0 — записано или без изменений; 1 — данные, схема или файл; 2 — сеть или ответ CRM.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import crm_prices  # noqa: E402
import site_pages  # noqa: E402
from crm_prices import TOUR_RE, DataError, FetchError, is_int, set_version, write_summary  # noqa: E402

ROOT = site_pages.ROOT
RV = ROOT / "assets" / "rv"
DEFAULT_URL = crm_prices.DEFAULT_URL.rsplit("/", 1)[0] + "/site-reviews"     # один адрес CRM на сайт (З12б)
MAX_EXPORT = 5_000_000
MAX_FILE = 1_000_000
MAX_SIDE = 2000
AT_ONCE = 4             # файлов одновременно: половина предела открытой ручки CRM (FILES_AT_ONCE = 8, сверх — 503)
TRIES = 3               # попыток на запрос при 5xx, таймауте и сети; 4xx — сразу отказ
PAUSE = 2               # пауза перед повтором, секунд (растёт: 2, 4)
KEYS = {"version", "enabled", "chat_total", "reviews", "files"}
ENTRY = {"i", "n", "c", "l", "a", "t", "r", "x", "k"}
HEX64 = re.compile(r"[0-9a-f]{64}")
AVA_RE = re.compile(r"a-[0-9a-f]{8}\.webp")
TILE_RE = re.compile(r"[0-9]{1,10}-[0-9a-f]{8}\.webp")
TIME_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
DUR_RE = re.compile(r"[0-9]{1,3}:[0-5][0-9]")
REACT_RE = re.compile(r".{1,15}[0-9]")
BAD_CATS = {"Cc", "Zl", "Zp", "Cs", "Co"}
BEGIN, END = "/* REVIEWS: BEGIN", "/* REVIEWS: END */"
HEADER = ("/* REVIEWS: BEGIN — пишет tools/crm_reviews.py из CRM (Админка → Отзывы из чата). Руками не править. "
          "REV_CHAT_TOTAL — принятых отзывов в чате, REV_COUNT — отзывов на сайте по турам, REV_TOTAL — на сайте всего, "
          "REV_VER — версия reviews.json (для ?v=), REV_CRM — версия выгрузки CRM (по ней CRM видит, дошло ли). */")


def text_ok(s, low, high, newline=False):
    return (isinstance(s, str) and low <= len(s) <= high and s.strip() != ""
            and not any((ch != "\n" or not newline) and unicodedata.category(ch) in BAD_CATS for ch in s))


def _tile_ok(t):
    return (isinstance(t, list) and len(t) == 6 and all(is_int(x, 0, 4000) for x in t[:4])
            and (t[4] == 0 or t[4] == "v" or (isinstance(t[4], str) and DUR_RE.fullmatch(t[4])))
            and isinstance(t[5], str) and TILE_RE.fullmatch(t[5]))


def entry_errors(e):
    if not isinstance(e, dict):
        return ["запись — не объект"]
    i = e.get("i")
    where = f"отзыв {i}" if is_int(i, 1, 10 ** 9) else "отзыв без номера"
    extra = set(e) - ENTRY - {"p", "g"}
    if set(e) & ENTRY != ENTRY or extra:
        return [f"{where}: ключи не по схеме ({', '.join(sorted(map(str, extra))) or 'нет обязательных'})"]
    bad = []
    checks = (("i", is_int(i, 1, 10 ** 9)), ("n", text_ok(e["n"], 1, 60)), ("x", text_ok(e["x"], 1, 4000, True)),
              ("c", is_int(e["c"], 0, 6)), ("l", isinstance(e["l"], str) and len(e["l"]) == 1),
              ("a", e["a"] == 0 or (isinstance(e["a"], str) and AVA_RE.fullmatch(e["a"]))),
              ("t", isinstance(e["t"], str) and TIME_RE.fullmatch(e["t"])),
              ("r", isinstance(e["r"], list) and len(e["r"]) <= 10
               and all(isinstance(x, str) and REACT_RE.fullmatch(x) for x in e["r"])),
              ("k", isinstance(e["k"], list) and len(e["k"]) <= 3
               and all(isinstance(x, str) and TOUR_RE.fullmatch(x) for x in e["k"]) and len(set(e["k"])) == len(e["k"])),
              ("p", "p" not in e or is_int(e["p"], 1, 99)))
    bad += [f"{where}: поле {k} не по схеме" for k, ok in checks if not ok]
    if "g" in e:
        g = e["g"]
        if not (isinstance(g, dict) and set(g) == {"w", "h", "t"} and is_int(g["w"], 1, 2000) and is_int(g["h"], 1, 4000)
                and isinstance(g["t"], list) and 1 <= len(g["t"]) <= 10 and all(_tile_ok(t) for t in g["t"])):
            bad.append(f"{where}: сетка g не по схеме")
    return bad


def names_of(e):
    out = [e["a"]] if isinstance(e.get("a"), str) else []
    return out + [t[5] for t in (e.get("g") or {}).get("t", [])]


def check_export(data):
    if not isinstance(data, dict):
        raise DataError("выгрузка — не объект")
    if data.get("enabled") is False and set(data) == {"version", "enabled"}:
        if not (isinstance(data["version"], str) and HEX64.fullmatch(data["version"])):
            raise DataError("version — не 64 знака hex")
        return
    if set(data) != KEYS or data["enabled"] is not True:
        raise DataError("выгрузка — не объект ровно с полями version, enabled, chat_total, reviews, files")
    errors = []
    if not (isinstance(data["version"], str) and HEX64.fullmatch(data["version"])):
        errors.append("version — не 64 знака hex")
    if not isinstance(data["reviews"], list) or not isinstance(data["files"], dict):
        raise DataError("reviews — не список или files — не объект")
    if not is_int(data["chat_total"], len(data["reviews"]), 10 ** 6):
        errors.append("chat_total — не целое или меньше числа отзывов")
    seen, used = set(), set()
    for e in data["reviews"]:
        errors += entry_errors(e)
        if isinstance(e, dict):
            if e.get("i") in seen:
                errors.append(f"отзыв {e.get('i')}: номер повторяется")
            seen.add(e.get("i"))
            if not entry_errors(e):
                used |= set(names_of(e))
    files = data["files"]
    for name, sha in files.items():
        if not ((AVA_RE.fullmatch(name) or TILE_RE.fullmatch(name)) and isinstance(sha, str) and HEX64.fullmatch(sha)):
            errors.append(f"files: {name[:40]!r} — не по схеме")
    if not errors and used != set(files):
        errors.append("files не совпадает с файлами отзывов: " + ", ".join(sorted(used ^ set(files))[:6]))
    if errors:
        raise DataError("; ".join(errors[:10]) + (f" и ещё {len(errors) - 10}" if len(errors) > 10 else ""))


def get(url, limit, accept="*/*"):
    """Ответ CRM с повтором: 5xx, таймаут или сеть — ещё до TRIES − 1 попыток с паузой; 4xx — сразу FetchError."""
    for n in range(1, TRIES + 1):
        try:
            return crm_prices.get(url, limit, accept)
        except FetchError as e:
            if n == TRIES or (e.code is not None and e.code < 500):
                raise
            time.sleep(PAUSE * n)


def load_export(args):
    if args.file:
        try:
            body = Path(args.file).read_bytes()
        except OSError as e:
            raise FetchError(f"файл выгрузки не прочитан: {type(e).__name__}") from None
    else:
        body = get(os.environ.get("CRM_REVIEWS_URL") or DEFAULT_URL, MAX_EXPORT, "application/json")
    return crm_prices._decode(body, "выгрузка", MAX_EXPORT)


def check_file(name, data, sha):
    """WEBP из выгрузки: размер, отпечаток, сигнатура, Pillow и стороны; иначе DataError."""
    if len(data) > MAX_FILE:
        raise DataError(f"файл {name} больше 1 МБ")
    if hashlib.sha256(data).hexdigest() != sha:
        raise DataError(f"файл {name}: отпечаток не совпал")
    if not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        raise DataError(f"файл {name}: не WEBP")
    from io import BytesIO
    from PIL import Image
    try:
        with Image.open(BytesIO(data), formats=["WEBP"]) as img:
            img.verify()
            size = img.size
    except Exception as e:  # noqa: BLE001 — любой отказ декодера — файл не годится
        raise DataError(f"файл {name}: картинка не читается ({type(e).__name__})") from None
    if max(size) > MAX_SIDE:
        raise DataError(f"файл {name}: сторона больше {MAX_SIDE} px")


def fetch_files(base, need, tmp):
    """Скачать недостающие файлы во временную папку (до AT_ONCE одновременно); первый окончательный сбой отменяет
    очередь (не скачанные не качаются) и поднимается — ничего не перенесено."""
    def one(item):
        name, sha = item
        data = get(f"{base}/files/{name}", MAX_FILE)
        check_file(name, data, sha)
        (tmp / name).write_bytes(data)
    with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
        futures = [pool.submit(one, item) for item in sorted(need.items())]
        try:
            for f in as_completed(futures):
                f.result()
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise


def read_block(js):
    begin = js.find(BEGIN)
    end = js.find(END, begin + 1)
    if begin < 0 or end < 0 or js.count(BEGIN) != 1:
        raise DataError("в data.js нет блока /* REVIEWS: BEGIN … */ … /* REVIEWS: END */ (или их несколько)")
    return begin, end + len(END)


def prices_block(js):
    begin, end = js.find(crm_prices.BEGIN), js.find(crm_prices.END)
    return js[begin:end] if begin >= 0 and end >= 0 else None


def data_js_at(ref, why):
    r = subprocess.run(["git", "show", f"{ref}:data.js"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise DataError(f"не прочитать data.js из {ref} — {why}")
    return r.stdout


def check_prices(js, ref):
    """З1: блок PRICES дерева = блоку PRICES ref (origin/main) байт в байт."""
    if prices_block(data_js_at(ref, "блок PRICES не сверен")) != prices_block(js):
        raise DataError(f"блок PRICES в data.js не совпадает с {ref} (правки цен в дереве) — отзывы не записаны")


def restore_legacy(ref):
    """--legacy: прежние отзывы сайта из блока REVIEWS коммита ref; reviews.json и assets/rv — удалить."""
    old_js = data_js_at(ref, "прежние отзывы не взять")
    b0, b1 = read_block(old_js)
    if "window.REVIEWS = [" not in old_js[b0:b1]:
        raise DataError(f"в {ref} блок REVIEWS без прежних отзывов — нужен коммит до первой публикации из CRM")
    js = (ROOT / "data.js").read_text(encoding="utf-8")
    begin, end = read_block(js)
    new_js = js[:begin] + old_js[b0:b1] + js[end:]
    (ROOT / "data.js").write_text(new_js, encoding="utf-8", newline="\n")
    (ROOT / "reviews.json").unlink(missing_ok=True)
    shutil.rmtree(RV, ignore_errors=True)
    set_version("r" + hashlib.sha256(new_js.encode("utf-8")).hexdigest()[:8])


def render_block(entries, data, ver):
    counts = {}
    for e in entries:
        for k in e["k"]:
            counts[k] = counts.get(k, 0) + 1
    return (HEADER + "\n" + f"window.REV_CHAT_TOTAL = {data['chat_total']};\n"
            + "window.REV_COUNT = " + json.dumps(dict(sorted(counts.items())), ensure_ascii=False) + ";\n"
            + f'window.REV_TOTAL = {len(entries)}; window.REV_VER = "{ver}"; window.REV_CRM = "{data["version"]}";\n'
            + END)


def render_json(entries):
    rows = [json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in entries]
    return "[\n" + ",\n".join(rows) + "\n]\n" if rows else "[]\n"


def plan(data, site_ids, old_entries):
    """(записи для сайта, сводка): туры не с сайта убраны; добавлено, снято, изменено — по номеру сообщения."""
    dropped, entries = {}, []
    for e in data["reviews"]:
        keep = [k for k in e["k"] if k in site_ids]
        for k in e["k"]:
            if k not in site_ids:
                dropped.setdefault(k, []).append(e["i"])
        entries.append({**e, "k": keep})
    old = {e.get("i"): e for e in old_entries if isinstance(e, dict)}
    new = {e["i"]: e for e in entries}
    summary = {"added": sorted(set(new) - set(old)), "removed": sorted(set(old) - set(new)),
               "changed": sorted(i for i in set(new) & set(old) if new[i] != old[i]),
               "dropped_tours": {k: v for k, v in sorted(dropped.items())}}
    return entries, summary


def report(summary, wrote, version):
    head = "Отзывы из CRM: " + ("записано" if wrote else "без изменений")
    lines = [head, f"Добавлено: {len(summary['added'])}, снято: {len(summary['removed'])}, изменено: "
                   f"{len(summary['changed'])}",
             f"Файлов скачано: {summary.get('downloaded', 0)}, удалено: {summary.get('deleted', 0)}"]
    if summary["dropped_tours"]:
        lines.append("Туры не с сайта (убраны из отзывов): " + ", ".join(
            f"{k} ({len(v)})" for k, v in summary["dropped_tours"].items()))
    lines.append(f"Версия CRM: {version}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Отзывы из CRM: reviews.json, assets/rv и блок REVIEWS data.js.")
    ap.add_argument("--file", help="выгрузка из файла вместо CRM_REVIEWS_URL")
    ap.add_argument("--check", action="store_true", help="только проверить: код 1, если сайт не равен выгрузке")
    ap.add_argument("--summary", help="сводка JSON в этот файл")
    ap.add_argument("--prices-ref", help="ref git, с которым блок PRICES data.js обязан совпасть (origin/main)")
    ap.add_argument("--legacy", metavar="REF", help="вернуть прежние отзывы сайта из блока REVIEWS коммита REF")
    args = ap.parse_args()
    base = (os.environ.get("CRM_REVIEWS_URL") or DEFAULT_URL).rstrip("/")
    try:
        if args.legacy:
            restore_legacy(args.legacy)
            write_summary(args.summary, f"Отзывы: прежние отзывы сайта из {args.legacy}, reviews.json и assets/rv "
                                        "удалены", {"legacy": args.legacy, "wrote": True})
            return
        data = load_export(args)
        check_export(data)
        if data["enabled"] is False:
            write_summary(args.summary, "Отзывы из CRM: показ отзывов выключен в CRM — сайт не тронут",
                          {"enabled": False, "wrote": False})
            return
        if not data["reviews"]:
            raise DataError("выгрузка пустая при включённом показе — похоже на сбой выгрузки, сайт не тронут")
        js = (ROOT / "data.js").read_text(encoding="utf-8")
        begin, end = read_block(js)
        if args.prices_ref:
            check_prices(js, args.prices_ref)
        old_path = ROOT / "reviews.json"
        try:
            old_entries = json.loads(old_path.read_text(encoding="utf-8")) if old_path.exists() else []
        except ValueError:
            old_entries = []
        entries, summary = plan(data, {t["id"] for t in site_pages.load_tours()}, old_entries)
        body = render_json(entries)
        ver = hashlib.sha256(body.encode("utf-8")).hexdigest()[:8]
        block = render_block(entries, data, ver)
        have = {p.name: p for p in RV.glob("*.webp")} if RV.is_dir() else {}
        need = {n: s for n, s in data["files"].items()
                if n not in have or hashlib.sha256(have[n].read_bytes()).hexdigest() != s}
        extra = sorted(set(have) - set(data["files"]))
        same = (old_path.exists() and old_path.read_text(encoding="utf-8") == body and js[begin:end] == block
                and not need and not extra)
        summary.update(downloaded=len(need), deleted=len(extra), version=data["version"], enabled=True)
        if args.check:
            if not same:
                print("Сайт не равен выгрузке CRM:", report(summary, False, data["version"]), sep="\n", file=sys.stderr)
                sys.exit(1)
            write_summary(args.summary, report(summary, False, data["version"]), {**summary, "wrote": False})
            return
        if same:
            write_summary(args.summary, report({**summary, "downloaded": 0, "deleted": 0}, False, data["version"]),
                          {**summary, "wrote": False})
            return
        with tempfile.TemporaryDirectory() as tmp:
            fetch_files(base, need, Path(tmp))
            RV.mkdir(parents=True, exist_ok=True)
            for name in need:
                shutil.move(str(Path(tmp) / name), str(RV / name))
        for name in extra:
            have[name].unlink()
        old_path.write_text(body, encoding="utf-8", newline="\n")
        new_js = js[:begin] + block + js[end:]
        (ROOT / "data.js").write_text(new_js, encoding="utf-8", newline="\n")
        set_version("r" + hashlib.sha256(new_js.encode("utf-8")).hexdigest()[:8])
    except FetchError as e:
        print(f"Отзывы из CRM не получены: {e}. Ничего не записано.", file=sys.stderr)
        sys.exit(2)
    except DataError as e:
        print(f"Отзывы из CRM не записаны: {e}", file=sys.stderr)
        sys.exit(1)
    write_summary(args.summary, report(summary, True, data["version"]), {**summary, "wrote": True})


if __name__ == "__main__":
    main()
