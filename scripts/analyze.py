#!/usr/bin/env python3
"""Расчёт метрик по PLAN.md и запись таблиц в data/processed/."""

from __future__ import annotations

import argparse
import csv
import math
import statistics
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = BASE_DIR / "data" / "raw"
PROCESSED_DIR = BASE_DIR / "data" / "processed"

START_DATE = date(2024, 1, 1)
END_DATE = date(2026, 12, 18)

PLAN_ORDER = {
    ("Suno", "Free"): 0,
    ("Suno", "Pro"): 1,
    ("Suno", "Premier"): 2,
    ("Suno", "Platinum"): 3,
    ("AIVA", "Free"): 0,
    ("AIVA", "Standard"): 1,
    ("AIVA", "Pro"): 2,
    ("SOUNDRAW", "Creator"): 1,
    ("SOUNDRAW", "Artist Starter"): 2,
    ("SOUNDRAW", "Artist Pro"): 3,
    ("SOUNDRAW", "Artist Unlimited"): 4,
}

SERVICE_ORDER = ["Suno", "AIVA", "SOUNDRAW"]
SERVICE_TITLES = {
    "Suno": "Suno (USD)",
    "AIVA": "AIVA (EUR)",
    "SOUNDRAW": "SOUNDRAW (USD)",
}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def parse_bool(value: str | bool) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() == "true"


def parse_float(value: Any, default: float = 0.0) -> float:
    if value in ("", None):
        return default
    return float(str(value).replace(",", "."))


def fmt_num(value: float | str | None, digits: int = 2) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return value
    return f"{value:.{digits}f}"


def date_range(start: date, end: date) -> list[date]:
    days: list[date] = []
    current = start
    while current <= end:
        days.append(current)
        current = date.fromordinal(current.toordinal() + 1)
    return days


def latest_file(pattern: str) -> Path:
    files = sorted(RAW_DIR.glob(pattern))
    if not files:
        raise FileNotFoundError(f"Не найден файл {pattern} в {RAW_DIR}")
    return files[-1]


def resolve_download_date(explicit: str | None) -> str:
    if explicit:
        return explicit
    files = sorted(RAW_DIR.glob("cbr_rates_*.csv"))
    if not files:
        raise FileNotFoundError("В data/raw/ нет cbr_rates_*.csv — сначала запустите scripts/fetch.py")
    return files[-1].name.removeprefix("cbr_rates_").removesuffix(".csv")


def population_std(values: list[float]) -> float:
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((x - mean) ** 2 for x in values) / len(values))


def pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x == 0 or var_y == 0:
        return None
    return cov / math.sqrt(var_x * var_y)


