"""
Semantic-Preserving Paraphrase Generator for Bluedart Chatbot Evaluation.

Generates 10-15 diverse, realistic variations per ground-truth question across:
  - grammar
  - hinglish
  - typo
  - sentence_structure
  - conversational
  - business_language
  - date_formatting

Strictly preserves all semantic attributes from the original question and expected payload:
entity, operation, tripStatus, date range, transporters, vehicles, routes, regions, states,
branches, areas, shipment methods, device analytics/vendors, grouping, metrics, and Top-N/combined flags.
"""

from __future__ import annotations

import calendar
import datetime
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from eval.config import EvalConfig
from eval.dataset_parser import OriginalTestCase, parse_ground_truth_dataset


MONTH_NAME_MAP = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sept": 9, "sep": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

FULL_MONTH_NAMES = {
    1: "January", 2: "February", 3: "March", 4: "April",
    5: "May", 6: "June", 7: "July", 8: "August",
    9: "September", 10: "October", 11: "November", 12: "December",
}

ABBR_MONTH_NAMES = {
    1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr",
    5: "May", 6: "Jun", 7: "Jul", 8: "Aug",
    9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec",
}

# Protected mild typos that keep domain entity identity intact
SAFE_TYPO_REPLACEMENTS: List[Tuple[str, str]] = [
    (r"\bAugust\b", "Augest"),
    (r"\baugust\b", "augest"),
    (r"\bJuly\b", "Jully"),
    (r"\bjuly\b", "jully"),
    (r"\bSeptember\b", "Septembr"),
    (r"\bApril\b", "Aprl"),
    (r"\bNovember\b", "Novembr"),
    (r"\bvehicles\b", "vehicals"),
    (r"\bvehicle\b", "vehical"),
    (r"\btransporters\b", "transprters"),
    (r"\btransporter\b", "transprter"),
    (r"\brunning\b", "runing"),
    (r"\bactive\b", "actve"),
    (r"\bcompleted\b", "complted"),
    (r"\bcancelled\b", "cancled"),
    (r"\bdevices\b", "devces"),
    (r"\bdevice\b", "devce"),
    (r"\breport\b", "repot"),
    (r"\btrips\b", "tirps"),
    (r"\btrip\b", "tirp"),
    (r"\bcount\b", "coutn"),
    (r"\btotal\b", "totl"),
    (r"\bunique\b", "unqiue"),
    (r"\bdistinct\b", "distnct"),
    (r"\bIntercity\b", "Intercty"),
    (r"\bIntracity\b", "Intracty"),
    (r"\bPortable\b", "Portble"),
    (r"\bFeeder\b", "Feedr"),
    (r"\bDelivery\b", "Delivry"),
    (r"\bGeofence\b", "Geofnce"),
    (r"\bTata Motors\b", "Tata Moter"),
    (r"\bWheelseye\b", "Wheelesye"),
    (r"\bSecutrak\b", "Secutrack"),
    (r"\bshipment\b", "shipmnt"),
    (r"\bpriority\b", "priorty"),
    (r"\bregion\b", "regon"),
    (r"\bbranches\b", "branchs"),
    (r"\bBranch\b", "Brnch"),
]

STOP_SUBJECT_WORDS = {"in", "on", "for", "of", "the", "a", "an", "to", "at", "by"}


def _ordinal(day: int) -> str:
    if 11 <= (day % 100) <= 13:
        return f"{day}th"
    return f"{day}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th') }"


