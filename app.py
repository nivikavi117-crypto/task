#!/usr/bin/env python3
"""Daily Weather & Top News Briefing -> Gmail Report via GitHub Actions."""
import html
import math
import os
import re
import smtplib
import ssl
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

import requests


def load_dotenv(path=".env"):
    """Load key=value pairs from a local .env file without overriding existing env vars."""
    env_file = Path(__file__).resolve().parent / path
    if not env_file.is_file():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


load_dotenv()

# ================= CONFIGURATION =================
LATITUDE = 13.082700            # Chennai latitude (change if needed)
LONGITUDE = 80.270700           # Chennai longitude (change if needed)
PLACE_NAME = "Chennai"
TIMEZONE = "Asia/Kolkata"

# GitHub Secrets (Environment Variables)
SENDER_EMAIL = os.getenv("SENDER_EMAIL", "").strip()
RECEIVER_EMAIL = os.getenv("RECEIVER_EMAIL", "").strip()
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
# =================================================

WMO = {
    0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime fog", 51: "Light drizzle", 53: "Drizzle",
    55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain",
    67: "Freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow",
    77: "Snow grains", 80: "Light showers", 81: "Showers",
    82: "Violent showers", 85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with hail"
}


def now():
    return datetime.now(ZoneInfo(TIMEZONE))


def say(msg):
    print(f"[{now():%H:%M:%S}] {msg}", flush=True)


def request_get(url, params=None, as_json=True):
    """HTTP GET with 3 retries."""
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    for attempt in range(1, 4):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=20)
            r.raise_for_status()
            return r.json() if as_json else r.content
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(2 * attempt)


# ---------- Weather ----------
def fetch_weather():
    d = request_get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": LATITUDE,
        "longitude": LONGITUDE,
        "timezone": TIMEZONE,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
                   "precipitation,weather_code,wind_speed_10m,wind_gusts_10m",
        "hourly": "temperature_2m,precipitation_probability,precipitation,"
                  "weather_code,wind_gusts_10m,uv_index",
        "forecast_hours": 12,
        "daily": "sunrise,sunset",
        "forecast_days": 1
    })

    p1, p2 = math.radians(LATITUDE), math.radians(d["latitude"])
    dl = math.radians(d["longitude"] - LONGITUDE)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    d["grid_km"] = 12742 * math.asin(math.sqrt(a))
    return d


def summarise_weather(d):
    h = d["hourly"]
    vals = lambda k: [v for v in h.get(k, []) if v is not None]
    return {
        "rain_chance": max(vals("precipitation_probability"), default=0),
        "rain_mm": round(sum(vals("precipitation")), 1),
        "gust": max(vals("wind_gusts_10m"), default=0),
        "uv": max(vals("uv_index"), default=0),
        "low": min(vals("temperature_2m"), default="N/A"),
        "high": max(vals("temperature_2m"), default="N/A"),
        "thunder": any(c >= 95 for c in vals("weather_code"))
    }


