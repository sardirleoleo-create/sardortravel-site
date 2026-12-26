# Сайт sardortravel.com — фото и туры

- Сменил или добавил любое фото в `assets/` (тур, афиша, направление) — из корня сайта `python3 tools/img_variants.py ИМЯ.webp`; если это фото шапки тура или новый тур — затем `python3 tools/hero_preload.py`.
- Перед коммитом — оба с `--check`: код 0 — всё сходится, код 1 — список того, что поправить.
- Строку `<link rel="preload" as="image">` в `tour/*.html` руками не копировать и не править: её ставит и убирает `tools/hero_preload.py` по размеру фото.
- `og:image` страницы тура — то же фото, что `img` тура в `data.js`; `hero_preload.py --check` это сверяет.
