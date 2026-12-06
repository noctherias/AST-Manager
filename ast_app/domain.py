"""Business rules translated from the supplied cells; no Excel runtime."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import re

KINDS = {"vacation": "Ferien", "overtime": "Überzeit", "sick": "Krankheit", "accident": "Unfall"}
TIME_CODES = {
    "": "Keine Abweichung",
    "F": "Ferien",
    "Z": "Überzeit bezogen",
    "K": "Krankheit",
    "U": "Unfall",
    "M": "Andere begründete Minderzeit",
    "H": "Feiertag",
}
MILITARY_REASON = "MIL"  # Form selection; stored as M so Excel and older apps can read it.
MILITARY_NOTES = ("militär", "militärdienst", "militaer", "militaerdienst")
TIME_REASON_CHOICES = {**TIME_CODES, MILITARY_REASON: "Militärdienst · ohne Ferienabzug"}
VACATION_DEDUCTION_CODES = {"F", "Z"}
ABSENCE_TIME_CODES = VACATION_DEDUCTION_CODES | {"K", "U", "M", "H"}

# Codes from exports and databases created before the simplified code system.
LEGACY_TIME_CODES = {
    "FG": "F", "KO": "F", "G": "F", "UH": "F",
    "KG": "K", "KT": "K", "KR": "K",
    "UG": "U", "UT": "U", "A": "U", "AR": "U",
    "KAG": "M", "KAT": "M", "BM": "M", "KU": "M", "KA": "M",
    "E1": "M", "E2": "M", "E3": "M", "E4": "M", "E5": "M",
    "FA": "H", "T": "H", "FT": "H", "HO": "", "B": "", "BD": "",
}


def normalize_time_code(value) -> str:
    code = str(value or "").strip().upper()
    return LEGACY_TIME_CODES.get(code, code)


def is_military_note(note) -> bool:
    label = str(note or "").split(":", 1)[0].strip().casefold()
    return label in MILITARY_NOTES


def is_military_record(record: dict) -> bool:
    code = normalize_time_code(record.get("code"))
    return code == MILITARY_REASON or (code in {"M", "F"} and is_military_note(record.get("note")))


def time_record_code(record: dict) -> str:
    code = normalize_time_code(record.get("code"))
    if is_military_record(record):
        return "M"
    return code
SALARY_AMOUNTS = [
    ("1", "1 · Lohn / Rente"),
    ("2-1", "2.1 · Verpflegung und Unterkunft"),
    ("2-2", "2.2 · Privatanteil Geschäftswagen"),
    ("2-3-2", "2.3 · Andere Gehaltsnebenleistungen"),
    ("3-2", "3 · Unregelmässige Leistungen"),
    ("4-2", "4 · Kapitalleistungen"),
    ("5", "5 · Beteiligungsrechte"),
    ("6", "6 · Verwaltungsratsentschädigungen"),
    ("7-1-2", "7 · Andere Leistungen"),
    ("9", "9 · AHV / IV / EO / ALV / NBUV"),
    ("10-1", "10.1 · Ordentliche BVG-Beiträge"),
    ("10-2", "10.2 · BVG-Einkauf"),
    ("12", "12 · Quellensteuer"),
    ("13-1-1-2", "13.1.1 · Reise, Verpflegung, Übernachtung"),
    ("13-1-2-2", "13.1.2 · Übrige effektive Spesen"),
    ("13-2-1-2", "13.2.1 · Repräsentationsspesen"),
    ("13-2-2-2", "13.2.2 · Autospesen"),
    ("13-2-3-2", "13.2.3 · Übrige Pauschalspesen"),
    ("13-3", "13.3 · Weiterbildung"),
]
SALARY_TEXT = [
    ("2-3-1", "2.3 · Art der Nebenleistung"), ("3-1", "3 · Art der unregelmässigen Leistung"),
    ("4-1", "4 · Art der Kapitalleistung"), ("7-1", "7 · Art der anderen Leistung"),
    ("13-1-2-1", "13.1.2 · Art der übrigen Spesen"), ("13-2-3-1", "13.2.3 · Art der Pauschalspesen"),
    ("14-1", "14 · Weitere Gehaltsnebenleistungen"), ("14-2", "14 · Fortsetzung"),
    ("15-1", "15 · Bemerkungen"), ("15-2", "15 · Fortsetzung"),
]
SALARY_FLAGS = [("F", "Unentgeltliche Beförderung zum Arbeitsort"),
                ("G", "Kantinenverpflegung / Lunch-Checks"),
                ("13-1-1-1", "13.1.1 · Spesen nach Vorgaben der Wegleitung (Kreuz)")]
GROSS_FIELDS = [n for n, _ in SALARY_AMOUNTS[:9]]
DEDUCTION_FIELDS = ["9", "10-1", "10-2"]


def units(value, scale=100) -> int:
    """Exact cents/hundredths of an hour; reject silent rounding."""
    try:
        d = Decimal(str(value).strip().replace("'", "").replace("’", "").replace(" ", "").replace(",", "."))
        n = d * scale
        if not d.is_finite() or n != n.to_integral_value():
            raise ValueError("Bitte höchstens zwei Nachkommastellen eingeben.")
        return int(n)
    except (InvalidOperation, TypeError):
        raise ValueError("Bitte eine gültige Zahl eingeben.") from None


def number(value: int, suffix="") -> str:
    return f"{value / 100:,.2f}".replace(",", "’") + suffix


def chf(value: int) -> str:
    return "CHF " + number(value)


def iso(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        raise ValueError("Bitte ein gültiges Datum auswählen.") from None


def display_date(value: str | None) -> str:
    return date.fromisoformat(value).strftime("%d.%m.%Y") if value else "–"


def vacation_target(employee: dict, year: int, employment_start: str | date | None = None) -> int:
    """Annual vacation entitlement in hundredths of an hour."""
    if employee.get("kind") == "apprentice":
        annual = 21625
    else:
        annual = 17300
    birth = str(employee.get("birth_date") or "").strip()
    if birth and employee.get("kind") != "apprentice":
        born = date.fromisoformat(birth)
        age = int(year) - born.year
        if age >= 50:
            annual = int(employee.get("allowance") or 17300)
    if not employment_start:
        return annual
    start = date.fromisoformat(employment_start) if isinstance(employment_start, str) else employment_start
    first, last = date(int(year), 1, 1), date(int(year), 12, 31)
    if start <= first:
        return annual
    if start > last:
        return 0
    # The first employment year is credited exactly by calendar days. This
    # also handles leap years without a special case.
    employed_days = (last - start).days + 1
    year_days = (last - first).days + 1
    return round(annual * employed_days / year_days)


def scheduled_work_minutes(value: str | date) -> int:
    """Regular AST working time: Mon–Thu 8.75 h, Fri 8.25 h."""
    workday = date.fromisoformat(value) if isinstance(value, str) else value
    if workday.weekday() < 4:
        return 8 * 60 + 45
    if workday.weekday() == 4:
        return 8 * 60 + 15
    return 0


def _easter_sunday(year: int) -> date:
    """Gregorian Easter date, used by the AST holiday calendar."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=16)
