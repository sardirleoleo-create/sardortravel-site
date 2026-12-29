#!/usr/bin/env bash
# Публикация цен и отзывов из CRM — шаги workflow .github/workflows/crm-prices.yml (запуск из корня копии сайта, ветка main).
# Отдельным файлом: тесты гоняют эти же шаги на копии сайта с локальным голым репо вместо GitHub.
#
#   bash tools/crm_publish.sh prices — шаг «Цены из CRM»:
# 1. tools/crm_prices.py --mode safe: безопасные изменения цен → tools/site_pages.py → четыре проверки --check →
#    коммит «Цены из CRM: …» → пуш в main. Main ушёл вперёд — сброс на свежий origin/main и один повтор с начала;
#    второй отказ — красный шаг. Код 1 или 2 скрипта цен (схема, сеть) — красный шаг, ветку crm/prices не трогаем.
# 2. Подозрительный тур (правила — в tools/crm_prices.py) — ветка crm/prices от свежего main с --mode all, пуш с
#    force, только если дерево отличается от ветки на GitHub, PR человеку (тело файлом, пункты — блоком кода). На
#    свежем main изменений нет (PR уже слит) — PR не трогаем, шаг зелёный. GitHub отказал в PR — ссылка «Открыть PR»
#    в сводке, шаг зелёный. Подозрительного нет и шаг 1 с кодом 0 — ветка crm/prices удаляется (PR закрывается), кроме
#    признака сбоя выгрузки (keep_branch скрипта цен: без туров или туров меньше половины) — тогда ветка цела, причина в
#    сводке; если ветка меняет туры, у которых в CRM сняли связи, — предупреждение в сводке и в начале тела PR.
# В коммит идут только data.js, sitemap.xml и страницы *.html — то, что пишут скрипт цен и tools/site_pages.py; у отзывов
# ещё reviews.json и assets/rv/. Отметка «был пуш» ($RUNNER_TEMP/crm-pushed) ставит шаг цен (стирая прежнюю) и шаг
# отзывов (не стирая).
#   bash tools/crm_publish.sh reviews — шаг «Отзывы из CRM» (#13349), и после красного шага цен:
# 3. Свежий main без следов шага цен (checkout -f и clean: подозрительные цены красного шага не уйдут в main мимо PR,
#    З1) → tools/crm_reviews.py (блок PRICES сверяет с origin/main) → изменений нет — шаг зелёный; есть —
#    tools/site_pages.py → четыре проверки --check → коммит «Отзывы из CRM: +N −M ~K» → пуш в main. Main ушёл вперёд —
#    один повтор с начала, второй отказ — красный. Код 1 или 2 скрипта отзывов — красный шаг, ничего не коммитим.
#   bash tools/crm_publish.sh pages — шаг «Сборка Pages»:
# 4. Запрос сборки Pages — после пуша шага цен или отзывов или если последняя сборка Pages не с головы main и не идёт.
#    Отказ запроса или ответ не JSON — код в сводке, шаг красный (следующий запуск повторит).
# Данные CRM в команды попадают только через файлы (сводки скрипта цен), не через подстановки workflow.
set -euo pipefail

PY="${PYTHON:-python3}"
TMP="${RUNNER_TEMP:?нужен RUNNER_TEMP}"
REPO="${GITHUB_REPOSITORY:?нужен GITHUB_REPOSITORY}"
BRANCH="crm/prices"
SUMMARY="${GITHUB_STEP_SUMMARY:-/dev/null}"
PUSHED="$TMP/crm-pushed"

note() { printf '%s\n' "$*" | tee -a "$SUMMARY"; }
field() { "$PY" -c 'import json, sys; v = json.load(open(sys.argv[1]))[sys.argv[2]]; print(", ".join(v) if isinstance(v, list) else len(v) if isinstance(v, dict) else v)' "$1" "$2"; }
checks() { for t in img_variants share_images hero_preload site_pages; do "$PY" "tools/$t.py" --check; done; }
commit_build() {  # страницы по data.js, четыре проверки, коммит с сообщением $1
    "$PY" tools/site_pages.py
    checks
    git add -A -- data.js sitemap.xml '*.html'
    git commit -q -m "$1"
}
http_code() { grep -o 'HTTP [0-9][0-9][0-9]' "$1" | tail -1 | cut -d' ' -f2; }