def _extract_date_span_and_variants(
    question: str,
    expected_payload: Optional[Dict[str, Any]],
    ref_now: datetime.datetime,
) -> Tuple[Optional[str], List[str]]:
    """
    Finds the date span substring in `question` and returns equivalent alternative
    date expressions strictly matching `expected_payload`'s runDate filters.
    """
    if not expected_payload:
        return None, []

    filters = expected_payload.get("filters", [])
    gte = next((f.get("value") for f in filters if f.get("field") == "runDate" and f.get("operator") == "gte"), None)
    lte = next((f.get("value") for f in filters if f.get("field") == "runDate" and f.get("operator") == "lte"), None)
    if not gte or not lte:
        return None, []

    start_d = gte.split(" ")[0]
    end_d = lte.split(" ")[0]
    sy, sm, sd = map(int, start_d.split("-"))
    ey, em, ed = map(int, end_d.split("-"))

    # Relative expressions
    rel_patterns = [
        (r"\btoday\b", ["for today's date", f"on {start_d}", f"{sd:02d}-{sm:02d}-{sy}"]),
        (r"\byesterday\b", [f"on {start_d}", f"{sd:02d}-{sm:02d}-{sy}"]),
        (r"\bthis week\b", ["current week", f"from {start_d} to {end_d}"]),
        (r"\bthis month\b", ["current month", f"{FULL_MONTH_NAMES[sm]} {sy}", f"{sm:02d}-{sy}"]),
        (r"\blast month\b", ["previous month", "past month", f"{FULL_MONTH_NAMES[sm]} {sy}"]),
        (r"\blast\s+(\d+)\s+days\b", ["past 10 days", "previous 10 days"]),
    ]
    for pat, repls in rel_patterns:
        m = re.search(pat, question, re.IGNORECASE)
        if m:
            if r"(\d+)" in pat:
                n = m.group(1)
                repls = [f"past {n} days", f"previous {n} days"]
            return m.group(0), [r for r in repls if r.lower() != m.group(0).lower()]

    # Check if full single month (e.g. 2026-08-01 to 2026-08-31)
    last_day_of_m = calendar.monthrange(sy, sm)[1]
    is_full_month = (sy == ey and sm == em and sd == 1 and ed == last_day_of_m)

    # Check explicit date expressions in the question
    months_rx = r"(?:january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sept|sep|october|oct|november|nov|december|dec)"
    range_patterns = [
        rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s*(?:to|–|—|-)\s*\d{{1,2}}(?:st|nd|rd|th)?\s+{months_rx}(?:[\s,]+\d{{4}})?\b",
        rf"\b{months_rx}\s+\d{{1,2}}(?:st|nd|rd|th)?\s*(?:to|–|—|-)\s*\d{{1,2}}(?:st|nd|rd|th)?(?:[\s,]+\d{{4}})?\b",
        rf"\b{months_rx}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:[\s,]+\d{{4}})?\s+and\s+{months_rx}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:[\s,]+\d{{4}})?\b",
    ]
    for pat in range_patterns:
        m = re.search(pat, question, re.IGNORECASE)
        if m:
            span = m.group(0)
            alts = [
                f"{sd:02d}-{sm:02d}-{sy} to {ed:02d}-{em:02d}-{ey}",
                f"{start_d} to {end_d}",
                f"{sd} {ABBR_MONTH_NAMES[sm]} {sy} to {ed} {ABBR_MONTH_NAMES[em]} {ey}",
                f"{FULL_MONTH_NAMES[sm]} {sd} to {FULL_MONTH_NAMES[em]} {ed}, {ey}",
            ]
            return span, [a for a in alts if a.lower() != span.lower()]

    single_day_patterns = [
        r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{4}\b",
        r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b",
        rf"\b{months_rx}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:[\s,]+\d{{4}})?\b",
        rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s*{months_rx}(?:[\s,]+\d{{4}})?\b",
    ]
    if start_d == end_d:
        for pat in single_day_patterns:
            m = re.search(pat, question, re.IGNORECASE)
            if m:
                span = m.group(0)
                alts = [
                    f"{sd:02d}-{sm:02d}-{sy}",
                    f"{start_d}",
                    f"{sd} {FULL_MONTH_NAMES[sm]} {sy}",
                    f"{_ordinal(sd)} {ABBR_MONTH_NAMES[sm]} {sy}",
                    f"{sd:02d}/{sm:02d}/{sy}",
                ]
                return span, [a for a in alts if a.lower() != span.lower()]

    if is_full_month:
        m_month = re.search(rf"\b{months_rx}(?:[\s,]+\d{{4}})?\b", question, re.IGNORECASE)
        if m_month:
            span = m_month.group(0)
            alts = [
                f"{FULL_MONTH_NAMES[sm]} {sy}",
                f"{ABBR_MONTH_NAMES[sm]} {sy}",
                f"{sm:02d}-{sy}",
                f"{start_d} to {end_d}",
                f"{sd:02d}-{sm:02d}-{sy} to {ed:02d}-{em:02d}-{ey}",
            ]
            return span, [a for a in alts if a.lower() != span.lower()]

    return None, []


