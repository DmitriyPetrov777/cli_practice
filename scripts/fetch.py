#!/usr/bin/env python3
"""Загрузка исходных данных исследования в data/raw/."""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

import requests
try:
    import brotli
except ImportError:  # pragma: no cover - зависимость указана в requirements.txt
    brotli = None

BASE_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = BASE_DIR / "data" / "raw"
CBR_XML_DIR = RAW_DIR / "cbr_xml"
TARIFF_SNAPSHOT_DIR = RAW_DIR / "tariff_snapshots"
WAYBACK_DIR = RAW_DIR / "wayback"

START_DATE = date(2024, 1, 1)
END_DATE = date(2026, 12, 18)
DOWNLOAD_DATE = date.today().isoformat()

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
CBR_URL = "https://www.cbr.ru/scripts/XML_daily.asp"

SERVICES = {
    "suno": {
        "name": "Suno",
        "url": "https://suno.com/pricing",
        "base_currency": "USD",
    },
    "aiva": {
        "name": "AIVA",
        "url": "https://www.aiva.ai/pricing",
        "base_currency": "EUR",
    },
    "soundraw": {
        "name": "SOUNDRAW",
        "url": "https://soundraw.io/pricing",
        "base_currency": "USD",
    },
}

TARIFF_FIELDS = [
    "service",
    "plan",
    "price_currency",
    "billing_period",
    "price_foreign",
    "price_year",
    "price_foreign_month",
    "vat_excluded",
    "is_free",
    "source_field",
    "source_url",
    "snapshot_file",
    "snapshot_sha256",
    "collected_at",
    "extraction_method",
    "notes",
]

FEATURE_FIELDS = [
    "service",
    "plan",
    "price_currency",
    "price_foreign_month",
    "is_free",
    "included_units_type",
    "included_units_amount",
    "included_units_period",
    "unlimited_units",
    "commercial_rights",
    "formats",
    "key_features",
    "capabilities_summary",
    "snapshot_file",
    "snapshot_sha256",
    "collected_at",
    "source_url",
    "extraction_method",
    "notes",
]

WAYBACK_MANIFEST_FIELDS = [
    "service",
    "original_url",
    "timestamp",
    "statuscode",
    "digest",
    "snapshot_file",
    "snapshot_sha256",
    "collected_at",
    "extraction_status",
    "extracted_currency",
    "extracted_plans",
    "note",
]

WAYBACK_PRICE_FIELDS = [
    "service",
    "plan",
    "timestamp",
    "snapshot_date",
    "price_currency",
    "billing_period",
    "price_foreign_month",
    "source_field",
    "snapshot_file",
    "extraction_status",
]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def strip_tags(value: str) -> str:
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def clean_number(raw: str | float | int) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    cleaned = str(raw).replace("\xa0", "").replace(" ", "").replace(",", ".")
    return float(cleaned)


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def http_get(
    session: requests.Session,
    url: str,
    *,
    params: dict[str, str] | None = None,
    timeout: int = 40,
    retries: int = 5,
) -> requests.Response:
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            response = session.get(url, params=params, headers=HEADERS, timeout=timeout)
            if response.status_code == 200:
                content = response.content
                if (
                    brotli is not None
                    and response.headers.get("content-encoding", "").lower() == "br"
                    and not content.lstrip().startswith(b"<")
                ):
                    try:
                        content = brotli.decompress(content)
                        response._content = content  # type: ignore[attr-defined]
                    except brotli.error:
                        pass
                return response
            if response.status_code in (403, 429, 500, 502, 503, 504):
                if attempt == retries - 1:
                    last_error = RuntimeError(f"HTTP {response.status_code}")
                    break
                retry_after = response.headers.get("Retry-After", "")
                wait = 3 * (2 ** attempt)
                if retry_after.isdigit():
                    wait = max(wait, min(int(retry_after), 60))
                wait = min(wait, 60)
                print(f"  HTTP {response.status_code} для {url}, повтор через {wait} с", flush=True)
                time.sleep(wait)
                continue
            response.raise_for_status()
        except requests.RequestException as exc:
            last_error = exc
            if attempt == retries - 1:
                break
            wait = min(3 * (2 ** attempt), 60)
            print(f"  Ошибка запроса {url}: {exc}; повтор через {wait} с", flush=True)
            time.sleep(wait)
    raise RuntimeError(f"Не удалось скачать {url}: {last_error}")