pages() {
    git fetch -q origin main
    local head state need=0
    head="$(git rev-parse origin/main)"
    if [ -e "$PUSHED" ]; then
        need=1
    elif gh api "repos/$REPO/pages/builds/latest" > "$TMP/pages.json" 2> "$TMP/pages.err"; then
        state="$("$PY" -c 'import json, sys
try:
    d = json.load(open(sys.argv[1]))
    print("idle" if d.get("status") in ("built", "errored") and d.get("commit") != sys.argv[2] else "ok")
except (ValueError, AttributeError):
    print("idle")' "$TMP/pages.json" "$head")"
        [ "$state" = "idle" ] && need=1
    else
        need=1
    fi
    [ "$need" -eq 1 ] || { note "Сборка Pages не нужна: последняя — с головы main $head"; return 0; }
    if ! gh api -X POST "repos/$REPO/pages/builds" > "$TMP/build.json" 2> "$TMP/build.err"; then
        note "Сборка Pages не запрошена: код $(http_code "$TMP/build.err" || echo '—')"
        return 1
    elif ! "$PY" -c 'import json, sys; json.load(open(sys.argv[1]))' "$TMP/build.json" 2>/dev/null; then
        note "Сборка Pages не запрошена: код 2xx, ответ не JSON"
        return 1
    fi
    note "Сборка Pages запрошена: $head"
}

count() { "$PY" -c 'import json, sys; print(len(json.load(open(sys.argv[1]))[sys.argv[2]]))' "$1" "$2"; }
bot() {
    git config user.name "github-actions[bot]"
    git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
}

reviews() {
    bot
    local code
    for attempt in 1 2; do
        git fetch -q origin main
        git checkout -q -f -B main origin/main
        git clean -fdq
        set +e
        "$PY" tools/crm_reviews.py --summary "$TMP/reviews.json" --prices-ref origin/main
        code=$?
        set -e
        if [ "$code" -ne 0 ]; then
            note "Скрипт отзывов вернул код $code — сайт не тронут."
            return "$code"
        fi
        if git diff --quiet && [ -z "$(git status --porcelain -- reviews.json assets/rv)" ]; then
            return 0
        fi
        "$PY" tools/site_pages.py
        checks
        git add -A -- data.js reviews.json assets/rv sitemap.xml '*.html'
        git commit -q -m "Отзывы из CRM: +$(count "$TMP/reviews.json" added) −$(count "$TMP/reviews.json" removed) ~$(count "$TMP/reviews.json" changed)"
        if git push -q origin HEAD:main; then
            touch "$PUSHED"
            note "Отзывы из CRM — в main: $(git log -1 --format=%s)"
            return 0
        fi
        if [ "$attempt" -eq 2 ]; then
            note "Пуш отзывов в main отклонён дважды (main ушёл вперёд) — отзывы доделает следующий запуск."
            return 1
        fi
    done
}

case "${1:-}" in
    pages) pages; exit $? ;;
    reviews) reviews; exit $? ;;
    prices) ;;
    *) echo "запуск: crm_publish.sh prices | reviews | pages" >&2; exit 2 ;;
esac

bot
rm -f "$PUSHED"

# ── 1. безопасное — в main ──
branch=()
if git fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" 2>/dev/null; then
    git show "refs/remotes/origin/$BRANCH:data.js" > "$TMP/branch-data.js" 2>/dev/null || : > "$TMP/branch-data.js"
    branch=(--branch "$TMP/branch-data.js")
fi
safe=0
for attempt in 1 2; do
    git fetch -q origin main
    git checkout -q -B main origin/main
    set +e
    "$PY" tools/crm_prices.py --mode safe --summary "$TMP/safe.json" ${branch[@]+"${branch[@]}"}
    safe=$?
    set -e
    if [ "$safe" -ne 0 ] || git diff --quiet; then
        break
    fi
    commit_build "Цены из CRM: $(field "$TMP/safe.json" changed_tours)"
    if git push -q origin HEAD:main; then
        touch "$PUSHED"
        break
    fi
    if [ "$attempt" -eq 2 ]; then
        note "Пуш в main отклонён дважды (main ушёл вперёд) — цены доделает следующий запуск."
        exit 1
    fi