def _replace_span_case_preserving(text: str, span: str, replacement: str) -> str:
    idx = text.find(span)
    if idx == -1:
        idx = text.lower().find(span.lower())
    if idx == -1:
        return text
    return text[:idx] + replacement + text[idx + len(span):]


def _extract_core_body(question: str) -> Tuple[str, str]:
    """
    Splits a question into (leading_verb_phrase, semantic_body) without losing any
    semantic qualifiers.
    """
    q = question.strip().rstrip("?.! ").strip()
    prefixes = [
        r"^(?:Show\s+me\s+all|Show\s+all|Show\s+the\s+count\s+of|Show\s+total\s+count\s+of|Show\s+total|Show\s+the|Show)",
        r"^(?:Display\s+all|Display\s+the|Display)",
        r"^(?:Fetch\s+the\s+total\s+number\s+of|Fetch\s+current|Fetch\s+all|Fetch)",
        r"^(?:Give\s+me\s+a\s+full\s+count\s+of|Give\s+me\s+a\s+valid\s+count\s+of|Give\s+me\s+the\s+total\s+count\s+of|Give\s+me\s+the\s+overall\s+number\s+of|Give\s+me|Get\s+the|Get)",
        r"^(?:Count\s+total|Count\s+all|Count)",
        r"^(?:List\s+all|List\s+of\s+the|Lis\s+of\s+the|List)",
        r"^(?:How\s+many|What\s+is\s+the\s+count\s+of|What\s+is\s+the|What\s+was\s+the|What|Which)",
        r"^(?:Generate\s+the|Generate|Download\s+all|Download|Export\s+all|Export|Share\s+the|Share|Compare)",
        r"^(?:Total)",
    ]
    for pat in prefixes:
        m = re.match(pat + r"\s+(.+)$", q, re.IGNORECASE)
        if m:
            lead = q[: m.start(1)].strip()
            body = m.group(1).strip()
            if len(body.split()) >= 2:
                return lead, body
    return "", q


def _strip_date_phrase(text: str, date_span: Optional[str]) -> Tuple[str, Optional[str]]:
    """Removes `date_span` (leading, mid-sentence, or trailing with optional preposition) and returns (clean_text, date_clause)."""
    if not date_span:
        return text, None
    escaped = re.escape(date_span)
    # Trailing with preposition
    m = re.search(rf"(?:^|\s)((?:in|for|on|during|across|of)\s+{escaped})\s*[?.!]*$", text, re.IGNORECASE)
    if m:
        date_clause = m.group(1).strip()
        prefix = text[: m.start(1)].strip().rstrip(",")
        return prefix, date_clause
    # Trailing bare
    m2 = re.search(rf"(?:^|\s)({escaped})\s*[?.!]*$", text, re.IGNORECASE)
    if m2:
        date_clause = m2.group(1).strip()
        prefix = text[: m2.start(1)].strip().rstrip(",")
        return prefix, f"in {date_clause}"
    # Leading (e.g. "last 10 days report for the vehicle - GJ27TD6497")
    m3 = re.match(rf"^(?:for\s+)?({escaped})\s+(.+)$", text, re.IGNORECASE)
    if m3:
        date_clause = m3.group(1).strip()
        rest = m3.group(2).strip()
        return rest, date_clause
    # Mid-sentence with preposition (e.g. "trips in August 2026 were operated by...")
    m4 = re.search(rf"\s+((?:in|for|on|during|across|of)\s+{escaped})\b", text, re.IGNORECASE)
    if m4:
        date_clause = m4.group(1).strip()
        cleaned = (text[: m4.start(1)] + text[m4.end(1):]).strip()
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        return cleaned, date_clause
    return text, None


def _hinglish_date_phrase(date_span: Optional[str], expected_payload: Optional[Dict[str, Any]]) -> str:
    if not date_span:
        if expected_payload:
            st = next((f.get("value") for f in expected_payload.get("filters", []) if f.get("field") == "tripStatus"), "")
            if st in ("running", "active"):
                return "abhi"
        return ""
    dl = date_span.lower()
    if dl == "today":
        return "aaj"
    if dl == "yesterday":
        return "kal"
    if dl == "this week":
        return "is hafte"
    if dl == "this month":
        return "is mahine"
    if dl == "last month":
        return "pichle mahine"
    m_days = re.match(r"(?:last|past|previous)\s+(\d+)\s+days?", dl)
    if m_days:
        return f"pichle {m_days.group(1)} din"
    return date_span