def company_holidays(year: int) -> frozenset[date]:
    """Full-day holidays configured by the original AST Excel template."""
    easter = _easter_sunday(year)
    return frozenset({
        date(year, 1, 1), date(year, 1, 2),
        easter - timedelta(days=2), easter, easter + timedelta(days=1),
        easter + timedelta(days=39), easter + timedelta(days=49), easter + timedelta(days=50),
        date(year, 8, 1), date(year, 12, 25), date(year, 12, 26), date(year, 12, 31),
    })


def calendar_work_minutes(value: str | date) -> int:
    day = date.fromisoformat(value) if isinstance(value, str) else value
    return 0 if day in company_holidays(day.year) else scheduled_work_minutes(day)


def worked_minutes(record: dict) -> int:
    """Return the entered minutes, with compatibility for old clock records."""
    if is_military_record(record):
        return 0
    direct = record.get("worked_minutes")
    if direct is not None:
        return max(0, int(direct))
    total = 0
    for start, end in ((record.get("start_1"), record.get("end_1")),
                       (record.get("start_2"), record.get("end_2"))):
        if start is not None and end is not None:
            total += (int(end) - int(start)) % 1440
    return max(0, total - int(record.get("break_minutes") or 0))


def effective_work_minutes(record: dict) -> int:
    """Return actual work after interpreting absence entries.

    The single hours field contains work hours on a normal/home-office day and
    absence hours when the selected reason is vacation, sickness, accident or
    another justified shortfall.
    """
    if is_military_record(record):
        return 0
    entered = worked_minutes(record)
    code = time_record_code(record)
    if code in ABSENCE_TIME_CODES:
        return max(0, calendar_work_minutes(record["day"]) - entered)
    return entered


