"""Shared reader for Oak Bay's weekly drop-in grid PDFs.

The racquet sports and group fitness schedules are tables with one day per column
and one session card per cell (title lines, then a time line, then optional notes).
Reading the table cells and word positions keeps neighbouring columns and stacked
cards apart, which plain layout text does not.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path

import pdfplumber


# oakbay.ca has answered every automated request with an Anubis bot check since
# Dec 2026. Schedules saved by hand in a browser go here (see REFRESH.md) and are
# read in place of the download while they exist.
MANUAL_DIR = Path(__file__).resolve().parent.parent / "data" / "oakbay_manual"


DROPIN_PAGE_URL = "https://www.oakbay.ca/parks-recreation/programs-registration-services/drop-in-schedules/"


def manual_file(name: str) -> Path | None:
    """The hand-saved copy of one Oak Bay schedule, if there is one."""
    path = MANUAL_DIR / name
    if path.exists():
        print(f"[Oak Bay] Using hand-saved {path.relative_to(MANUAL_DIR.parent.parent)}")
        return path
    return None


def schedule_pdf(name: str, session, discover) -> tuple[bytes, str]:
    """A season schedule PDF and the link to show for it.

    The hand-saved data/oakbay_manual/<name>.pdf wins; otherwise `discover()` finds
    the PDF on oakbay.ca and it is downloaded.
    """
    path = manual_file(f"{name}.pdf")
    if path:
        return path.read_bytes(), DROPIN_PAGE_URL
    url = discover()
    response = session.get(url, timeout=30)
    response.raise_for_status()
    return response.content, url


def holiday_pdf(name: str) -> bytes | None:
    """The hand-saved holiday chart data/oakbay_manual/holiday_<name>.pdf, if any."""
    path = manual_file(f"holiday_{name}.pdf")
    return path.read_bytes() if path else None


DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
TIME_RE = re.compile(
    r"(\d{1,2}(?::\d{2})?)\s*(am|pm)?\s*[-–]\s*(\d{1,2}(?::\d{2})?)\s*(am|pm)",
    re.I,
)
MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
MONTH_DAY_RE = re.compile(rf"\b({MONTHS})[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", re.I)
DATE_WINDOW_RE = re.compile(
    rf"\b({MONTHS})[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*[-–]\s*(?:({MONTHS})[a-z]*\.?\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\b",
    re.I,
)
SCHEDULE_RANGE_RE = re.compile(
    rf"\b({MONTHS})[a-z]*\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*[-–]\s*({MONTHS})[a-z]*\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})",
    re.I,
)
# Lines under a card's time that qualify it rather than start the next card.
NOTE_LINE_RE = re.compile(
    rf"^\*?(\(|no\s+session|cancel+ed\b|start(?:s|ing)?\b|ends?\b|free\s+admission|(?:{MONTHS})[a-z]*\.?\s+\d)",
    re.I,
)
# Cells touching within this many points belong to the same stacked card.
STACK_GAP = 2.0


@dataclass
class Card:
    section: str
    weekday: int
    title: str
    start: time
    end: time
    notes: str
    raw_time: str


@dataclass
class DatedCard:
    section: str
    day: date
    title: str
    start: time
    end: time
    notes: str


# Holiday grids print closures across cells ("POOL OPENS @12pm", "Closed 2 pm");
# such a cell ends the card above it instead of starting a title.
CLOSURE_CELL_RE = re.compile(
    r"\bclosed\b|\bcloses\b|\bopens?\s*@|happy\s+holidays|no\s+classes|gym\s+reserved",
    re.I,
)
# A superscript ordinal can come out ahead of its weekday ("28th Monday").
DAY_HEADER_RE = re.compile(
    r"^(?:(\d{1,2})(?:st|nd|rd|th)?\s+)?(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b\s*(.*)$"
)
DATE_ONLY_RE = re.compile(rf"^(?:(?:{MONTHS})[a-z]*\.?\s+)?\d{{1,2}}(?:st|nd|rd|th)?$", re.I)


def _month_number(token: str) -> int:
    return datetime.strptime(token[:3].title(), "%b").month


def _clock(value: str, meridiem: str) -> time:
    if ":" not in value:
        value = f"{value}:00"
    return datetime.strptime(f"{value}{meridiem.lower()}", "%I:%M%p").time()


def _normalize(text: str) -> str:
    # Rejoin meridiems the PDF kerns apart ("7:00a m") before matching times.
    text = re.sub(r"(\d)\s*([ap])\s+m\b", r"\1\2m", text, flags=re.I)
    return " ".join(text.split())


def schedule_range(text: str) -> tuple[date, date]:
    """Read 'September 8th – December 20th, 2026' off the schedule heading."""
    match = SCHEDULE_RANGE_RE.search(_normalize(text))
    if not match:
        raise ValueError("Could not parse Oak Bay schedule date range")
    start_month, start_day, end_month, end_day, year = match.groups()
    start = date(int(year), _month_number(start_month), int(start_day))
    end = date(int(year), _month_number(end_month), int(end_day))
    if end < start:
        start = start.replace(year=start.year - 1)
    return start, end


def _page_cells(page) -> tuple[list[tuple], dict[tuple, str], dict[tuple, float]]:
    """The table cells on a page, the text inside each one and where that text starts."""
    cells = sorted({tuple(cell) for table in page.find_tables() for cell in table.cells})
    words = page.extract_words(x_tolerance=1.5, y_tolerance=2)

    # Each word belongs to the smallest cell holding its centre, so text drawn
    # across a cell edge is counted once.
    cell_words: dict[tuple, list[dict]] = {}
    for word in words:
        cx = (word["x0"] + word["x1"]) / 2
        cy = (word["top"] + word["bottom"]) / 2
        holders = [c for c in cells if c[0] <= cx <= c[2] and c[1] <= cy <= c[3]]
        if not holders:
            # Text set on a cell's bottom border still belongs to that cell.
            holders = [
                c for c in cells
                if c[0] <= cx <= c[2] and c[1] - STACK_GAP <= cy <= c[3] + STACK_GAP
            ]
        if holders:
            cell = min(holders, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]))
            cell_words.setdefault(cell, []).append(word)

    def cell_text(cell) -> str:
        ordered = sorted(cell_words.get(cell, []), key=lambda w: (round(w["top"] / 3), w["x0"]))
        return _normalize(" ".join(w["text"] for w in ordered))

    text_tops = {cell: min(w["top"] for w in found) for cell, found in cell_words.items()}
    return cells, {cell: cell_text(cell) for cell in cells}, text_tops


def _column_cards(
    column: list[tuple],
    texts: dict[tuple, str],
    section_for,
    separator_re=None,
    repeat_title: bool = False,
) -> list[dict]:
    """Split one day's cells, top to bottom, into session cards.

    With `repeat_title`, a time printed under another card's time is a second slot
    of that card ("Court Rental 11:30-12:30pm 12:30-1:30pm").
    """
    cards: list[dict] = []
    pending: list[str] = []
    last_bottom = None
    last_card: dict | None = None
    for cell in column:
        text = texts[cell]
        section = section_for(cell[1])
        contiguous = last_bottom is not None and cell[1] - last_bottom <= STACK_GAP
        if not contiguous:
            pending = []
            last_card = None
        last_bottom = cell[3]
        # Empty sub-cells sit inside stacked cards, so they keep the stack going.
        if not section or not text:
            continue

        if separator_re and not TIME_RE.search(text) and separator_re.search(text):
            pending = []
            last_card = None
            continue

        continues_note = bool(last_card and last_card["notes"].endswith(("&", ",", "-")))
        if last_card and not pending and not TIME_RE.search(text) and (NOTE_LINE_RE.search(text) or continues_note):
            last_card["notes"] = f"{last_card['notes']} {text}".strip()
            continue

        # Stacked sub-cells can split one time ("11:30am-" / "1:30pm") or hold two
        # sessions, so read every complete time in the joined stack.
        buffer = " ".join(pending + [text])
        matches = list(TIME_RE.finditer(buffer))
        if not matches:
            pending.append(text)
            last_card = None
            continue

        cursor = 0
        previous_title = last_card["title"] if last_card and not pending else None
        for match in matches:
            title = " ".join(buffer[cursor: match.start()].replace("*", " ").split())
            cursor = match.end()
            if not title and repeat_title:
                title = previous_title
            if not title:
                continue
            previous_title = title
            start_raw, start_mer, end_raw, end_mer = match.groups()
            start = _clock(start_raw, start_mer or end_mer)
            end = _clock(end_raw, end_mer)
            if not start_mer and start >= end:
                start = _clock(start_raw, "am")
            last_card = {
                "section": section, "title": title, "start": start, "end": end,
                "notes": "", "raw_time": match.group(0),
            }
            cards.append(last_card)
        pending = []
        trailing = buffer[cursor:].strip()
        if trailing and last_card:
            last_card["notes"] = trailing
    return cards


def read_cards(pdf_bytes: bytes, sections: list[str], default_section: str | None = None) -> tuple[list[Card], str]:
    """Return the session cards on page 1 and the page text.

    A grid with no venue headings (the arena chart) takes `default_section`.
    """
    with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
        page = pdf.pages[0].dedupe_chars()
        page_text = page.extract_text() or ""
        cells, texts, _ = _page_cells(page)

    headers = {}
    for cell, text in texts.items():
        if text in DAY_NAMES and text not in headers:
            headers[text] = cell
    missing = [day for day in DAY_NAMES if day not in headers]
    if missing:
        raise ValueError(f"Oak Bay grid is missing day headers: {', '.join(missing)}")
    header_bottom = min(cell[3] for cell in headers.values())

    section_marks = sorted(
        (cell[1], name)
        for cell, text in texts.items()
        for name in sections
        if text.lower() == name.lower()
    )
    if not section_marks:
        if not default_section:
            raise ValueError("Oak Bay grid has no recognised venue sections")
        section_marks = [(header_bottom, default_section)]

    def section_for(top: float) -> str | None:
        current = None
        for mark_top, name in section_marks:
            if mark_top <= top:
                current = name
        return current

    cards: list[Card] = []
    for weekday, day in enumerate(DAY_NAMES):
        hx0, _, hx1, _ = headers[day]
        width = hx1 - hx0
        column = sorted(
            (
                cell for cell in texts
                if cell[1] >= header_bottom - 1
                and hx0 - 8 <= (cell[0] + cell[2]) / 2 <= hx1 + 8
                and (cell[2] - cell[0]) <= width * 1.6
                and texts[cell] not in DAY_NAMES
            ),
            key=lambda c: c[1],
        )
        for found in _column_cards(column, texts, section_for):
            cards.append(Card(weekday=weekday, **found))

    return cards, page_text


def _window(text: str) -> tuple[date, date]:
    """The first and last dates a holiday chart mentions ('December 21, 2026 – January 3')."""
    today = date.today()
    found = []
    for month, day in MONTH_DAY_RE.findall(_normalize(text)):
        candidates = [date(year, _month_number(month), int(day)) for year in (today.year - 1, today.year, today.year + 1)]
        found.append(min(candidates, key=lambda d: abs((d - today).days)))
    if not found:
        raise ValueError("Could not find the dates of the Oak Bay holiday chart")
    return min(found), max(found)


def read_dated_cards(
    pdf_bytes: bytes,
    default_section: str,
    sections: dict[str, str] | None = None,
) -> list[DatedCard]:
    """Session cards from a holiday chart, whose columns are dates, on every page.

    Columns are headed "Monday December 28", "Friday 1st" or a bare weekday with the
    date in the cell under it, and a page can hold two weeks. `sections` maps text
    that heads a part of the page (matched anywhere in a cell) to its section name.
    """
    sections = sections or {}
    cards: list[DatedCard] = []
    with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
        pages = [page.dedupe_chars() for page in pdf.pages]
        all_text = " ".join(page.extract_text() or "" for page in pages)
        window_start, window_end = _window(all_text)
        last_date = window_start - timedelta(days=1)
        for page in pages:
            cells, texts, text_tops = _page_cells(page)
            words = page.extract_words(x_tolerance=1.5, y_tolerance=2)

            # Day headers, widest first so a nested "Saturday" cell folds into
            # the "Saturday December 19" cell around it.
            headers: list[dict] = []
            for cell in sorted(cells, key=lambda c: -(c[2] - c[0]) * (c[3] - c[1])):
                match = DAY_HEADER_RE.match(texts[cell])
                if not match or len(texts[cell]) > 32:
                    continue
                cx = (cell[0] + cell[2]) / 2
                if any(abs(cx - h["cx"]) < 15 and abs(cell[1] - h["cell"][1]) < 20 for h in headers):
                    continue
                rest = " ".join(part for part in (match.group(1), match.group(3)) if part)
                if not rest:
                    # The date sits in the cells just under a bare weekday.
                    below = [
                        w["text"] for w in words
                        if cell[3] - 1 <= w["top"] <= cell[3] + 30
                        and cell[0] - 4 <= (w["x0"] + w["x1"]) / 2 <= cell[2] + 4
                    ]
                    rest = " ".join(below)
                day_match = re.search(rf"(?:({MONTHS})[a-z]*\.?\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\b", rest, re.I)
                headers.append({"cell": cell, "cx": cx, "weekday": DAY_NAMES.index(match.group(2)), "day": day_match})

            # Group headers into rows (two weeks to a page) and date every column.
            rows: list[list[dict]] = []
            for header in sorted(headers, key=lambda h: h["cell"][1]):
                if rows and abs(header["cell"][1] - rows[-1][0]["cell"][1]) < 15:
                    rows[-1].append(header)
                else:
                    rows.append([header])
            for row in rows:
                row.sort(key=lambda h: h["cx"])
                for header in row:
                    header["date"] = None
                    if header["day"]:
                        month_token, day_number = header["day"].groups()
                        current = window_start - timedelta(days=7)
                        while current <= window_end + timedelta(days=7):
                            if (
                                current.day == int(day_number)
                                and current.weekday() == header["weekday"]
                                and (not month_token or current.month == _month_number(month_token))
                            ):
                                header["date"] = current
                                break
                            current += timedelta(days=1)
                anchor = next((i for i, h in enumerate(row) if h["date"]), None)
                for i, header in enumerate(row):
                    if header["date"] is None:
                        if anchor is not None:
                            header["date"] = row[anchor]["date"] + timedelta(days=i - anchor)
                        else:
                            # No dates in the row: carry on from the last dated column.
                            step = (header["weekday"] - last_date.weekday()) % 7 or 7
                            header["date"] = last_date + timedelta(days=step)
                    last_date = max(last_date, header["date"])

            section_marks = sorted(
                (cell[1], name)
                for cell, text in texts.items()
                for key, name in sections.items()
                if key.lower() in text.lower()
            )

            def section_for(top: float) -> str:
                current = default_section
                for mark_top, name in section_marks:
                    if mark_top <= top:
                        current = name
                return current

            header_cells = {h["cell"] for row in rows for h in row}
            for index, row in enumerate(rows):
                row_bottom = max(h["cell"][3] for h in row)
                next_top = rows[index + 1][0]["cell"][1] if index + 1 < len(rows) else float("inf")
                for header in row:
                    hx0, _, hx1, _ = header["cell"]
                    width = hx1 - hx0
                    column = sorted(
                        (
                            cell for cell in texts
                            if row_bottom - 1 <= cell[1] < next_top - 1
                            and hx0 - 8 <= (cell[0] + cell[2]) / 2 <= hx1 + 8
                            and (cell[2] - cell[0]) <= width * 1.6
                            and cell not in header_cells
                            and not DATE_ONLY_RE.match(texts[cell])
                        ),
                        # A tall cell can wrap the title cells of its own card, so
                        # read cells in the order their text starts.
                        key=lambda c: text_tops.get(c, c[1]),
                    )
                    for found in _column_cards(column, texts, section_for, CLOSURE_CELL_RE, repeat_title=True):
                        found.pop("raw_time")
                        if found["end"] >= time(23, 0):
                            # Nothing runs past 10pm, so "10:00-11:30pm" is a typo for am.
                            found["start"] = time(found["start"].hour % 12, found["start"].minute)
                            found["end"] = time(found["end"].hour % 12, found["end"].minute)
                        cards.append(DatedCard(day=header["date"], **found))
    return cards


def _note_dates(notes: str, year: int) -> list[date]:
    """Dates named in a 'No session Oct 6 & Dec 8' note, carrying the month forward."""
    found = []
    month = None
    for token in (m.group(0) for m in re.finditer(rf"(?:{MONTHS})[a-z]*\.?|\d{{1,2}}", notes, re.I)):
        if token.isdigit():
            if month:
                found.append(date(year, month, int(token)))
        else:
            month = _month_number(token)
    return found


def occurrence_dates(
    card: Card,
    start_date: date,
    end_date: date,
    skip_dates: set[date] = frozenset(),
) -> list[date]:
    """Dates a weekly card runs, honouring its own notes and the schedule range."""
    first = max(date.today(), start_date)
    last = end_date
    excluded = set(skip_dates)
    notes = card.notes

    no_session = re.search(r"(?:no\s+session|cancel+ed|closed)(.*)", notes, re.I)
    qualifiers = notes[: no_session.start()] if no_session else notes
    if no_session:
        excluded.update(_note_dates(no_session.group(1), start_date.year))
        excluded.update(d.replace(year=end_date.year) for d in _note_dates(no_session.group(1), end_date.year))

    window = DATE_WINDOW_RE.search(qualifiers)
    if window:
        s_month, s_day, e_month, e_day = window.groups()
        run_start = date(start_date.year, _month_number(s_month), int(s_day))
        run_end = date(start_date.year, _month_number(e_month or s_month), int(e_day))
        if run_end < run_start:
            run_end = run_end.replace(year=run_end.year + 1)
        first, last = max(first, run_start), min(last, run_end)
    else:
        starts = re.search(r"start(?:s|ing)?\s+" + MONTH_DAY_RE.pattern, qualifiers, re.I)
        if starts:
            first = max(first, date(start_date.year, _month_number(starts.group(1)), int(starts.group(2))))
        # "(ends – June 14)" on a chart that runs past the session's own last day.
        ends = re.search(r"\bends?\s*[-–]?\s*" + MONTH_DAY_RE.pattern, qualifiers, re.I)
        if ends:
            run_end = date(start_date.year, _month_number(ends.group(1)), int(ends.group(2)))
            if run_end < start_date:
                run_end = run_end.replace(year=run_end.year + 1)
            last = min(last, run_end)

    dates = []
    current = first
    while current <= last:
        if current.weekday() == card.weekday and current not in excluded:
            dates.append(current)
        current += timedelta(days=1)
    return dates


def bc_statutory_holidays(year: int) -> set[date]:
    """BC statutory holidays, for schedules that say classes do not run on them."""
    def nth_weekday(month: int, weekday: int, n: int) -> date:
        current = date(year, month, 1)
        while current.weekday() != weekday:
            current += timedelta(days=1)
        return current + timedelta(weeks=n - 1)

    def easter() -> date:
        a, b, c = year % 19, year // 100, year % 100
        d, e = b // 4, b % 4
        f = (b + 8) // 25
        g = (b - f + 1) // 3
        h = (19 * a + b - d - g + 15) % 30
        i, k = c // 4, c % 4
        l = (32 + 2 * e + 2 * i - h - k) % 7
        m = (a + 11 * h + 22 * l) // 451
        month = (h + l - 7 * m + 114) // 31
        day = ((h + l - 7 * m + 114) % 31) + 1
        return date(year, month, day)

    victoria_day = date(year, 5, 24)
    while victoria_day.weekday() != 0:
        victoria_day -= timedelta(days=1)

    return {
        date(year, 1, 1),
        nth_weekday(2, 0, 3),  # Family Day
        easter() - timedelta(days=2),  # Good Friday
        victoria_day,
        date(year, 7, 1),
        nth_weekday(8, 0, 1),  # BC Day
        nth_weekday(9, 0, 1),  # Labour Day
        date(year, 9, 30),  # National Day for Truth and Reconciliation
        nth_weekday(10, 0, 2),  # Thanksgiving
        date(year, 11, 11),
        date(year, 12, 25),
    }