def _build_grammar_variations(
    question: str,
    lead: str,
    body: str,
    expected_payload: Optional[Dict[str, Any]],
) -> List[str]:
    q_clean = question.strip().rstrip("?.!")
    vars_out: List[str] = []

    # 1. Missing articles / informal grammar
    no_articles = re.sub(r"\b(?:the|a|an)\s+", "", q_clean, flags=re.IGNORECASE)
    no_articles = re.sub(r"\s{2,}", " ", no_articles).strip()
    if no_articles.lower() != q_clean.lower():
        vars_out.append(no_articles)

    # 2. Singular/plural & tense tweaks (safe: keep "trips" or "trip" valid)
    tense_swap = q_clean
    if re.search(r"\bwere\b", tense_swap):
        tense_swap = re.sub(r"\bwere\b", "was", tense_swap, count=1)
    elif re.search(r"\bare\b", tense_swap):
        tense_swap = re.sub(r"\bare\b", "is", tense_swap, count=1)
    elif re.search(r"\btrips\b", tense_swap):
        tense_swap = re.sub(r"\btrips\b", "trip", tense_swap, count=1)
    if tense_swap.lower() != q_clean.lower():
        vars_out.append(tense_swap)

    # 3. Shortened / missing auxiliary grammar
    if lead.lower().startswith("how many"):
        vars_out.append(f"How many {re.sub(r'\\b(?:were|are|did|had)\\b\\s*', '', body, flags=re.IGNORECASE)}?")
    elif lead.lower().startswith(("show", "display", "fetch", "give")):
        vars_out.append(f"Show {re.sub(r'\\b(?:the|all|me)\\b\\s*', '', body, flags=re.IGNORECASE)}")
    elif lead.lower().startswith("which"):
        vars_out.append(f"Which {re.sub(r'\\b(?:the|generated|recorded)\\b\\s*', '', body, flags=re.IGNORECASE)}?")
    elif "report" in q_clean.lower() or "shipment" in q_clean.lower():
        vars_out.append(f"Get {body}")
    else:
        vars_out.append(f"Give total {body}")

    # 4. Fallback extra grammar variation
    base_no_art = no_articles if no_articles.lower() != q_clean.lower() else body
    base_no_art = re.sub(r"^(?:how\s+many|what\s+is|which|show|display|give|get|fetch)\s+", "", base_no_art, flags=re.IGNORECASE).strip()
    if lead.lower().startswith("which"):
        vars_out.append(f"{body}?")
    elif "report" in q_clean.lower() or "shipment" in q_clean.lower():
        vars_out.append(f"Fetch {base_no_art}")
    else:
        vars_out.append(f"Give count {base_no_art}")
    return vars_out