# ---------------------------------------------------------------------------
# ЦБ РФ
# ---------------------------------------------------------------------------


def parse_cbr_xml(data: bytes) -> tuple[str, dict[str, float]]:
    root = ET.fromstring(data)
    rate_date_raw = root.attrib.get("Date", "")
    rate_date = datetime.strptime(rate_date_raw, "%d.%m.%Y").date().isoformat()
    values: dict[str, float] = {}
    for valute in root.findall("Valute"):
        code = (valute.findtext("CharCode") or "").strip()
        if code not in {"USD", "EUR"}:
            continue
        raw = valute.findtext("VunitRate") or valute.findtext("Value") or ""
        values[code] = clean_number(raw)
    if "USD" not in values or "EUR" not in values:
        raise ValueError(f"В XML ЦБ нет USD/EUR на {rate_date_raw}")
    return rate_date, values


def fetch_cbr_rates(session: requests.Session, download_date: str, delay: float) -> None:
    CBR_XML_DIR.mkdir(parents=True, exist_ok=True)
    dates: list[date] = []
    current = START_DATE
    while current <= END_DATE:
        dates.append(current)
        current += timedelta(days=1)

    rate_rows: list[dict[str, Any]] = []
    manifest_rows: list[dict[str, Any]] = []
    downloaded = 0

    print(f"ЦБ РФ: {len(dates)} дат ({START_DATE} — {END_DATE})", flush=True)
    for index, day in enumerate(dates, 1):
        iso = day.isoformat()
        xml_path = CBR_XML_DIR / f"{iso}.xml"
        url = f"{CBR_URL}?date_req={day.strftime('%d/%m/%Y')}"
        downloaded_now = False
        http_status: str
        if xml_path.exists() and xml_path.stat().st_size > 0:
            http_status = "cached"
        else:
            response = http_get(session, CBR_URL, params={"date_req": day.strftime("%d/%m/%Y")})
            xml_path.write_bytes(response.content)
            http_status = str(response.status_code)
            downloaded += 1
            downloaded_now = True
            time.sleep(delay)

        rate_date, values = parse_cbr_xml(xml_path.read_bytes())
        rate_rows.append(
            {
                "request_date": iso,
                "rate_date": rate_date,
                "usd_rate": f"{values['USD']:.4f}",
                "eur_rate": f"{values['EUR']:.4f}",
            }
        )
        manifest_rows.append(
            {
                "url": url,
                "request_date": iso,
                "rate_date": rate_date,
                "http_status": http_status,
                "sha256": sha256_file(xml_path),
                "file": str(xml_path.relative_to(BASE_DIR)),
                "downloaded_this_run": str(downloaded_now).lower(),
            }
        )
        if index % 50 == 0 or index == len(dates):
            print(f"  {index}/{len(dates)} (скачано сейчас: {downloaded})", flush=True)

    write_csv(
        RAW_DIR / f"cbr_rates_{download_date}.csv",
        rate_rows,
        ["request_date", "rate_date", "usd_rate", "eur_rate"],
    )
    write_csv(
        RAW_DIR / f"cbr_manifest_{download_date}.csv",
        manifest_rows,
        ["url", "request_date", "rate_date", "http_status", "sha256", "file", "downloaded_this_run"],
    )


# ---------------------------------------------------------------------------
# Парсеры страниц тарифов
# ---------------------------------------------------------------------------


def normalize_plan_name(name: str) -> str:
    name = strip_tags(name)
    name = re.sub(r"\s+Annually$", "", name, flags=re.I)
    name = re.sub(r"\s+Plan$", "", name, flags=re.I)
    name = re.sub(r",\s*Forever$", "", name, flags=re.I)
    replacements = {
        "Free, Forever": "Free",
        "Free Plan": "Free",
        "Standard Annually": "Standard",
        "Pro Annually": "Pro",
    }
    return replacements.get(name, name)