done
if [ "$safe" -ne 0 ]; then
    note "Скрипт цен вернул код $safe — сайт не тронут, ветка $BRANCH не тронута."
    exit "$safe"
fi
git fetch -q origin main

# ── 2. подозрительное — PR человеку ──
if [ "$(field "$TMP/safe.json" suspicious_tours)" != "" ]; then
    git checkout -q -B "$BRANCH" origin/main
    "$PY" tools/crm_prices.py --mode all --summary "$TMP/all.json"
    if git diff --quiet; then
        note "На свежем main подозрительное уже стоит — PR не трогаю."
        git checkout -q main
        exit 0
    fi
    commit_build "Цены из CRM на проверку: $(field "$TMP/all.json" suspicious_tours)"
    remote=""
    if git fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" 2>/dev/null; then
        remote="$(git rev-parse "refs/remotes/origin/$BRANCH^{tree}")"
    fi
    if [ "$remote" != "$(git rev-parse 'HEAD^{tree}')" ]; then
        git push -q -f origin "HEAD:refs/heads/$BRANCH"
    fi
    "$PY" - "$TMP/all.json" "$TMP/pr.md" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
lines = ["Подозрительные изменения цен из каталога CRM — в main сами не ушли (скачок больше чем вдвое, новый вариант "
         "с ценой не по туру, «от» больше чем вдвое или удаление). Тур с подозрительным изменением ждёт здесь целиком.",
         "", "Перед сливом проверьте полосу «На сайте» в CRM (Админка → Каталог экскурсий): цену могли уже исправить — "
         "тогда следующий запуск обновит эту ветку или удалит её (ветка остаётся, только если выгрузка CRM похожа на "
         "сбой или ветка меняет тур, у которого в CRM сняли все связи).", "", "Подозрительно:", "```"]
lines += s["suspicious"] + ["```"]
if s["changes"]:
    lines += ["", "Остальное в этой ветке:", "```"] + s["changes"] + ["```"]
open(sys.argv[2], "w").write("\n".join(lines) + "\n")
PY
    number="$(gh pr list --head "$BRANCH" --base main --state open --json number --jq '.[0].number // empty' || true)"
    if [ -n "$number" ]; then
        gh pr edit "$number" --body-file "$TMP/pr.md"
    elif ! gh pr create --base main --head "$BRANCH" --title "Цены из CRM на проверку" --body-file "$TMP/pr.md"; then
        note "GitHub не создал PR (настройка «Allow GitHub Actions to create and approve pull requests»). Открыть PR: https://github.com/$REPO/compare/main...$BRANCH"
    fi
    git checkout -q main
elif keep="$(field "$TMP/safe.json" keep_branch)" && [ -n "$keep" ]; then
    note "Ветку $BRANCH не трогаю: $keep."
    stale="$(field "$TMP/safe.json" branch_unlinked)"
    if [ -n "$stale" ]; then
        warn="Тур снят в CRM — не сливать без проверки: $stale (цены этих туров в ветке устарели)."
        note "$warn"
        number="$(gh pr list --head "$BRANCH" --base main --state open --json number --jq '.[0].number // empty' || true)"
        if [ -n "$number" ] && body="$(gh pr view "$number" --json body --jq .body)" && [ "${body#*"$warn"}" = "$body" ]; then
            printf '%s\n\n%s\n' "$warn" "$body" > "$TMP/pr.md"
            gh pr edit "$number" --body-file "$TMP/pr.md" || note "Тело PR не обновлено — предупреждение только в сводке."
        fi
    fi
elif git ls-remote --exit-code --heads origin "$BRANCH" >/dev/null 2>&1; then
    git push -q origin --delete "$BRANCH"
    note "Подозрительного нет — ветка $BRANCH удалена."
fi

exit 0
