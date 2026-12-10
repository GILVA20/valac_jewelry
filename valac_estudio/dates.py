from __future__ import annotations

import re
from datetime import date, timedelta

from .lint import fold

MONTHS = {
    "enero": 1, "ene": 1, "febrero": 2, "feb": 2, "marzo": 3, "mar": 3, "abril": 4, "abr": 4,
    "mayo": 5, "may": 5, "junio": 6, "jun": 6, "julio": 7, "jul": 7, "agosto": 8, "ago": 8,
    "septiembre": 9, "setiembre": 9, "sep": 9, "sept": 9, "octubre": 10, "oct": 10,
    "noviembre": 11, "nov": 11, "diciembre": 12, "dic": 12,
}
WEEKDAYS = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6}


def _with_year(day: int, month: int, year: int | None, today: date) -> date | None:
    try:
        if year is not None:
            return date(year if year > 99 else 2000 + year, month, day)
        candidate = date(today.year, month, day)
    except ValueError:
        return None
    # "2 de enero" dicho en diciembre es el año siguiente.
    if candidate < today - timedelta(days=60):
        candidate = date(today.year + 1, month, day)
    return candidate


def parse_date_es(text: str, today: date) -> date | None:
    """Fecha en español dentro de un texto libre; None si no hay ninguna."""
    t = fold(text)
    if re.search(r"\bpasado\s+manana\b", t):
        return today + timedelta(days=2)
    if re.search(r"\bmanana\b", t):
        return today + timedelta(days=1)
    if re.search(r"\bantier\b|\bantes\s+de\s+ayer\b", t):
        return today - timedelta(days=2)
    if re.search(r"\bayer\b", t):
        return today - timedelta(days=1)
    if re.search(r"\bhoy\b", t):
        return today
    iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    month_names = "|".join(sorted(MONTHS, key=len, reverse=True))
    named = re.search(rf"\b(\d{{1,2}})\s*(?:de\s+)?({month_names})\b\.?(?:\s*(?:de\s+|del\s+)?(\d{{4}}))?", t)
    if named:
        year = int(named.group(3)) if named.group(3) else None
        return _with_year(int(named.group(1)), MONTHS[named.group(2)], year, today)
    numeric = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
    if numeric:
        year = int(numeric.group(3)) if numeric.group(3) else None
        return _with_year(int(numeric.group(1)), int(numeric.group(2)), year, today)
    weekday = re.search(r"\b(" + "|".join(WEEKDAYS) + r")\b", t)
    if weekday:
        delta = (WEEKDAYS[weekday.group(1)] - today.weekday()) % 7
        return today + timedelta(days=delta)
    return None