def parse_suno(text: str) -> list[dict[str, Any]]:
    idx = text.find("initialPlans")
    if idx < 0:
        return []
    segment = text[idx : idx + 400_000].replace('\\"', '"')
    match = re.search(r'initialPlans"\s*:\s*\[', segment)
    if not match:
        return []
    try:
        plans, _ = json.JSONDecoder().raw_decode(segment[match.end() - 1 :])
    except json.JSONDecodeError:
        return []

    descriptions: dict[str, Any] = {}
    desc_idx = text.find("usage_plan_descriptions")
    if desc_idx >= 0:
        desc_segment = text[desc_idx - 200 : desc_idx + 150_000].replace('\\"', '"')
        desc_match = re.search(r'usage_plan_descriptions"\s*:\s*\{', desc_segment)
        if desc_match:
            try:
                descriptions, _ = json.JSONDecoder().raw_decode(desc_segment[desc_match.end() - 1 :])
            except json.JSONDecodeError:
                descriptions = {}

    result: list[dict[str, Any]] = []
    for plan in plans:
        key = plan.get("plan_key", "")
        name = normalize_plan_name(plan.get("name", key))
        monthly = clean_number(plan.get("monthly_price_usd", 0) or 0)
        annual = clean_number(plan.get("annual_price_usd", 0) or 0)
        is_free = key == "free" or (monthly == 0 and annual == 0)

        if is_free:
            billing = "free"
            price_month = 0.0
            price_year = 0.0
            price_foreign = 0.0
        elif annual > 0:
            billing = "annual"
            price_year = annual
            price_month = annual / 12.0
            price_foreign = price_year
        else:
            billing = "monthly"
            price_month = monthly
            price_year = monthly * 12.0
            price_foreign = monthly

        desc = descriptions.get(key, {}) if isinstance(descriptions, dict) else {}
        feature_items = desc.get("feature_descriptions", []) if isinstance(desc, dict) else []
        features = [
            item.get("text", "").strip()
            for item in feature_items
            if isinstance(item, dict) and item.get("type") == "plus" and item.get("text")
        ]
        if not features:
            raw_features = str(plan.get("features", "")).replace("\\n", "\n")
            features = [line.strip() for line in raw_features.splitlines() if line.strip()]
        description = str(desc.get("plan_description", "")).strip() if isinstance(desc, dict) else ""
        usage_keys = [
            item.get("name")
            for item in (plan.get("usage_plan_features") or [])
            if isinstance(item, dict) and item.get("name")
        ]

        included_amount: int | None = None
        included_period = ""
        joined_features = " ".join(features)
        credit_match = re.search(r"([\d,]+)\s+song credits per (day|month)", joined_features, re.I)
        if not credit_match:
            credit_match = re.search(r"([\d,]+)\s+(?:song\s+)?credits.*?(per day|daily|per month|monthly)", joined_features, re.I)
        if credit_match:
            included_amount = int(credit_match.group(1).replace(",", ""))
            period_word = credit_match.group(2).lower()
            included_period = "day" if ("day" in period_word or "daily" in period_word) else "month"

        key_features = " | ".join(features)
        caps = ["генерация песен по описанию"]
        lowered = joined_features.lower()
        key_lower = set(usage_keys)
        if "cover" in key_lower or "remix" in lowered or "edit" in key_lower:
            caps.append("каверы и редактирование")
        if "get_stems" in key_lower or "stem" in lowered:
            caps.append("выгрузка stems")
        if "custom_models" in key_lower or "custom model" in lowered:
            caps.append("кастомные модели")
        if "upload" in lowered or "own voice" in lowered:
            caps.append("собственный вокал/загрузка аудио")
        if "visual" in lowered or "video" in lowered:
            caps.append("визуал/видео для песен")
        if "studio" in key_lower:
            caps.append("Suno Studio")

        formats_parts = [
            item for item in features
            if any(word in item.lower() for word in ("stem", "download", "format", "wav", "mp3"))
        ]
        rights = "Commercial use rights" if ("Commercial use" in joined_features or "commercial_rights" in usage_keys) else "No commercial rights"
        if is_free and "commercial" not in joined_features.lower():
            rights = "No commercial rights"

        result.append(
            {
                "service": "Suno",
                "plan": name,
                "price_currency": "USD",
                "billing_period": billing,
                "price_foreign": round(price_foreign, 2),
                "price_year": round(price_year, 2),
                "price_foreign_month": round(price_month, 2),
                "vat_excluded": "true" if not is_free else "false",
                "is_free": "true" if is_free else "false",
                "source_field": "initialPlans.annual_price_usd" if billing == "annual" else "initialPlans.monthly_price_usd",
                "notes": description,
                "included_units_type": "song credits" if included_amount is not None else "не указано",
                "included_units_amount": included_amount if included_amount is not None else "",
                "included_units_period": included_period,
                "unlimited_units": "false",
                "commercial_rights": rights,
                "formats": " | ".join(formats_parts) if formats_parts else "не указано",
                "key_features": key_features,
                "capabilities_summary": "; ".join(caps),
            }
        )
    return result