def _build_hinglish_variations(
    question: str,
    lead: str,
    body: str,
    date_span: Optional[str],
    expected_payload: Optional[Dict[str, Any]],
) -> List[str]:
    core_no_date, _ = _strip_date_phrase(body, date_span)
    core_no_date = re.sub(r"\b(?:how\s+many|total\s+number\s+of|currently)\b", "", core_no_date, flags=re.IGNORECASE).strip()
    core_no_date = re.sub(r"\s{2,}", " ", core_no_date).strip()
    if not core_no_date:
        core_no_date = body

    h_date = _hinglish_date_phrase(date_span, expected_payload)
    filters = (expected_payload or {}).get("filters", [])
    trip_status = next((f.get("value") for f in filters if f.get("field") == "tripStatus"), "valid")
    group_by = (expected_payload or {}).get("groupBy", [])
    sort_spec = (expected_payload or {}).get("sort", [])
    op = (expected_payload or {}).get("operation", "count")

    q_l = question.lower()
    is_top_n = bool(sort_spec) and any(s.get("order") == "desc" for s in sort_spec)
    is_unique_veh = group_by == ["vehicleNo"] and "trips and" not in q_l
    is_unique_trans = group_by == ["Transporter"]
    is_report = any(w in q_l for w in ("report", "download", "export", "generate", "share"))

    date_prefix = f"{h_date} mein " if h_date and h_date != "abhi" else ("abhi " if h_date == "abhi" else "")

    if is_top_n:
        return [
            f"{date_prefix}kaunse {core_no_date} sabse zyada rahe batao?",
            f"Batao {date_prefix}{core_no_date} list kya hai?",
        ]
    if is_unique_veh:
        return [
            f"{date_prefix}{core_no_date} — kitni unique vehicles use hui batao?",
            f"Batao {date_prefix}{core_no_date} ka distinct vehicle count kya hai?",
        ]
    if is_unique_trans:
        return [
            f"{date_prefix}{core_no_date} — kitne unique transporters ne trips chalaye?",
            f"Batao {date_prefix}{core_no_date} ka total distinct transporter count?",
        ]
    if is_report or op == "find":
        clean_rep = re.sub(r"^(?:report\s+(?:of|for)\s+(?:the\s+)?)", "", core_no_date, flags=re.IGNORECASE).strip()
        return [
            f"{date_prefix}{clean_rep} ka report dikhao.",
            f"Mujhe {date_prefix}{clean_rep} ka detail report chahiye.",
        ]
    if trip_status == "running":
        run_prefix = date_prefix if date_prefix else "Abhi "
        return [
            f"{run_prefix}{core_no_date} kitne running chal rahe hain?",
            f"{run_prefix}{core_no_date} ka running count batao.",
        ]
    if trip_status == "active":
        act_prefix = date_prefix if date_prefix else "Is samay "
        return [
            f"{act_prefix}{core_no_date} kitne active hain batao?",
            f"{act_prefix}{core_no_date} ka active count dikhao.",
        ]
    if trip_status == "closed":
        return [
            f"{date_prefix}{core_no_date} kitne completed hue the?",
            f"Batao {date_prefix}{core_no_date} ka closed trip count kitna tha?",
        ]
    if trip_status == "cancelled":
        return [
            f"{date_prefix}{core_no_date} kitne cancelled hue?",
            f"Batao {date_prefix}{core_no_date} ka cancelled trips count kya hai?",
        ]
    clean_trips = re.sub(r"^trips?\s+", "", core_no_date, flags=re.IGNORECASE).strip() or core_no_date
    return [
        f"{date_prefix}{clean_trips} ke kitne trips hue batao?",
        f"Mujhe {date_prefix}{clean_trips} ka trip count chahiye.",
    ]


def _build_typo_variations(question: str) -> List[str]:
    q_clean = question.strip()
    variants: List[str] = []

    # Variant 1: Apply first 1-2 matching safe typos
    t1 = q_clean
    applied = 0
    for pat, repl in SAFE_TYPO_REPLACEMENTS:
        if re.search(pat, t1):
            t1 = re.sub(pat, repl, t1, count=1)
            applied += 1
            if applied >= 2:
                break
    if t1 != q_clean:
        variants.append(t1)

    # Variant 2: Apply a different typo (starting from later replacements or different match)
    t2 = q_clean
    applied2 = 0
    for pat, repl in reversed(SAFE_TYPO_REPLACEMENTS):
        if re.search(pat, t2):
            cand = re.sub(pat, repl, t2, count=1)
            if cand != t1 and cand != q_clean:
                t2 = cand
                applied2 += 1
                if applied2 >= 2:
                    break
    if t2 != q_clean and t2 != t1:
        variants.append(t2)

    # Fallback mild swap of two adjacent middle letters in a common word if needed
    if len(variants) < 2:
        for word, typo_w in [("status", "statuz"), ("total", "totl"), ("region", "reigon"), ("route", "ruote"), ("priority", "priorty")]:
            if re.search(rf"\b{word}\b", q_clean, re.IGNORECASE):
                cand = re.sub(rf"\b{word}\b", typo_w, q_clean, count=1, flags=re.IGNORECASE)
                if cand not in variants and cand != q_clean:
                    variants.append(cand)
            if len(variants) >= 2:
                break

    return variants