def target_work_minutes(record: dict) -> int:
    """Return the comparison target, including full and partial holidays.

    A holiday entry equal to the regular daily schedule represents a full
    holiday and therefore has a zero target.  A smaller holiday entry records
    a shortened day (for example one hour before a holiday) and keeps the
    normal daily target.
    """
    scheduled = calendar_work_minutes(record["day"])
    if normalize_time_code(record.get("code")) == "H" and worked_minutes(record) >= scheduled:
        return 0
    return scheduled


def report_time_record(record: dict) -> dict:
    """Use the same holiday and legacy-overtime interpretation in all views."""
    day = date.fromisoformat(record["day"])
    code = time_record_code(record)
    if day in company_holidays(day.year) and code in ABSENCE_TIME_CODES - {"H"}:
        return {**record, "code": "H", "worked_minutes": 0}
    note = " ".join(str(record.get("note") or "").casefold().split())
    if (not is_military_record(record) and code in ("", "F", "M")
            and re.search(r"\b(?:überzeit|ueberzeit) eingezogen\b", note)
            and not re.search(r"\b(?:keine|nicht) (?:überzeit|ueberzeit) eingezogen\b", note)):
        minutes = worked_minutes(record)
        if not code:
            minutes = max(0, calendar_work_minutes(day) - minutes)
        if minutes:
            return {**record, "code": "Z", "worked_minutes": minutes}
    return record


def time_balance_delta(record: dict) -> int:
    if time_record_code(record) == "K":
        return 0
    return effective_work_minutes(record) - target_work_minutes(record)


def percentage_deduction(gross_cents: int, rate: int) -> int:
    """Calculate a percentage deduction, rounding half up to CHF 0.50."""
    half_francs, remainder = divmod(gross_cents * rate, 100_000 * 50)
    return (half_francs + (remainder >= 2_500_000)) * 50


def invoice_state(amount: int, paid: int, due: str, today=None) -> str:
    if paid >= amount:
        return "Bezahlt"
    if due and due < (today or date.today()).isoformat():
        return "Überfällig"
    return "Teilbezahlt" if paid else "Offen"


def period_balance(allowance, taken, overtime, carry=0, sick=0, accident=0,
                   previous_sick=0, previous_accident=0):
    """B22/B66/B79; E22; G22/I22; L22/N22; O22/Q22 in both workbooks."""
    return {"allowance": allowance, "vacation": taken, "remaining": allowance - taken,
            "overtime": overtime, "carry": carry, "balance": carry + allowance - taken + overtime,
            "sick": sick, "accident": accident,
            "sick_total": previous_sick + sick, "accident_total": previous_accident + accident}


def salary_totals(fields):
    amounts = {}
    for key, _ in SALARY_AMOUNTS:
        raw = fields.get(key, "")
        val = units(raw or 0, 1)
        if val < 0 or val > 999999999:
            raise ValueError("Lohnausweis: Beträge müssen zwischen 0 und 999’999’999 ganzen Franken liegen.")
        amounts[key] = val
    gross = sum(amounts[k] for k in GROSS_FIELDS)
    deductions = sum(amounts[k] for k in DEDUCTION_FIELDS)
    if deductions > gross:
        raise ValueError("Die Abzüge dürfen den Bruttolohn nicht übersteigen.")
    # The original form's calculation scripts display zero gross/net as blank.
    return {"8": str(gross) if gross else "", "abzuege": str(deductions),
            "11": str(gross - deductions) if gross != deductions else ""}