def parse_aiva(text: str) -> list[dict[str, Any]]:
    matches = list(re.finditer(r'<div class="pricing-option-(free|standard|pro)"', text))
    result: list[dict[str, Any]] = []
    for index, match in enumerate(matches):
        kind = match.group(1)
        start = match.start()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        block = text[start:end]

        title_match = re.search(r'id="option-title"[^>]*>(.*?)</div>', block, re.S)
        title = strip_tags(title_match.group(1)) if title_match else kind
        price_match = re.search(r'id="option-price"[^>]*>(.*?)</div>', block, re.S)
        price_text = strip_tags(price_match.group(1)) if price_match else ""
        price_num_match = re.search(r"[€]\s*([\d.,]+)", price_text)
        monthly_display = clean_number(price_num_match.group(1)) if price_num_match else 0.0

        tldr_match = re.search(r'id="option-tldr"[^>]*>(.*?)</div>', block, re.S)
        tldr = strip_tags(tldr_match.group(1)) if tldr_match else ""
        li_items = [
            strip_tags(item)
            for item in re.findall(r"<li[^>]*>(.*?)</li>", block, re.S)
            if strip_tags(item)
        ]

        is_free = kind == "free" or monthly_display == 0
        billing = "free" if is_free else ("annual" if "Billed Annually" in block else "monthly")
        if is_free:
            price_month = 0.0
            price_year = 0.0
            price_foreign = 0.0
            billing = "free"
        elif billing == "annual":
            price_month = monthly_display
            price_year = monthly_display * 12.0
            price_foreign = price_year
        else:
            price_month = monthly_display
            price_year = monthly_display * 12.0
            price_foreign = monthly_display

        included_amount: int | None = None
        for item in li_items:
            m = re.search(r"(\d+)\s+downloads per month", item, re.I)
            if m:
                included_amount = int(m.group(1))
                break
        formats = " | ".join(
            item for item in li_items if item.lower().startswith(("download", "export"))
        )
        rights_items = [
            item for item in li_items
            if any(word in item.lower() for word in ("copyright", "monetization", "credit"))
        ]
        key_features = " | ".join(([tldr] if tldr else []) + li_items)
        formats = formats if formats else "не указано"
        rights = " | ".join(rights_items) if rights_items else "не указано"
        caps = ["генерация музыки и саундтреков на основе ИИ"]
        if any("midi" in item.lower() or "mp3" in item.lower() for item in li_items):
            caps.append("экспорт MP3/MIDI")
        if any("wav" in item.lower() for item in li_items):
            caps.append("экспорт WAV")
        if any("downloads" in item.lower() for item in li_items):
            caps.append("скачивание треков")

        names = {"free": "Free", "standard": "Standard", "pro": "Pro"}
        result.append(
            {
                "service": "AIVA",
                "plan": names[kind],
                "price_currency": "EUR",
                "billing_period": billing,
                "price_foreign": round(price_foreign, 2),
                "price_year": round(price_year, 2),
                "price_foreign_month": round(price_month, 2),
                "vat_excluded": "true" if "+ VAT" in block else "false",
                "is_free": "true" if is_free else "false",
                "source_field": "option-price / Billed Annually" if billing == "annual" else "option-price",
                "notes": title,
                "included_units_type": "downloads" if included_amount is not None else "не указано",
                "included_units_amount": included_amount if included_amount is not None else "",
                "included_units_period": "month" if included_amount is not None else "",
                "unlimited_units": "false",
                "commercial_rights": rights,
                "formats": formats,
                "key_features": key_features,
                "capabilities_summary": "; ".join(caps),
            }
        )
    return result