def _build_sentence_structure_variations(
    question: str,
    lead: str,
    body: str,
    date_span: Optional[str],
    expected_payload: Optional[Dict[str, Any]],
) -> List[str]:
    q_clean = question.strip().rstrip("?.!")
    body_no_date, date_clause = _strip_date_phrase(body, date_span)
    vars_out: List[str] = []

    if lead.lower().startswith("which"):
        if date_clause and body_no_date:
            vars_out.append(f"{date_clause.capitalize()}, which {body_no_date}?")
        vars_out.append(f"Tell me which {body}?")
    elif "report" in q_clean.lower() or (expected_payload or {}).get("operation") == "find":
        if date_clause and body_no_date:
            vars_out.append(f"For {date_clause}, share {body_no_date}.")
        vars_out.append(f"Please provide {body}.")
    elif date_clause and body_no_date:
        vars_out.append(f"{date_clause.capitalize()}, tell me {body_no_date}?")
        vars_out.append(f"Please provide the count for {body_no_date} ({date_clause}).")
    else:
        vars_out.append(f"Please provide {body}.")
        vars_out.append(f"I need the exact details for {body}.")

    if lead.lower().startswith("how many"):
        vars_out.append(f"What is the total count for {body}?")
    elif lead.lower().startswith(("show", "display", "fetch", "give")):
        vars_out.append(f"Could you get me {body}?")
    else:
        vars_out.append(f"Can you tell me {q_clean[0].lower() + q_clean[1:]}?")

    return vars_out


def _build_conversational_variations(
    question: str,
    body: str,
    date_span: Optional[str],
) -> List[str]:
    body_no_date, _ = _strip_date_phrase(body, date_span)
    short_core = re.sub(
        r"\b(?:recorded|operated|completed\s+across\s+all\s+routes|listed\s+under|that\s+were|which\s+were|were|was|are|is|had)\b",
        "",
        body,
        flags=re.IGNORECASE,
    )
    short_core = re.sub(r"\s{2,}", " ", short_core).strip(" ,.-")
    vars_out: List[str] = []
    if short_core and short_core.lower() != question.strip().rstrip("?").lower():
        vars_out.append(f"{short_core}?")
    if date_span and body_no_date and date_span.lower() not in body_no_date.lower():
        vars_out.append(f"{date_span}: {body_no_date}?")
    else:
        vars_out.append(f"Quick check — {body}?")
    return vars_out


def _build_business_variations(
    question: str,
    body: str,
    expected_payload: Optional[Dict[str, Any]],
) -> List[str]:
    filters = (expected_payload or {}).get("filters", [])
    trip_status = next((f.get("value") for f in filters if f.get("field") == "tripStatus"), "valid")

    q_l = question.lower()
    if trip_status == "running" and "active" not in q_l:
        return [
            f"Can you pull the trips currently on the road for {body}?",
            f"Need operational figures for live running movements: {body}.",
        ]
    if any(w in q_l for w in ("download", "export", "report")):
        return [
            f"Can you pull out {body} for our ops review?",
            f"I need the operational numbers for {body}.",
        ]
    return [
        f"Can you pull out the fleet metrics for {body}?",
        f"For operations reporting, please share {body}.",
    ]


def _build_date_formatting_variations(
    question: str,
    date_span: Optional[str],
    date_alts: List[str],
) -> List[str]:
    if not date_span or not date_alts:
        return []
    out: List[str] = []
    for alt in date_alts[:3]:
        rewritten = _replace_span_case_preserving(question, date_span, alt)
        if rewritten.lower() != question.lower():
            out.append(rewritten)
    return out


