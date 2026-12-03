"""
Deterministic Query Preprocessor for Common Typos and Hinglish Temporal Tokens.

Normalizes obvious spelling mistakes and unambiguous Hinglish date words before
intent detection and fast-path pattern matching without altering entity codes,
vehicle registration plates, shipment IDs, or master transporter names.
"""

from __future__ import annotations

import re
from typing import List, Tuple


# Ordered (pattern, replacement) rules using whole-word boundaries.
# Avoid 2-3 letter uppercase hub/location codes; only unambiguous typos & Hinglish terms.
_NORMALIZATION_RULES: List[Tuple[re.Pattern[str], str]] = [
    # Hinglish temporal expressions
    (re.compile(r"\baaj\b", re.IGNORECASE), "today"),

    # Status typos
    (re.compile(r"\b(?:actve|activ|actv|acitve)\b", re.IGNORECASE), "active"),
    (re.compile(r"\b(?:runing|runnning|runnig|rnning)\b", re.IGNORECASE), "running"),
    (re.compile(r"\b(?:complted|comleted|completd|complet)\b", re.IGNORECASE), "completed"),
    (re.compile(r"\b(?:cancled|cancelld|canceld)\b", re.IGNORECASE), "cancelled"),
    (re.compile(r"\b(?:valdi|vlid)\b", re.IGNORECASE), "valid"),

    # Core domain nouns / verbs
    (re.compile(r"\b(?:tirps|trisp|triips)\b", re.IGNORECASE), "trips"),
    (re.compile(r"\btirp\b", re.IGNORECASE), "trip"),
    (re.compile(r"\b(?:devces|divices|deivces|devcies)\b", re.IGNORECASE), "devices"),
    (re.compile(r"\b(?:devce|divice|deivce)\b", re.IGNORECASE), "device"),
    (re.compile(r"\b(?:repot|reprot|reprt|rport)\b", re.IGNORECASE), "report"),
    (re.compile(r"\b(?:vehicals|vechicles|vehicls|vechiles)\b", re.IGNORECASE), "vehicles"),
    (re.compile(r"\b(?:vehical|vechicle|vehicl|vechile)\b", re.IGNORECASE), "vehicle"),
    (re.compile(r"\b(?:transprters|transpoters|transproters)\b", re.IGNORECASE), "transporters"),
    (re.compile(r"\b(?:transprter|transpoter|transproter)\b", re.IGNORECASE), "transporter"),
    (re.compile(r"\b(?:coutn|countt|conut)\b", re.IGNORECASE), "count"),
    (re.compile(r"\b(?:totl|toal|totla)\b", re.IGNORECASE), "total"),
    (re.compile(r"\b(?:unqiue|uniqe)\b", re.IGNORECASE), "unique"),
    (re.compile(r"\b(?:distnct|disctinct)\b", re.IGNORECASE), "distinct"),
    (re.compile(r"\b(?:shipmnt|shipmnet)\b", re.IGNORECASE), "shipment"),
    (re.compile(r"\b(?:priorty|prority)\b", re.IGNORECASE), "priority"),
    (re.compile(r"\b(?:regon|reigon)\b", re.IGNORECASE), "region"),
    (re.compile(r"\bbranchs\b", re.IGNORECASE), "branches"),
    (re.compile(r"\bbrnch\b", re.IGNORECASE), "branch"),
    (re.compile(r"\bincludd\b", re.IGNORECASE), "included"),

    # Shipment methods, route categories, device features
    (re.compile(r"\b(?:feedr|fedr|feader)\b", re.IGNORECASE), "feeder"),
    (re.compile(r"\b(?:delivry|delvery|delivrey|dilivery)\b", re.IGNORECASE), "delivery"),
    (re.compile(r"\b(?:intercty|interctiy)\b", re.IGNORECASE), "intercity"),
    (re.compile(r"\b(?:intracty|intractiy)\b", re.IGNORECASE), "intracity"),
    (re.compile(r"\b(?:portble|portabl|protable)\b", re.IGNORECASE), "portable"),
    (re.compile(r"\b(?:fixd|fxed)\b", re.IGNORECASE), "fixed"),
    (re.compile(r"\b(?:geofnce|geofecne)\b", re.IGNORECASE), "geofence"),

    # Month typos
    (re.compile(r"\b(?:augest|agust|augst)\b", re.IGNORECASE), "August"),
    (re.compile(r"\bjully\b", re.IGNORECASE), "July"),
    (re.compile(r"\b(?:aprl|apirl)\b", re.IGNORECASE), "April"),
    (re.compile(r"\b(?:septembr|septmber|septermber)\b", re.IGNORECASE), "September"),
    (re.compile(r"\b(?:novembr|novmber)\b", re.IGNORECASE), "November"),
    (re.compile(r"\b(?:decembr|decmber)\b", re.IGNORECASE), "December"),
    (re.compile(r"\b(?:janury|janurary)\b", re.IGNORECASE), "January"),
    (re.compile(r"\b(?:febuary|feburary)\b", re.IGNORECASE), "February"),
    (re.compile(r"\b(?:octobr|octber)\b", re.IGNORECASE), "October"),

    # Vendor spelling variations
    (re.compile(r"\bsecutrack_tp\b", re.IGNORECASE), "Secutrak_TP"),
    (re.compile(r"\bsecutrack\b", re.IGNORECASE), "Secutrak"),
    (re.compile(r"\bwheelesye\b", re.IGNORECASE), "Wheelseye"),
    (re.compile(r"\btata\s+moters?\b", re.IGNORECASE), "Tata Motors"),
    (re.compile(r"\btatamoters\b", re.IGNORECASE), "tatamotors"),
]


def normalize_query_text(text: str) -> str:
    """Normalizes common typos and Hinglish temporal terms in a user query."""
    if not text:
        return text
    normalized = text
    for pattern, replacement in _NORMALIZATION_RULES:
        normalized = pattern.sub(replacement, normalized)
    return normalized