SOUNDRAW_PLAN_NAMES = {
    "creator": "Creator",
    "artistStarter": "Artist Starter",
    "artistPro": "Artist Pro",
    "artistUnlimited": "Artist Unlimited",
}

CURRENCY_SYMBOLS = {
    "$": "USD",
    "US$": "USD",
    "€": "EUR",
    "CA$": "CAD",
    "C$": "CAD",
    "£": "GBP",
}


def parse_soundraw(text: str) -> list[dict[str, Any]]:
    idx = text.find("const pricingData")
    if idx < 0:
        return []
    block_end = text.find("};", idx)
    block = text[idx : block_end + 2 if block_end >= 0 else idx + 10_000]

    offers: dict[str, dict[str, Any]] = {}
    for script_match in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', text, re.S):
        raw = script_match.group(1).strip()
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        offer_list = obj.get("offers") if isinstance(obj, dict) else None
        if isinstance(offer_list, list):
            for offer in offer_list:
                if isinstance(offer, dict) and offer.get("name"):
                    offers[offer["name"]] = offer

    card_features: dict[str, list[str]] = {}
    card_matches = list(
        re.finditer(r"<h3[^>]*>\s*(Creator|Artist Starter|Artist Pro|Artist Unlimited)\s*</h3>", text)
    )
    for i, cm in enumerate(card_matches):
        name = cm.group(1)
        start = cm.start()
        end = card_matches[i + 1].start() if i + 1 < len(card_matches) else min(len(text), start + 8000)
        card = text[start:end]
        spans = [
            strip_tags(item)
            for item in re.findall(r"<span[^>]*>(.*?)</span>", card, re.S)
            if strip_tags(item)
        ]
        feature_spans = [s for s in spans if not s.strip().startswith("$")]
        if feature_spans:
            card_features[name] = feature_spans

    plan_blocks = {}
    for m in re.finditer(r"(\w+):\s*\{(.*?)\}", block, re.S):
        key = m.group(1)
        if key in SOUNDRAW_PLAN_NAMES:
            plan_blocks[key] = m.group(2)

    result: list[dict[str, Any]] = []
    for key, inner in plan_blocks.items():
        def field_value(field: str) -> str:
            found = re.search(rf"{field}:\s*'([^']*)'", inner)
            return found.group(1) if found else ""

        symbol = field_value("currency")
        currency = CURRENCY_SYMBOLS.get(symbol, symbol or "не указано")
        full_annual = clean_number(field_value("fullAnnual") or 0)
        full_monthly = clean_number(field_value("fullMonthly") or 0)
        plan = SOUNDRAW_PLAN_NAMES[key]
        # fullAnnual — цена за месяц при годовой оплате
        price_month = full_annual
        price_year = full_annual * 12.0
        price_foreign = price_year
        offer = offers.get(f"{plan} Plan", {})
        offer_description = str(offer.get("description", ""))
        features = card_features.get(plan, [])
        if offer_description and offer_description not in features:
            features = features + [offer_description]
        joined = " ".join(features)
        unit_match = re.search(r"(Unlimited|\d+)\s+Monthly Track Downloads", joined, re.I)
        unlimited = False
        amount: int | str = ""
        if unit_match:
            raw_unit = unit_match.group(1)
            if raw_unit.lower() == "unlimited":
                unlimited = True
            else:
                amount = int(raw_unit)
        formats = " | ".join(item for item in features if item.lower().startswith("download as"))
        rights_parts = [
            item for item in features
            if any(word in item.lower() for word in ("commercial", "distribute", "monetize", "rights"))
        ]
        caps = ["генерация royalty-free музыки для видео, подкастов, игр и приложений"]
        if "spotify" in joined.lower() or "distribute" in joined.lower():
            caps.append("дистрибуция и монетизация на стримингах")
        if "wav" in joined.lower() or "stem" in joined.lower():
            caps.append("скачивание WAV/STEM")
        result.append(
            {
                "service": "SOUNDRAW",
                "plan": plan,
                "price_currency": currency,
                "billing_period": "annual",
                "price_foreign": round(price_foreign, 2),
                "price_year": round(price_year, 2),
                "price_foreign_month": round(price_month, 2),
                "vat_excluded": "true",
                "is_free": "false",
                "source_field": f"pricingData.{key}.fullAnnual",
                "notes": offer_description,
                "included_units_type": "track downloads",
                "included_units_amount": amount,
                "included_units_period": "month",
                "unlimited_units": "true" if unlimited else "false",
                "commercial_rights": " | ".join(rights_parts) if rights_parts else ("Commercial use" if "commercial use" in joined.lower() else "не указано"),
                "formats": formats if formats else "не указано",
                "key_features": " | ".join(features),
                "capabilities_summary": "; ".join(caps),
            }
        )
    return result