def compute_series_metrics(values_by_date: dict[date, float]) -> dict[str, Any]:
    dates = sorted(values_by_date)
    values = [values_by_date[d] for d in dates]
    if not values:
        return {}
    start_val = values[0]
    end_val = values[-1]
    mean_val = sum(values) / len(values)
    min_val = min(values)
    max_val = max(values)
    min_dates = [d for d in dates if abs(values_by_date[d] - min_val) < 1e-9]
    max_dates = [d for d in dates if abs(values_by_date[d] - max_val) < 1e-9]
    std_val = population_std(values)
    change_rub = end_val - start_val
    change_pct: float | None = None
    if start_val != 0:
        change_pct = (end_val - start_val) / start_val * 100.0
    min_dev = (min_val - mean_val) / mean_val * 100.0 if mean_val else None
    max_dev = (max_val - mean_val) / mean_val * 100.0 if mean_val else None
    cv = std_val / mean_val * 100.0 if mean_val else None
    return {
        "start_date": dates[0].isoformat(),
        "start_rub": start_val,
        "end_date": dates[-1].isoformat(),
        "end_rub": end_val,
        "change_rub": change_rub,
        "change_pct": change_pct,
        "mean_rub": mean_val,
        "min_rub": min_val,
        "min_date_first": min_dates[0].isoformat(),
        "min_date_last": min_dates[-1].isoformat(),
        "min_days": len(min_dates),
        "max_rub": max_val,
        "max_date_first": max_dates[0].isoformat(),
        "max_date_last": max_dates[-1].isoformat(),
        "max_days": len(max_dates),
        "min_deviation_pct": min_dev,
        "max_deviation_pct": max_dev,
        "std_rub": std_val,
        "cv_pct": cv,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Расчёт метрик исследования")
    parser.add_argument("--date", help="Дата выгрузки YYYY-MM-DD (по умолчанию — последняя доступная)")
    args = parser.parse_args()
    download_date = resolve_download_date(args.date)

    rates_path = RAW_DIR / f"cbr_rates_{download_date}.csv"
    tariffs_path = RAW_DIR / f"tariffs_{download_date}.csv"
    features_path = RAW_DIR / f"tariff_features_{download_date}.csv"
    wayback_prices_path = RAW_DIR / f"wayback_prices_{download_date}.csv"
    wayback_manifest_path = RAW_DIR / f"wayback_manifest_{download_date}.csv"
    if not rates_path.exists() or not tariffs_path.exists():
        raise FileNotFoundError("Нет обязательных raw-файлов; запустите scripts/fetch.py")

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    rate_rows = read_csv(rates_path)
    rate_values: dict[date, dict[str, float]] = {}
    for row in rate_rows:
        d = date.fromisoformat(row["request_date"])
        rate_values[d] = {"USD": parse_float(row["usd_rate"]), "EUR": parse_float(row["eur_rate"])}
    dates = sorted(rate_values)
    expected_dates = date_range(START_DATE, END_DATE)
    missing_dates = [d for d in expected_dates if d not in rate_values]
    if missing_dates:
        raise RuntimeError(f"В курсах ЦБ нет {len(missing_dates)} дат, первая: {missing_dates[0]}")

    tariffs: list[dict[str, Any]] = []
    for row in read_csv(tariffs_path):
        tariffs.append(
            {
                "service": row["service"],
                "plan": row["plan"],
                "price_currency": row["price_currency"],
                "billing_period": row["billing_period"],
                "price_foreign_month": parse_float(row["price_foreign_month"]),
                "is_free": parse_bool(row["is_free"]),
                "notes": row.get("notes", ""),
            }
        )
    paid_tariffs = [t for t in tariffs if not t["is_free"]]
    for tariff in paid_tariffs:
        if tariff["price_currency"] not in ("USD", "EUR"):
            raise ValueError(f"Неподдерживаемая валюта тарифа: {tariff}")

    # Wayback snapshots with confirmed prices in base currency
    snapshots_by_plan: dict[tuple[str, str], dict[date, tuple[float, str, str]]] = defaultdict(dict)
    wayback_price_rows = read_csv(wayback_prices_path) if wayback_prices_path.exists() else []
    base_keys = {(t["service"], t["plan"]) for t in tariffs}
    for row in wayback_price_rows:
        key = (row["service"], row["plan"])
        tariff = next((t for t in tariffs if (t["service"], t["plan"]) == key), None)
        if tariff is None or row.get("extraction_status") != "ok":
            continue
        if row["price_currency"] != tariff["price_currency"]:
            continue
        snap_date_raw = row.get("snapshot_date") or ""
        if not snap_date_raw:
            continue
        snap_date = date.fromisoformat(snap_date_raw)
        if not (START_DATE <= snap_date <= END_DATE):
            continue
        price = parse_float(row["price_foreign_month"])
        previous = snapshots_by_plan[key].get(snap_date)
        if previous is None or str(row.get("timestamp", "")) >= str(previous[1]):
            snapshots_by_plan[key][snap_date] = (
                price,
                str(row.get("timestamp", "")),
                str(row.get("snapshot_file", "")),
            )

    # Daily price series
    daily_rows: list[dict[str, Any]] = []
    values_by_key: dict[tuple[str, str], dict[date, float]] = defaultdict(dict)
    source_counts: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    confirmed_dates_by_service: dict[str, set[date]] = defaultdict(set)
    for day in dates:
        usd = rate_values[day]["USD"]
        eur = rate_values[day]["EUR"]
        for tariff in tariffs:
            key = (tariff["service"], tariff["plan"])
            currency = tariff["price_currency"]
            if tariff["is_free"]:
                price_foreign = 0.0
                source = "free"
                snapshot_date_used = ""
                snapshot_file_used = ""
            else:
                snaps = snapshots_by_plan.get(key, {})
                available = [d for d in snaps if d <= day]
                if available:
                    chosen = max(available)
                    price_foreign = snaps[chosen][0]
                    source = "wayback"
                    snapshot_date_used = chosen.isoformat()
                    snapshot_file_used = snaps[chosen][2]
                    confirmed_dates_by_service[tariff["service"]].add(day)
                else:
                    price_foreign = tariff["price_foreign_month"]
                    source = "assumed"
                    snapshot_date_used = ""
                    snapshot_file_used = ""
            rate = usd if currency == "USD" else eur
            price_rub = round(price_foreign * rate, 2)
            values_by_key[key][day] = price_rub
            source_counts[key][source] += 1
            daily_rows.append(
                {
                    "date": day.isoformat(),
                    "service": tariff["service"],
                    "plan": tariff["plan"],
                    "price_currency": currency,
                    "is_free": str(tariff["is_free"]).lower(),
                    "price_foreign_month": f"{price_foreign:.2f}",
                    "price_source": source,
                    "snapshot_date": snapshot_date_used,
                    "snapshot_file": snapshot_file_used,
                    "usd_rate": f"{usd:.4f}",
                    "eur_rate": f"{eur:.4f}",
                    "price_rub": f"{price_rub:.2f}",
                }
            )

    write_csv(
        PROCESSED_DIR / "prices_daily.csv",
        daily_rows,
        [
            "date",
            "service",
            "plan",
            "price_currency",
            "is_free",
            "price_foreign_month",
            "price_source",
            "snapshot_date",
            "snapshot_file",
            "usd_rate",
            "eur_rate",
            "price_rub",
        ],
    )

    # Summary metrics per tariff + median aggregate
    summary_rows: list[dict[str, Any]] = []
    for tariff in sorted(tariffs, key=lambda t: (SERVICE_ORDER.index(t["service"]), PLAN_ORDER.get((t["service"], t["plan"]), 99))):
        key = (tariff["service"], tariff["plan"])
        metrics = compute_series_metrics(values_by_key[key])
        row = {
            "service": tariff["service"],
            "plan": tariff["plan"],
            "price_currency": tariff["price_currency"],
            "is_free": str(tariff["is_free"]).lower(),
            **metrics,
            "days_wayback": source_counts[key].get("wayback", 0) if not tariff["is_free"] else 0,
            "days_assumed": source_counts[key].get("assumed", 0) if not tariff["is_free"] else 0,
        }
        summary_rows.append(row)

    median_values: dict[date, float] = {}
    for day in dates:
        paid_values = [values_by_key[(t["service"], t["plan"])][day] for t in paid_tariffs]
        median_values[day] = statistics.median(paid_values)
    median_metrics = compute_series_metrics(median_values)
    summary_rows.append(
        {
            "service": "ALL",
            "plan": "MEDIAN_PAID",
            "price_currency": "mixed",
            "is_free": "false",
            **median_metrics,
            "days_wayback": 0,
            "days_assumed": len(dates),
        }
    )

    summary_fields = [
        "service",
        "plan",
        "price_currency",
        "is_free",
        "start_date",
        "start_rub",
        "end_date",
        "end_rub",
        "change_rub",
        "change_pct",
        "mean_rub",
        "min_rub",
        "min_date_first",
        "min_date_last",
        "min_days",
        "max_rub",
        "max_date_first",
        "max_date_last",
        "max_days",
        "min_deviation_pct",
        "max_deviation_pct",
        "std_rub",
        "cv_pct",
        "days_wayback",
        "days_assumed",
    ]
    formatted_summary = []
    for row in summary_rows:
        formatted_summary.append(
            {
                **row,
                **{
                    k: (f"{row[k]:.6f}" if isinstance(row.get(k), float) else row.get(k, ""))
                    for k in summary_fields
                },
            }
        )
    write_csv(PROCESSED_DIR / "summary_metrics.csv", formatted_summary, summary_fields)

    # Volatility metrics
    volatility_rows: list[dict[str, Any]] = []
    rate_series = {"USD": [rate_values[d]["USD"] for d in dates], "EUR": [rate_values[d]["EUR"] for d in dates]}
    for currency in ("USD", "EUR"):
        vals = rate_series[currency]
        mean = sum(vals) / len(vals)
        std = population_std(vals)
        volatility_rows.append(
            {
                "metric_type": "currency_rate",
                "name": f"Курс {currency}",
                "service": "",
                "plan": "",
                "currency": currency,
                "mean": round(mean, 6),
                "std": round(std, 6),
                "cv_pct": round(std / mean * 100.0, 4) if mean else "",
                "correlation": "",
                "min": round(min(vals), 6),
                "max": round(max(vals), 6),
            }
        )
    usd_changes = [(rate_series["USD"][i] / rate_series["USD"][i - 1] - 1.0) * 100.0 for i in range(1, len(dates))]
    eur_changes = [(rate_series["EUR"][i] / rate_series["EUR"][i - 1] - 1.0) * 100.0 for i in range(1, len(dates))]
    corr = pearson(usd_changes, eur_changes)
    volatility_rows.append(
        {
            "metric_type": "correlation_pct_change",
            "name": "USD/EUR дневные изменения",
            "service": "",
            "plan": "",
            "currency": "USD/EUR",
            "mean": "",
            "std": "",
            "cv_pct": "",
            "correlation": round(corr, 6) if corr is not None else "",
            "min": "",
            "max": "",
        }
    )
    for tariff in sorted(paid_tariffs, key=lambda t: (SERVICE_ORDER.index(t["service"]), PLAN_ORDER.get((t["service"], t["plan"]), 99))):
        key = (tariff["service"], tariff["plan"])
        vals = [values_by_key[key][d] for d in dates]
        mean = sum(vals) / len(vals)
        std = population_std(vals)
        volatility_rows.append(
            {
                "metric_type": "plan",
                "name": f"{tariff['service']} / {tariff['plan']}",
                "service": tariff["service"],
                "plan": tariff["plan"],
                "currency": tariff["price_currency"],
                "mean": round(mean, 6),
                "std": round(std, 6),
                "cv_pct": round(std / mean * 100.0, 4) if mean else "",
                "correlation": "",
                "min": round(min(vals), 6),
                "max": round(max(vals), 6),
            }
        )
    write_csv(
        PROCESSED_DIR / "volatility_metrics.csv",
        volatility_rows,
        ["metric_type", "name", "service", "plan", "currency", "mean", "std", "cv_pct", "correlation", "min", "max"],
    )

    # Ranking of paid tariffs
    paid_summary = [r for r in summary_rows if not parse_bool(r["is_free"]) and r["plan"] != "MEDIAN_PAID"]
    by_mean = sorted(paid_summary, key=lambda r: (r["mean_rub"], r["service"], r["plan"]))
    by_end = sorted(paid_summary, key=lambda r: (r["end_rub"], r["service"], r["plan"]))
    rank_mean = {id(r): i + 1 for i, r in enumerate(by_mean)}
    rank_end = {id(r): i + 1 for i, r in enumerate(by_end)}
    min_mean = by_mean[0]["mean_rub"] if by_mean else 1.0
    min_end = by_end[0]["end_rub"] if by_end else 1.0
    ranking_rows: list[dict[str, Any]] = []
    for row in paid_summary:
        ranking_rows.append(
            {
                "rank_mean": rank_mean[id(row)],
                "rank_end": rank_end[id(row)],
                "service": row["service"],
                "plan": row["plan"],
                "currency": row["price_currency"],
                "mean_rub": round(row["mean_rub"], 2),
                "end_rub": round(row["end_rub"], 2),
                "start_rub": round(row["start_rub"], 2),
                "mean_spread_pct": round((row["mean_rub"] - min_mean) / min_mean * 100.0, 2) if min_mean else "",
                "end_spread_pct": round((row["end_rub"] - min_end) / min_end * 100.0, 2) if min_end else "",
            }
        )
    ranking_rows = sorted(ranking_rows, key=lambda r: r["rank_mean"])
    write_csv(
        PROCESSED_DIR / "ranking.csv",
        ranking_rows,
        ["rank_mean", "rank_end", "service", "plan", "currency", "mean_rub", "end_rub", "start_rub", "mean_spread_pct", "end_spread_pct"],
    )

    # Features cleaned table
    features_rows = read_csv(features_path) if features_path.exists() else []
    if features_rows:
        write_csv(PROCESSED_DIR / "tariff_features.csv", features_rows, list(features_rows[0].keys()))

    # Wayback coverage
    manifest_rows = read_csv(wayback_manifest_path) if wayback_manifest_path.exists() else []
    coverage_rows: list[dict[str, Any]] = []
    for service in SERVICE_ORDER:
        service_manifest = [r for r in manifest_rows if r.get("service") == service]
        confirmed_dates = confirmed_dates_by_service.get(service, set())
        ok_dates = sorted({r["timestamp"][:8] for r in service_manifest if r.get("extraction_status") == "ok" and r.get("timestamp")})
        first_confirmed = date.fromisoformat(ok_dates[0][:4] + "-" + ok_dates[0][4:6] + "-" + ok_dates[0][6:8]).isoformat() if ok_dates else ""
        last_confirmed = date.fromisoformat(ok_dates[-1][:4] + "-" + ok_dates[-1][4:6] + "-" + ok_dates[-1][6:8]).isoformat() if ok_dates else ""
        confirmed_until = max(confirmed_dates).isoformat() if confirmed_dates else ""
        currencies_found = sorted({r.get("extracted_currency", "") for r in service_manifest if r.get("extracted_currency")})
        coverage_rows.append(
            {
                "service": service,
                "base_currency": SERVICES_BASE_CURRENCY[service],
                "snapshots_total": len(service_manifest),
                "ok_snapshots": sum(1 for r in service_manifest if r.get("extraction_status") == "ok"),
                "unconfirmed_snapshots": sum(1 for r in service_manifest if r.get("extraction_status") == "unconfirmed"),
                "currency_mismatch_snapshots": sum(1 for r in service_manifest if r.get("extraction_status") == "currency_mismatch"),
                "download_error_snapshots": sum(1 for r in service_manifest if r.get("extraction_status") == "download_error"),
                "first_confirmed_date": first_confirmed,
                "last_confirmed_date": last_confirmed,
                "confirmed_until": confirmed_until,
                "confirmed_days": len(confirmed_dates),
                "assumed_days": len(dates) - len(confirmed_dates),
                "currencies_found": ",".join(currencies_found),
            }
        )
    write_csv(
        PROCESSED_DIR / "wayback_coverage.csv",
        coverage_rows,
        [
            "service",
            "base_currency",
            "snapshots_total",
            "ok_snapshots",
            "unconfirmed_snapshots",
            "currency_mismatch_snapshots",
            "download_error_snapshots",
            "first_confirmed_date",
            "last_confirmed_date",
            "confirmed_until",
            "confirmed_days",
            "assumed_days",
            "currencies_found",
        ],
    )

    # Console summary
    print(f"Период: {dates[0]} — {dates[-1]}, дней: {len(dates)}")
    print("\nСводка по тарифам (руб./мес):")
    for row in summary_rows:
        print(
            f"  {row['service']:8s} {row['plan']:13s} | {row['start_rub']:10.2f} -> {row['end_rub']:10.2f} "
            f"| Δ {row['change_rub']:10.2f} ({fmt_num(row['change_pct']):>7s}%) "
            f"| mean {row['mean_rub']:10.2f} | min {row['min_rub']:10.2f} ({row['min_date_first']}) "
            f"| max {row['max_rub']:10.2f} ({row['max_date_first']})"
        )
    print("\nВолатильность:")
    for row in volatility_rows:
        if row["metric_type"] == "currency_rate":
            print(f"  {row['name']}: mean {row['mean']:.4f}, σ {row['std']:.4f}, CV {row['cv_pct']:.2f}%")
        elif row["metric_type"] == "correlation_pct_change":
            print(f"  Корреляция дневных изменений USD/EUR: {row['correlation']}")
    print("\nРейтинг платных тарифов (по средней цене):")
    for row in ranking_rows:
        print(f"  {row['rank_mean']}. {row['service']} / {row['plan']}: mean {row['mean_rub']:.2f}, end {row['end_rub']:.2f}")
    print("\nПокрытие Wayback:")
    for row in coverage_rows:
        print(
            f"  {row['service']}: снимков {row['snapshots_total']}, ok {row['ok_snapshots']}, "
            f"unconfirmed {row['unconfirmed_snapshots']}, mismatch {row['currency_mismatch_snapshots']}, "
            f"дней wayback {row['confirmed_days']}, допущение {row['assumed_days']}"
        )
    print(f"\nГотово: {PROCESSED_DIR}")


SERVICES_BASE_CURRENCY = {"Suno": "USD", "AIVA": "EUR", "SOUNDRAW": "USD"}


if __name__ == "__main__":
    main()
