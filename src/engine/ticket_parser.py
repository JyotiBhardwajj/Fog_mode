"""Regex-based IRCTC SMS / ticket text parser to prefill /track."""

from __future__ import annotations

import re
from dataclasses import dataclass

_TRAIN_RE = re.compile(r"\b([12]\d{4})\b")
_DATE_YMD_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_DATE_DMY_RE = re.compile(r"\b(\d{2})[-/](\d{2})[-/](20\d{2})\b")
_ROUTE_RE = re.compile(r"\b([A-Z]{2,5})\s*(?:-|to|->)\s*([A-Z]{2,5})\b")
_PNR_RE = re.compile(r"\bPNR[:\s#-]*(\d{10})\b", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedTicket:
    trains: list[str]
    date: str | None
    origin: str | None
    dest: str | None
    pnrs: list[str]


def parse_ticket_text(text: str) -> ParsedTicket | None:
    """Extract train numbers, date, station codes, and PNRs from pasted IRCTC ticket/SMS text."""
    if not text or len(text) < 10:
        return None

    trains = list(dict.fromkeys(_TRAIN_RE.findall(text)))
    if not trains:
        return None

    date_str: str | None = None
    m_ymd = _DATE_YMD_RE.search(text)
    if m_ymd:
        date_str = m_ymd.group(1)
    else:
        m_dmy = _DATE_DMY_RE.search(text)
        if m_dmy:
            date_str = f"{m_dmy.group(3)}-{m_dmy.group(2)}-{m_dmy.group(1)}"

    origin: str | None = None
    dest: str | None = None
    m_route = _ROUTE_RE.search(text)
    if m_route:
        origin, dest = m_route.group(1), m_route.group(2)

    pnrs = list(dict.fromkeys(_PNR_RE.findall(text)))
    return ParsedTicket(trains=trains, date=date_str, origin=origin, dest=dest, pnrs=pnrs)