PARSERS = {
    "suno": parse_suno,
    "aiva": parse_aiva,
    "soundraw": parse_soundraw,
}


def fetch_current_tariffs(session: requests.Session, download_date: str, delay: float) -> None:
    TARIFF_SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    tariff_rows: list[dict[str, Any]] = []
    feature_rows: list[dict[str, Any]] = []

    for slug, info in SERVICES.items():
        print(f"Тарифы {info['name']}: {info['url']}", flush=True)
        snapshot_path = TARIFF_SNAPSHOT_DIR / f"{slug}_{download_date}.html"
        if snapshot_path.exists() and snapshot_path.stat().st_size > 0:
            content = snapshot_path.read_bytes()
        else:
            response = http_get(session, info["url"], timeout=60)
            content = response.content
            snapshot_path.write_bytes(content)
            time.sleep(delay)
        text = content.decode("utf-8", errors="replace")
        plans = PARSERS[slug](text)
        if not plans:
            raise RuntimeError(f"Не удалось извлечь тарифы из {info['url']}")
        snapshot_rel = str(snapshot_path.relative_to(BASE_DIR))
        snapshot_hash = sha256_bytes(content)
        for plan in plans:
            base = {
                "service": plan["service"],
                "plan": plan["plan"],
                "price_currency": plan["price_currency"],
                "billing_period": plan["billing_period"],
                "price_foreign": plan["price_foreign"],
                "price_year": plan["price_year"],
                "price_foreign_month": plan["price_foreign_month"],
                "vat_excluded": plan["vat_excluded"],
                "is_free": plan["is_free"],
                "source_field": plan["source_field"],
                "source_url": info["url"],
                "snapshot_file": snapshot_rel,
                "snapshot_sha256": snapshot_hash,
                "collected_at": download_date,
                "extraction_method": "parser",
                "notes": plan.get("notes", ""),
            }
            tariff_rows.append(base)
            feature_rows.append(
                {
                    **{
                        k: base[k]
                        for k in (
                            "service",
                            "plan",
                            "price_currency",
                            "price_foreign_month",
                            "is_free",
                            "snapshot_file",
                            "snapshot_sha256",
                            "collected_at",
                            "source_url",
                            "extraction_method",
                            "notes",
                        )
                    },
                    "included_units_type": plan.get("included_units_type", "не указано"),
                    "included_units_amount": plan.get("included_units_amount", ""),
                    "included_units_period": plan.get("included_units_period", ""),
                    "unlimited_units": plan.get("unlimited_units", "false"),
                    "commercial_rights": plan.get("commercial_rights", "не указано"),
                    "formats": plan.get("formats", "не указано"),
                    "key_features": plan.get("key_features", ""),
                    "capabilities_summary": plan.get("capabilities_summary", "не указано"),
                }
            )

    write_csv(RAW_DIR / f"tariffs_{download_date}.csv", tariff_rows, TARIFF_FIELDS)
    write_csv(RAW_DIR / f"tariff_features_{download_date}.csv", feature_rows, FEATURE_FIELDS)


# ---------------------------------------------------------------------------
# Wayback Machine
# ---------------------------------------------------------------------------


