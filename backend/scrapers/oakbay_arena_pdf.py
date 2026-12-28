"""Oak Bay Recreation Centre arena drop-in skates.

The season chart is a weekly grid (read with oakbay_grid) whose cards carry their own
end dates. Under it the chart lists spring break cancellations and one-off holiday and
Pro-D Day skates. A holiday chart, when one has been saved by hand, covers the break
before the season starts.
"""

import hashlib
import re
from datetime import date, datetime, timedelta

import requests

from scrapers.base import BaseScraper
from scrapers.oakbay_grid import (
    DROPIN_PAGE_URL,
    MONTHS,
    TIME_RE,
    _clock,
    _month_number,
    _normalize,
    holiday_pdf,
    occurrence_dates,
    read_cards,
    read_dated_cards,
    schedule_pdf,
    schedule_range,
)


VENUE = "Oak Bay Recreation Centre"
# Leagues are registered programs, not drop-in ice.
NOT_DROP_IN_RE = re.compile(r"league|regist\w*\s+program", re.I)
# "Spring Break March 15 - 19 (Over 40 & 50 and Monday O60's Duffer Hockey Sessions cancelled)"
CANCELLED_RE = re.compile(
    rf"\b({MONTHS})[a-z]*\.?\s+(\d{{1,2}})\s*[-–]\s*(\d{{1,2}})\s*\(([^)]*?cancel+ed)\)",
    re.I,
)
# "Holiday & Pro D Skates 1:30-3pm" then lines like "Pro D Day Skates – Feb 12".
EXTRA_SKATES_RE = re.compile(r"holiday\s*&\s*pro\s*d\s+skates\s+(\S+\s*[-–]\s*\S+)", re.I)
EXTRA_SKATE_LINE_RE = re.compile(
    rf"((?:pro\s*d|holiday|spring\s+break)[\w ]*?skate)s?\s*[-–]\s*({MONTHS})[a-z]*\.?\s+(\d{{1,2}}(?:\s*,\s*\d{{1,2}})*)",
    re.I,
)


class OakBayArenaPDFScraper(BaseScraper):
    def __init__(self):
        super().__init__("oakbay_arena_pdf", "Oak Bay")
        self.venue_name = VENUE
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Mozilla/5.0"})

    def _discover_pdf_url(self) -> str:
        response = self.session.get(DROPIN_PAGE_URL, timeout=30)
        response.raise_for_status()
        matches = re.findall(
            r'https://www\.oakbay\.ca/wp-content/uploads/[^"\']+(?:Arena|Skating)-Drop-in-Schedule[^"\']+\.pdf',
            response.text,
            re.I,
        )
        if not matches:
            raise ValueError("Could not find Oak Bay arena PDF")
        # Uploads are filed by year/month, so the latest path is the current schedule.
        return sorted(set(matches))[-1]

    def _cancellations(self, text: str, year: int) -> list[tuple[date, date, list[str], int | None]]:
        """(first, last, ages, weekday) spans of duffer hockey the chart cancels."""
        spans = []
        for month, first, last, inner in CANCELLED_RE.findall(text):
            start = date(year, _month_number(month), int(first))
            end = date(year, _month_number(month), int(last))
            for match in re.finditer(r"(Monday\s+)?(?:Over|O)\s*(\d{2})((?:\s*&\s*\d{2})*)", inner, re.I):
                ages = [match.group(2)] + re.findall(r"\d{2}", match.group(3))
                spans.append((start, end, ages, 0 if match.group(1) else None))
        return spans

    def _extra_skates(self, text: str, year: int) -> list[tuple[str, date, datetime, datetime]]:
        times = EXTRA_SKATES_RE.search(text)
        if not times:
            return []
        clock = TIME_RE.search(times.group(1))
        if not clock:
            return []
        start_raw, start_mer, end_raw, end_mer = clock.groups()
        start, end = _clock(start_raw, start_mer or end_mer), _clock(end_raw, end_mer)
        skates = []
        for title, month, days in EXTRA_SKATE_LINE_RE.findall(text[times.end():]):
            title = " ".join(title.split()).title().replace("Pro D", "Pro-D")
            for day in re.findall(r"\d{1,2}", days):
                when = date(year, _month_number(month), int(day))
                skates.append((title, when, datetime.combine(when, start), datetime.combine(when, end)))
        return skates

    def _event(self, title: str, start_dt: datetime, end_dt: datetime, notes: str, url: str) -> dict:
        source_key = f"{self.venue_name}|{title}|{start_dt.isoformat()}"
        source_hash = hashlib.md5(source_key.encode("utf-8")).hexdigest()[:16]
        description = "Oak Bay arena drop-in PDF schedule."
        notes = re.sub(r"\(?ends?\s*[-–]?\s*[A-Za-z]+\.?\s+\d{1,2}\)?", "", notes, flags=re.I).strip()
        if notes:
            description += f" {notes}"
        return {
            "source_id": f"{self.source_id_prefix}_{source_hash}",
            "title": title,
            "venue_name": self.venue_name,
            "facility_name": "Arena",
            "start_time": start_dt,
            "end_time": end_dt,
            "price": "",
            "description": description,
            "booking_url": url,
        }

    def scrape(self):
        print(f"[{self.municipality}] Starting Oak Bay arena PDF scrape...")
        pdf_bytes, pdf_url = schedule_pdf("arena", self.session, self._discover_pdf_url)
        cards, page_text = read_cards(pdf_bytes, [], default_section=VENUE)
        start_date, end_date = schedule_range(page_text)
        text = _normalize(page_text)
        cancelled = self._cancellations(text, end_date.year)
        today = datetime.now().date()

        events = []
        seen_ids = set()

        def add(event: dict) -> None:
            if event["source_id"] not in seen_ids:
                seen_ids.add(event["source_id"])
                events.append(event)

        for card in cards:
            # A league card's "*registred program" line can spill onto the card below.
            title = re.sub(r"^\*?regist\w*\s+program\s*", "", card.title, flags=re.I)
            if NOT_DROP_IN_RE.search(title):
                continue
            for day in occurrence_dates(card, start_date, end_date):
                if any(
                    first <= day <= last
                    and (weekday is None or day.weekday() == weekday)
                    and any(re.search(rf"\bover\s*{age}\b", title, re.I) for age in ages)
                    for first, last, ages, weekday in cancelled
                ):
                    continue
                add(self._event(
                    title,
                    datetime.combine(day, card.start),
                    datetime.combine(day, card.end),
                    card.notes,
                    pdf_url,
                ))

        for title, day, start_dt, end_dt in self._extra_skates(text, end_date.year):
            if day >= today:
                add(self._event(title, start_dt, end_dt, "", pdf_url))

        holiday = holiday_pdf("arena")
        if holiday:
            for card in read_dated_cards(holiday, VENUE):
                if card.day < today or NOT_DROP_IN_RE.search(card.title):
                    continue
                start_dt = datetime.combine(card.day, card.start)
                end_dt = datetime.combine(card.day, card.end)
                if end_dt <= start_dt:
                    end_dt += timedelta(days=1)
                add(self._event(card.title, start_dt, end_dt, card.notes, pdf_url))

        if not events:
            raise ValueError(f"Oak Bay arena PDF produced no sessions: {pdf_url}")
        print(f"[{self.municipality}] Oak Bay arena PDF normalized {len(events)} events.")
        # The chart is the whole season, so republishing it in full drops superseded rows.
        self.replace_existing_events()
        self.save_events(events)
        return events