# ---------- News (Top 2 International & Top 2 Indian) ----------
def clean_summary(raw_text, max_chars=160):
    """Strip HTML/whitespace from an RSS description and keep a concise 2-line summary."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw_text or ""))
    text = " ".join(text.split())
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    clipped = text[:max_chars].rsplit(" ", 1)[0].rstrip(".,;:-")
    return f"{clipped}..."


def fetch_top_news(rss_urls, limit=2):
    """Fetch top headlines, links, and short summaries from RSS feeds with fallback."""
    for url in rss_urls:
        try:
            xml_data = request_get(url, as_json=False)
            root = ET.fromstring(xml_data)
            items = []
            for item in root.findall("./channel/item")[:limit]:
                title = (item.findtext("title") or "No title").strip()
                link = (item.findtext("link") or "").strip()
                summary = clean_summary(item.findtext("description") or "")
                items.append((title, link, summary))
            if items:
                return items
        except Exception:
            continue
    return [("Unable to fetch headlines right now.", "", "")]


# ---------- Report Builder ----------
def build_report():
    say("Fetching weather from Open-Meteo...")
    d = fetch_weather()
    s = summarise_weather(d)
    c, day = d["current"], d["daily"]

    say("Fetching Top 2 International & Top 2 Indian news...")
    intl_news = fetch_top_news([
        "https://feeds.bbci.co.uk/news/world/rss.xml",
        "https://www.aljazeera.com/xml/rss/all.xml"
    ], limit=2)

    india_news = fetch_top_news([
        "https://feeds.feedburner.com/ndtvnews-top-stories",
        "https://timesofindia.indiatimes.com/rssfeedstopstories.cms"
    ], limit=2)

    sunrise = (day.get("sunrise") or [""])[0][-5:] or "N/A"
    sunset = (day.get("sunset") or [""])[0][-5:] or "N/A"

    weather_sections = {
        "Current Conditions": [
            ("Sky", WMO.get(c["weather_code"], "Unknown")),
            ("Temperature", f"{c['temperature_2m']} °C (feels {c['apparent_temperature']} °C)"),
            ("Humidity", f"{c['relative_humidity_2m']} %"),
            ("Wind / Gusts", f"{c['wind_speed_10m']} / {c['wind_gusts_10m']} km/h"),
            ("Precipitation", f"{c['precipitation']} mm")
        ],
        "Next 12 Hours": [
            ("Temperature Range", f"{s['low']} to {s['high']} °C"),
            ("Rain Chance (Peak)", f"{s['rain_chance']} %"),
            ("Rain Total", f"{s['rain_mm']} mm"),
            ("Thunderstorm", "Expected" if s["thunder"] else "Not forecast"),
            ("Peak Gust", f"{s['gust']} km/h"),
            ("Peak UV Index", s["uv"]),
            ("Sunrise / Sunset", f"{sunrise} / {sunset}")
        ]
    }

    news_sections = {
        "Top 2 International News": intl_news,
        "Top 2 Indian News": india_news
    }

    title = f"Daily Weather & News Briefing: {PLACE_NAME} ({now():%d %b %Y})"
    updated_at = c.get("time", "").replace("T", " ")
    note = (f"Coordinates: {LATITUDE:.4f}, {LONGITUDE:.4f} (Grid: {d['grid_km']:.1f} km). "
            f"Updated: {updated_at} ({TIMEZONE}).")
    return title, weather_sections, news_sections, note


def to_text(report):
    title, weather_sections, news_sections, note = report
    lines = [title, "=" * len(title)]

    for name, rows in weather_sections.items():
        lines += ["", name.upper(), "-" * 50]
        lines += [f"{k:<22} {v}" for k, v in rows]

    for name, articles in news_sections.items():
        lines += ["", name.upper(), "-" * 50]
        for idx, (headline, link, summary) in enumerate(articles, 1):
            lines.append(f"{idx}. {headline}")
            if summary:
                lines.append(f"   {summary}")
            if link:
                lines.append(f"   Link: {link}")

    return "\n".join(lines + ["", note])


def to_html(report):
    title, weather_sections, news_sections, note = report
    e = lambda x: html.escape(str(x))
    cell = "padding:9px 12px;border:1px solid #d9dde1;font-size:14px;text-align:left;"
    tables = ""

    for name, rows in weather_sections.items():
        body = "".join(
            f'<tr><td style="{cell}width:38%;background:#f6f7f8;">{e(k)}</td>'
            f'<td style="{cell}">{e(v)}</td></tr>' for k, v in rows
        )
        tables += (
            f'<table width="100%" cellspacing="0" style="border-collapse:collapse;margin-top:18px;">'
            f'<tr><th colspan="2" style="{cell}background:#e9ecef;">{e(name)}</th></tr>{body}</table>'
        )

    for name, articles in news_sections.items():
        rows_html = ""
        for idx, (headline, link, summary) in enumerate(articles, 1):
            if link:
                headline_html = (
                    f'<a href="{e(link)}" style="color:#0b57d0;text-decoration:none;font-weight:600;">'
                    f'{e(headline)}</a>'
                )
            else:
                headline_html = f'<strong>{e(headline)}</strong>'
            summary_html = (
                f'<div style="margin-top:4px;font-size:13px;color:#6e7781;line-height:1.45;">'
                f'{e(summary)}</div>'
                if summary else ""
            )
            rows_html += (
                f'<tr><td style="{cell}">'
                f'<strong>{idx}.</strong> {headline_html}{summary_html}'
                f'</td></tr>'
            )
        tables += (
            f'<table width="100%" cellspacing="0" style="border-collapse:collapse;margin-top:18px;">'
            f'<tr><th style="{cell}background:#e9ecef;">{e(name)}</th></tr>{rows_html}</table>'
        )

    return (
        f'<html><body style="margin:0;padding:20px;font-family:Arial,sans-serif;'
        f'color:#33383d;background:#ffffff;"><div style="max-width:620px;margin:auto;">'
        f'<h2 style="font-size:18px;font-weight:600;margin-bottom:4px;">{e(title)}</h2>'
        f'{tables}'
        f'<p style="font-size:12px;color:#70767c;margin-top:16px;">{e(note)}</p>'
        f'</div></body></html>'
    )


# ---------- Email Sender ----------
def send_email(report):
    if not all([SENDER_EMAIL, RECEIVER_EMAIL, GMAIL_APP_PASSWORD]):
        msg = "Missing SENDER_EMAIL, RECEIVER_EMAIL, or GMAIL_APP_PASSWORD."
        if os.getenv("GITHUB_ACTIONS") == "true":
            raise SystemExit(msg)
        say(f"Email skipped ({msg} Add them to .env for local email sending.)")
        return

    msg = EmailMessage()
    msg["Subject"] = report[0]
    msg["From"] = SENDER_EMAIL
    msg["To"] = RECEIVER_EMAIL
    msg.set_content(to_text(report))
    msg.add_alternative(to_html(report), subtype="html")

    for attempt in range(1, 4):
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30, context=ssl.create_default_context()) as smtp:
                smtp.login(SENDER_EMAIL, GMAIL_APP_PASSWORD)
                smtp.send_message(msg)
            say(f"Email sent successfully to {RECEIVER_EMAIL}")
            return
        except smtplib.SMTPAuthenticationError:
            raise SystemExit("Gmail rejected login. Check your 16-character App Password.")
        except (smtplib.SMTPException, OSError) as e:
            if attempt == 3:
                raise
            say(f"Attempt {attempt} failed: {e}")
            time.sleep(5)


def main():
    report = build_report()
    print("\n" + to_text(report) + "\n", flush=True)
    send_email(report)


if __name__ == "__main__":
    main()
