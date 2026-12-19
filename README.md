# Нейромузыка в рублях

Учебное исследование о том, сколько стоят ИИ-сервисы для создания музыки при
пересчёте цен в рубли по официальным курсам валют ЦБ РФ.

## Тема

**«Сколько стоит нейромузыка в рублях: как курс валют ЦБ РФ влияет на доступность
ИИ-сервисов для создания музыки»**

Цель — собрать тарифы генеративных музыкальных сервисов в валюте, пересчитать их
в рубли по курсам ЦБ РФ на каждый день и посмотреть, как изменение курса меняет
стоимость подписки.

Вопросы исследования и метод подробно описаны в [`PLAN.md`](PLAN.md), результаты
проверки плана — в [`PLAN_REVIEW.md`](PLAN_REVIEW.md).

## Источники данных

- **ЦБ РФ, XML-сервис** — `https://www.cbr.ru/scripts/XML_daily.asp`:
  официальные курсы валют (используются USD и EUR), в том числе на исторические
  даты через параметр `date_req=DD/MM/YYYY`.
- **Тарифы сервисов ИИ-музыки** (официальные страницы):
  - Suno — `https://suno.com/pricing`
  - AIVA — `https://www.aiva.ai/pricing`
  - SOUNDRAW — `https://soundraw.io/pricing`
- **Internet Archive Wayback Machine** — `https://web.archive.org/`:
  исторические снимки страниц с тарифами через CDX API
  `https://web.archive.org/cdx/search/cdx`.

Udio и Stable Audio в текущую выборку не входят: цены на их страницах лежат в JS
и не извлекаются из статического HTML. ElevenLabs ограничивает доступ из России.

Допущение: цена тарифа в валюте считается фиксированной на выбранном периоде,
если не найдено подтверждённых исторических изменений цены в снимках Wayback.
Цены указаны без НДС/налогов. Период исследования — 01.01.2024–18.12.2026.

## Структура папок

```
scripts/
  fetch.py        # загрузка ЦБ РФ, тарифов и снимков Wayback в data/raw/
  analyze.py      # расчёт метрик и таблиц данных для отчёта
data/
  raw/            # сырые выгрузки с датой в имени файла (XML, HTML, CSV, манифесты)
  processed/      # рассчитанные таблицы: цены, метрики, рейтинг, покрытие
reports/
  report.html     # итоговый HTML-отчёт с интерактивными графиками
```

## Как воспроизвести

Установка зависимостей:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Если в системе недоступен `python3-venv`, можно использовать `uv`:

```bash
uv venv .venv
uv pip install -r requirements.txt --python .venv/bin/python
source .venv/bin/activate
```

Полная сборка одной командой (первая загрузка курсов ЦБ занимает ~10–20 минут,
повторный запуск идёт из кэша):

```bash
python scripts/fetch.py && python scripts/analyze.py
```

Запуск только расчёта по уже скачанным данным:

```bash
python scripts/analyze.py
```

Скрипт `fetch.py` сохраняет сырые данные с датой выгрузки в имени:
`data/raw/cbr_rates_<дата>.csv`, `data/raw/cbr_manifest_<дата>.csv`,
`data/raw/tariffs_<дата>.csv`, `data/raw/tariff_features_<дата>.csv`,
`data/raw/wayback_manifest_<дата>.csv`, `data/raw/wayback_prices_<дата>.csv` и
снимки страниц в `data/raw/cbr_xml/`, `data/raw/tariff_snapshots/` и
`data/raw/wayback/`.

`analyze.py` создаёт в `data/processed/` файлы `prices_daily.csv`,
`summary_metrics.csv`, `volatility_metrics.csv`, `ranking.csv`,
`tariff_features.csv`, `wayback_coverage.csv`. Итоговый `reports/report.html`
с интерактивными графиками собирается из этих данных при вызове скилла
`html-report` (проектная копия — `.opencode/skills/html-report/`). Для расчёта по
конкретной дате выгрузки: `python scripts/analyze.py --date YYYY-MM-DD`.