def fetch_wayback(session: requests.Session, download_date: str, delay: float) -> None:
    WAYBACK_DIR.mkdir(parents=True, exist_ok=True)
    manifest_rows: list[dict[str, Any]] = []
    price_rows: list[dict[str, Any]] = []
    cdx_url = "https://web.archive.org/cdx/search/cdx"

    for slug, info in SERVICES.items():
        print(f"Wayback {info['name']}: запрос CDX", flush=True)
        params = {
            "url": info["url"],
            "from": "2024",
            "to": "2026",
            "output": "json",
            "filter": "statuscode:200",
            "collapse": "timestamp:6",
        }
        try:
            response = http_get(session, cdx_url, params=params, timeout=60)
        except RuntimeError as exc:
            print(f"  CDX недоступен: {exc}", flush=True)
            continue
        try:
            rows = response.json()
        except json.JSONDecodeError:
            print("  CDX вернул не JSON", flush=True)
            continue
        if rows and rows[0] and rows[0][0] == "urlkey":
            rows = rows[1:]
        print(f"  найдено снимков: {len(rows)}", flush=True)

        for row in rows:
            if len(row) < 5:
                continue
            timestamp, original, mimetype, statuscode, digest = row[1], row[2], row[3], row[4], row[5] if len(row) > 5 else ""
            snapshot_path = WAYBACK_DIR / f"{slug}_{timestamp}.html"
            manifest = {
                "service": info["name"],
                "original_url": original,
                "timestamp": timestamp,
                "statuscode": statuscode,
                "digest": digest,
                "snapshot_file": "",
                "snapshot_sha256": "",
                "collected_at": download_date,
                "extraction_status": "",
                "extracted_currency": "",
                "extracted_plans": 0,
                "note": "",
            }
            try:
                if snapshot_path.exists() and snapshot_path.stat().st_size > 0:
                    content = snapshot_path.read_bytes()
                else:
                    archive_url = f"https://web.archive.org/web/{timestamp}id_/{original}"
                    snap_response = http_get(session, archive_url, timeout=90, retries=6)
                    content = snap_response.content
                    snapshot_path.write_bytes(content)
                    time.sleep(delay)
            except RuntimeError as exc:
                manifest["extraction_status"] = "download_error"
                manifest["note"] = str(exc)
                manifest_rows.append(manifest)
                continue

            manifest["snapshot_file"] = str(snapshot_path.relative_to(BASE_DIR))
            manifest["snapshot_sha256"] = sha256_bytes(content)
            text = content.decode("utf-8", errors="replace")
            plans = PARSERS[slug](text)
            manifest["extracted_plans"] = len(plans)
            if not plans:
                manifest["extraction_status"] = "unconfirmed"
                manifest["note"] = "цены не найдены в статическом HTML (JS-оболочка или 404)"
            else:
                currencies = sorted({p["price_currency"] for p in plans})
                manifest["extracted_currency"] = ",".join(currencies)
                if len(currencies) > 1 or currencies[0] != info["base_currency"]:
                    manifest["extraction_status"] = "currency_mismatch"
                    manifest["note"] = f"ожидалась {info['base_currency']}, получена {','.join(currencies)}"
                else:
                    manifest["extraction_status"] = "ok"
                for plan in plans:
                    price_rows.append(
                        {
                            "service": plan["service"],
                            "plan": plan["plan"],
                            "timestamp": timestamp,
                            "snapshot_date": datetime.strptime(timestamp[:8], "%Y%m%d").date().isoformat(),
                            "price_currency": plan["price_currency"],
                            "billing_period": plan["billing_period"],
                            "price_foreign_month": plan["price_foreign_month"],
                            "source_field": plan["source_field"],
                            "snapshot_file": manifest["snapshot_file"],
                            "extraction_status": manifest["extraction_status"],
                        }
                    )
            manifest_rows.append(manifest)

    write_csv(RAW_DIR / f"wayback_manifest_{download_date}.csv", manifest_rows, WAYBACK_MANIFEST_FIELDS)
    write_csv(RAW_DIR / f"wayback_prices_{download_date}.csv", price_rows, WAYBACK_PRICE_FIELDS)


def main() -> None:
    parser = argparse.ArgumentParser(description="Загрузка исходных данных исследования")
    parser.add_argument("--delay", type=float, default=0.5, help="Пауза между сетевыми запросами, сек")
    parser.add_argument("--skip-wayback", action="store_true", help="Не загружать Wayback Machine")
    args = parser.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    started = time.time()
    with requests.Session() as session:
        fetch_cbr_rates(session, DOWNLOAD_DATE, args.delay)
        fetch_current_tariffs(session, DOWNLOAD_DATE, args.delay)
        if not args.skip_wayback:
            fetch_wayback(session, DOWNLOAD_DATE, args.delay)
    print(f"Готово за {time.time() - started:.1f} с", flush=True)


if __name__ == "__main__":
    main()