def _generate_non_api_variations(case: OriginalTestCase) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Generates contextual variations for non_api test cases while preserving history
    and expected rule behavior.
    """
    if case.test_id == "TRIP_017":
        history = [
            {
                "role": "user",
                "content": "Generate the July 2026 report for all Secutrak devices",
            },
            {
                "role": "assistant",
                "content": "Total 100 valid trips found.",
                "query_payload": {
                    "entity": "trip",
                    "operation": "count",
                    "filters": [
                        {"field": "groupId", "operator": "eq", "value": "0041"},
                        {"field": "tripStatus", "operator": "eq", "value": "valid"},
                        {"field": "runDate", "operator": "gte", "value": "2026-07-01 00:00:00"},
                        {"field": "runDate", "operator": "lte", "value": "2026-07-31 23:59:59"},
                        {"field": "vendor", "operator": "eq", "value": "Secutrak"},
                    ],
                    "select": [],
                },
            },
        ]
        raw_vars = [
            ("grammar", "Is this include cancel trips?"),
            ("grammar", "Are cancelled trips included in this?"),
            ("hinglish", "Kya ismein cancel trips bhi included hain?"),
            ("hinglish", "Is report mein cancelled trips shamil hai kya?"),
            ("typo", "Is this includd cancled trips?"),
            ("typo", "Are canceld tirps included in it?"),
            ("sentence_structure", "Does the count above include cancelled trips as well?"),
            ("sentence_structure", "Were cancelled trips included in these results?"),
            ("conversational", "Cancel trips included?"),
            ("conversational", "Cancelled trips part of this?"),
            ("business_language", "For audit clarity, does this figure include cancelled trips?"),
            ("business_language", "Confirm if cancelled shipments are counted in this output."),
        ]
        variations = [
            {
                "variation_id": f"{case.test_id}_V{i:02d}",
                "category": cat,
                "question": q,
                "history": history,
                "expected_behavior": {
                    "should_call_api": False,
                    "expected_intent": "cancel_trips_check",
                    "expected_reply": "no",
                },
            }
            for i, (cat, q) in enumerate(raw_vars, 1)
        ]
        return variations, history

    if case.test_id == "TRIP_087":
        raw_vars = [
            ("grammar", "Show count only for valid trips until user asks to include cancel trips."),
            ("grammar", "Need show valid trip count only unless cancelled trips requested."),
            ("hinglish", "Jab tak user cancel trips include karne na bole tab tak sirf valid trips count dikhana hai."),
            ("hinglish", "Default mein sirf valid trips dikhao jab tak cancel trips na maange."),
            ("typo", "Need to shw count only for valdi trips until user asked to include cancled trips."),
            ("typo", "Show coutn for valid tirps only unless user asks for cancel trips."),
            ("sentence_structure", "By default, display only valid trip counts unless the user explicitly asks for cancelled trips."),
            ("sentence_structure", "Only valid trips should be counted until cancelled trips are requested by the user."),
            ("conversational", "Only valid trips count unless user asks for cancelled."),
            ("business_language", "Standard reporting rule: exclude cancelled trips unless explicitly requested."),
        ]
    else:
        # TRIP_166 UI focus feedback note
        raw_vars = [
            ("grammar", "After submit query, cursor disappears from chatbox. Keep it auto-focused."),
            ("grammar", "Cursor disappear from chatbox after submitting query, should stay focused."),
            ("hinglish", "Query submit karne ke baad chatbox se cursor gayab ho jata hai, auto-focus rehna chahiye."),
            ("hinglish", "Message bhejne ke baad input box auto-focused rehna chahiye."),
            ("typo", "Aftr submitting a qury, cursor disappears from chatbx, keep auto-focussed."),
            ("typo", "Cursor disapears from chatbox after submit, it shuld stay focused."),
            ("sentence_structure", "The chatbox loses cursor focus after query submission and should remain auto-focused."),
            ("sentence_structure", "Please keep the input box auto-focused after a user submits a query."),
            ("conversational", "Keep chatbox cursor focused after sending a query."),
            ("business_language", "UI usability issue: chat input should retain focus after submitting a question."),
        ]

    variations = [
        {
            "variation_id": f"{case.test_id}_V{i:02d}",
            "category": cat,
            "question": q,
            "history": [],
            "expected_behavior": {
                "should_call_api": False,
                "note": case.note or "Non-query instruction/feedback",
            },
        }
        for i, (cat, q) in enumerate(raw_vars, 1)
    ]
    return variations, []


def generate_variations_for_case(
    case: OriginalTestCase,
    ref_now: datetime.datetime,
    target_count: int = 12,
) -> Dict[str, Any]:
    """Generates 10-15 deduplicated, semantically faithful variations for one OriginalTestCase."""
    if case.is_non_api:
        variations, default_history = _generate_non_api_variations(case)
        return {
            "test_id": case.test_id,
            "item_number": case.item_number,
            "original_question": case.original_question,
            "source": case.source,
            "is_non_api": True,
            "note": case.note,
            "default_history": default_history,
            "expected_payload": None,
            "variations": variations,
        }

    q = case.original_question
    lead, body = _extract_core_body(q)
    date_span, date_alts = _extract_date_span_and_variants(q, case.expected_payload, ref_now)

    candidates_by_cat: Dict[str, List[str]] = {
        "grammar": _build_grammar_variations(q, lead, body, case.expected_payload),
        "hinglish": _build_hinglish_variations(q, lead, body, date_span, case.expected_payload),
        "typo": _build_typo_variations(q),
        "sentence_structure": _build_sentence_structure_variations(q, lead, body, date_span, case.expected_payload),
        "conversational": _build_conversational_variations(q, body, date_span),
        "business_language": _build_business_variations(q, body, case.expected_payload),
        "date_formatting": _build_date_formatting_variations(q, date_span, date_alts),
    }

    # Round-robin selection with strict deduplication
    seen_norm = {re.sub(r"\s+", " ", q.strip().lower()).rstrip("?.!")}
    selected: List[Tuple[str, str]] = []
    cat_order = [
        "grammar", "hinglish", "typo", "sentence_structure",
        "conversational", "business_language", "date_formatting",
    ]

    # Pick up to 2 from each category first, then top up to target_count (12)
    idx_per_cat = {c: 0 for c in cat_order}
    for round_num in range(3):
        for cat in cat_order:
            if len(selected) >= target_count:
                break
            cands = candidates_by_cat[cat]
            while idx_per_cat[cat] < len(cands):
                cand = re.sub(r"\s+", " ", cands[idx_per_cat[cat]].strip())
                idx_per_cat[cat] += 1
                norm = cand.lower().rstrip("?.! ")
                if cand and norm not in seen_norm:
                    seen_norm.add(norm)
                    selected.append((cat, cand))
                    break

    # Guarantee minimum 10 variations per question if any category ran dry
    fallback_templates = [
        ("sentence_structure", f"Kindly provide {body}."),
        ("grammar", f"Get count of {body}"),
        ("business_language", f"Operations team needs {body}."),
        ("conversational", f"{body} count please?"),
        ("sentence_structure", f"Retrieve the results for {body}."),
    ]
    for cat, cand in fallback_templates:
        if len(selected) >= 10:
            break
        cand_clean = re.sub(r"\s+", " ", cand.strip())
        norm = cand_clean.lower().rstrip("?.! ")
        if norm not in seen_norm:
            seen_norm.add(norm)
            selected.append((cat, cand_clean))

    variations = [
        {
            "variation_id": f"{case.test_id}_V{i:02d}",
            "category": cat,
            "question": text,
        }
        for i, (cat, text) in enumerate(selected[:15], 1)
    ]

    return {
        "test_id": case.test_id,
        "item_number": case.item_number,
        "original_question": case.original_question,
        "source": case.source,
        "is_non_api": False,
        "note": case.note,
        "expected_payload": case.expected_payload,
        "variations": variations,
    }


def build_paraphrased_dataset(config: EvalConfig | None = None) -> Dict[str, Any]:
    cfg = config or EvalConfig()
    ref_now = datetime.datetime.strptime(cfg.reference_now_iso, "%Y-%m-%d %H:%M:%S")
    cases = parse_ground_truth_dataset(cfg.source_dataset_path)

    records = [
        generate_variations_for_case(case, ref_now=ref_now, target_count=cfg.variations_per_question)
        for case in cases
    ]

    total_variations = sum(len(r["variations"]) for r in records)
    cat_counts: Dict[str, int] = {}
    for r in records:
        for v in r["variations"]:
            cat_counts[v["category"]] = cat_counts.get(v["category"], 0) + 1

    dataset = {
        "metadata": {
            "source_dataset": str(cfg.source_dataset_path.name),
            "reference_now": cfg.reference_now_iso,
            "total_original_questions": len(records),
            "total_variations": total_variations,
            "category_counts": cat_counts,
        },
        "test_cases": records,
    }

    cfg.paraphrased_dataset_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.paraphrased_dataset_path.write_text(
        json.dumps(dataset, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return dataset


if __name__ == "__main__":
    ds = build_paraphrased_dataset()
    print(json.dumps(ds["metadata"], indent=2))
