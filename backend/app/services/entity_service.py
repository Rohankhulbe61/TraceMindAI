"""Entity and identifier extraction service (hybrid spaCy + forensic regex/structural NER)."""

from app.services.performance import timed
import re
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
import threading
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings


EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
TXN_RE = re.compile(r"\b(?:TXN|UTR|REF|INV-TXN)[-_]?\d{3,12}\b", re.IGNORECASE)
ACCOUNT_RE = re.compile(r"\b(?:ACC|ACCT)[-_]?\d{3,14}\b", re.IGNORECASE)
AMOUNT_RE = re.compile(r"(?<![A-Za-z])(?:₹|INR\b|Rs\.?|USD\b|\$)\s*\d[\d,]*(?:\.\d{1,2})?", re.IGNORECASE)
CHAT_SPEAKER_RE = re.compile(
    r"^(\[[^\]]+\]\s*)?((?:[A-Z]\.|[A-Z][a-z]+)(?:\s+(?:[A-Z]\.|[A-Z][a-z]+)){0,2})\s*:"
)
INITIAL_NAME_RE = re.compile(r"\b([A-Z]\.\s*[A-Z][a-z]{2,})\b")
CAP_PAIR_NAME_RE = re.compile(r"\b([A-Z][a-z]{2,}\s+[A-Z][a-z]{2,})\b")
LOG_KV_RE = re.compile(r"(?:^|\s)[A-Za-z_][A-Za-z0-9_]*=(?:[\"“][^\"”]*[\"”]|'[^']*'|\S+)")
LOG_USER_RE = re.compile(r"\buser=([^\s\"']+)")
LOG_NOISE_TOKEN_RE = re.compile(
    r"\b(?:INFO|WARN|ERROR|PROCESS_START|AUTH_FAILURE|AUTH_SUCCESS|VPN_CONNECT|FILE_READ|DNS_QUERY|DATA_TRANSFER|MAIL_RULE)\b"
)
HOST_OR_EVENT_PREFIX_RE = re.compile(r"^(?:WS|SRV|VPN|GW|EVT)-[A-Z0-9-]+", re.IGNORECASE)
NON_PERSON_PAIRS = {
    "time unknown", "missing timestamp", "attached file", "bank statement", "finance desk",
    "wire request", "approval memo", "audit log", "email from", "subject line", "it support",
    "it support team", "support team", "friday lunch", "basement parking", "pending review",
    "disbursement executed", "successful login", "login attempt", "mailbox access",
    "mailbox read", "mailbox search", "password reset", "session activity", "incident reference",
    "affected employee", "incident date", "investigation status", "under review", "statement id",
    "account verification", "verification required", "verification email", "email verification",
    "reported by", "source ip", "mail server", "corporate mailbox", "corporate email",
    "synthetic evidence", "evidence dataset", "suggested workflow", "important notice",
    "summary", "email", "date", "subject", "from", "to", "scenario", "important",
    "objective", "objectives", "note", "notes", "warning", "disclaimer", "evidence files",
    "tracemind ai",
}

OCR_FIELD_RE = re.compile(r"^\s*([\w ]{2,40})\s*:\s*(.+)$")
OCR_FIELD_TYPES = {
    "reported by": "PERSON", "affected employee": "PERSON", "employee name": "PERSON",
    "customer name": "PERSON", "beneficiary name": "PERSON", "account holder": "PERSON",
    "bank": "ORGANISATION", "organisation": "ORGANISATION", "organization": "ORGANISATION",
    "transaction id": "TRANSACTION_ID", "transaction reference": "TRANSACTION_ID",
    "account number": "ACCOUNT_ID", "account id": "ACCOUNT_ID",
    "investigating officer": "PERSON", "officer name": "PERSON", "name": "PERSON",
    "beneficiary": "PERSON", "complainant": "PERSON", "contact": "PERSON",
    "device id": "DEVICE_ID", "device identifier": "DEVICE_ID",
}
LOCATION_RE = re.compile(r"\bSector\s+\d{1,4}(?:\s*,\s*|\s+)[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\b")
CASE_RE = re.compile(r"\b(?:CASE|INV|FIR)[-_]\d[A-Z0-9_-]{2,}\b", re.I)
NON_PERSON_HEAD_WORDS = {
    "synthetic", "evidence", "dataset", "scenario", "workflow", "account", "verification",
    "report", "statement", "phishing", "access", "network", "records", "findings",
    "disclaimer", "prototype", "timeline", "framework", "summary", "overview",
    "training", "corporate", "digital", "forensic", "incident", "investigation",
    "security", "system", "important", "suggested", "analysis",
}
NON_TECH_LOCATION_ABBREVS = {"ai", "it", "ip", "id", "ml", "utc", "ist", "gmt", "csv", "eml", "pdf", "txt", "zip"}
NON_ORG_TOKENS = {"success", "failed", "failure", "pending", "ip", "unknown", "missing", "error"}
ORG_SUFFIX_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){0,3}\s+(?:Bank|Ltd|Limited|Pvt|Corp|Inc|Systems|FinTech|Technologies|Solutions|Enterprises))\b"
)

_SPACY_NLP = None
_SPACY_STATUS = "uninitialized"
_SPACY_LOCK = threading.Lock()


@timed("get_spacy_nlp")
def get_spacy_nlp():
    """Lazily load spaCy model once thread-safely; fallback gracefully if model is not downloaded."""
    global _SPACY_NLP, _SPACY_STATUS
    if _SPACY_STATUS != "uninitialized":
        return _SPACY_NLP, _SPACY_STATUS

    with _SPACY_LOCK:
        if _SPACY_STATUS != "uninitialized":
            return _SPACY_NLP, _SPACY_STATUS
        try:
            import spacy

            try:
                _SPACY_NLP = spacy.load(settings.spacy_model)
                _SPACY_STATUS = f"spacy:{settings.spacy_model}+forensic_regex"
            except Exception:
                _SPACY_NLP = spacy.blank("en")
                _SPACY_STATUS = "spacy:blank_en+forensic_regex (en_core_web_sm not installed)"
        except Exception:
            _SPACY_NLP = None
            _SPACY_STATUS = "forensic_regex_fallback"
        return _SPACY_NLP, _SPACY_STATUS


def _is_valid_ipv4(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        return all(0 <= int(p) <= 255 for p in parts)
    except ValueError:
        return False


def _normalize_amount(value: str) -> str:
    match = re.fullmatch(r"(₹|INR|Rs\.?|USD|\$)?\s*(\d[\d,]*(?:\.\d{1,2})?)", value.strip(), re.I)
    if not match:
        return value.upper()
    currency = (match.group(1) or "").upper()
    currency = {"₹": "INR", "RS": "INR", "RS.": "INR", "$": "USD"}.get(currency, currency)
    try:
        number = format(Decimal(match.group(2).replace(",", "")).normalize(), "f")
    except InvalidOperation:
        return value.upper()
    return f"{currency} {number}".strip()


def extract_entities_for_record(
    content: str,
    structured_json: Optional[Dict[str, Any]] = None,
    page_or_row: str = "Record",
    *, doc=None,
) -> Tuple[List[Dict[str, Any]], str]:
    """Extract normalized entities and identifiers from a record's text and structured fields."""
    nlp, nlp_status = get_spacy_nlp()
    found: List[Dict[str, Any]] = []
    seen = set()

    def add_ent(ent_type: str, value: str, method: str) -> None:
        cleaned = str(value).strip(" .,;:\"'<>[]()")
        if not cleaned or len(cleaned) < 2:
            return
        low_clean = cleaned.lower()
        if ent_type == "AMOUNT" and not any(ch.isdigit() for ch in cleaned):
            return
        if ent_type == "LOCATION" and low_clean in NON_TECH_LOCATION_ABBREVS:
            return
        if ent_type == "PERSON":
            if "\n" in cleaned or "\r" in cleaned or "=" in cleaned:
                return
            if method not in {"structured_log_field", "structured_field"} and (
                any(ch.isdigit() for ch in cleaned) or HOST_OR_EVENT_PREFIX_RE.match(cleaned)
            ):
                return
            if low_clean in NON_PERSON_PAIRS or low_clean in NON_PERSON_HEAD_WORDS or low_clean in NON_TECH_LOCATION_ABBREVS:
                return
            words_low = [w.strip(".,") for w in low_clean.split() if w.strip(".,")]
            if not words_low or all(w in NON_PERSON_HEAD_WORDS or w in NON_TECH_LOCATION_ABBREVS for w in words_low):
                return
        if ent_type == "ORGANISATION":
            if "=" in cleaned or "\n" in cleaned or "\r" in cleaned or LOG_NOISE_TOKEN_RE.search(cleaned):
                return
            if low_clean in NON_ORG_TOKENS or low_clean in NON_PERSON_PAIRS:
                return
            if method == "spacy_ner" and (
                HOST_OR_EVENT_PREFIX_RE.match(cleaned)
                or re.search(r"\b(?:Primary|Suspicious|File|Workstation|Gateway)\b", cleaned)
            ):
                return
        if ent_type == "LOCATION" and ("=" in cleaned or LOG_NOISE_TOKEN_RE.search(cleaned) or HOST_OR_EVENT_PREFIX_RE.match(cleaned)):
            return
        norm = low_clean if ent_type in {"EMAIL", "PERSON", "ORGANISATION", "LOCATION"} else cleaned.upper()
        if ent_type == "AMOUNT":
            norm = _normalize_amount(cleaned)
        key = (ent_type, norm)
        if key in seen:
            return
        seen.add(key)
        found.append(
            {
                "entity_type": ent_type,
                "value": cleaned,
                "normalized_value": norm,
                "page_or_row": page_or_row,
                "extraction_method": method,
            }
        )

    text = content or ""

    # OCR lines contain form labels. Labels are not identities. Only explicit
    # field values and validated identifiers are extracted from these lines.
    if structured_json and structured_json.get("kind") == "ocr_displayed_text":
        displayed = re.sub(r"^(?:Displayed text|Reviewer transcription of displayed text):\s*", "", text, flags=re.I)
        for value in EMAIL_RE.findall(displayed):
            add_ent("EMAIL", value, "ocr_regex")
        for value in IPV4_RE.findall(displayed):
            if _is_valid_ipv4(value):
                add_ent("IP_ADDRESS", value, "ocr_regex")
        for value in TXN_RE.findall(displayed):
            add_ent("TRANSACTION_ID", value, "ocr_regex")
        for value in AMOUNT_RE.findall(displayed):
            add_ent("AMOUNT", value, "ocr_regex")
        for value in LOCATION_RE.findall(displayed):
            add_ent("LOCATION", value, "ocr_regex")
        for value in CASE_RE.findall(displayed):
            add_ent("CASE_ID", value, "ocr_regex")
        for value in re.findall(r"\b(?:Inspector|Officer|Dr|Mr|Mrs|Ms)\.?\s+([A-Z][a-z]+(?: [A-Z][a-z]+){1,2})\b", displayed):
            add_ent("PERSON", value, "ocr_title_pattern")
        match = OCR_FIELD_RE.match(displayed)
        if match:
            kind = OCR_FIELD_TYPES.get(match.group(1).strip().lower())
            value = match.group(2).strip()
            if kind == "PERSON" and not re.fullmatch(r"[A-Z][a-z]+(?: [A-Z][a-z]+){1,3}", value):
                kind = None
            if kind and len(value) <= 100 and "@" not in value:
                add_ent(kind, value, "ocr_explicit_field")
        # Numbered lists and prose can mention people without a field label.
        # Require a name in a person role or a conjunction of name-like tokens.
        for pattern in (
            r"^\s*\d+[.)]\s*([A-Z][a-z]+(?: [A-Z][a-z]+){1,2})\s*[-–]",
            r"\b([A-Z][a-z]+(?: [A-Z][a-z]+){1,2})\s+(?:contacted|emailed|informed|told)\b",
            r"\b(?:contacted|emailed|informed|told)\s+([A-Z][a-z]+(?: [A-Z][a-z]+){1,2})\b",
        ):
            for value in re.findall(pattern, displayed):
                if value.lower() not in NON_PERSON_PAIRS:
                    add_ent("PERSON", value, "ocr_name_context")
        return found, "ocr_explicit_fields"

    # Fast, clean structured-log entity extraction (avoids spaCy noise on templated logs)
    if structured_json and structured_json.get("structured_log"):
        aliases = structured_json.get("aliases") or {}
        fields = structured_json.get("fields") or {}
        if aliases.get("actor_user"):
            add_ent("PERSON", str(aliases["actor_user"]), "structured_log_field")
        if aliases.get("src_addr") and _is_valid_ipv4(str(aliases["src_addr"])):
            add_ent("IP_ADDRESS", str(aliases["src_addr"]), "structured_log_field")
        if aliases.get("dst_addr") and _is_valid_ipv4(str(aliases["dst_addr"])):
            add_ent("IP_ADDRESS", str(aliases["dst_addr"]), "structured_log_field")
        if aliases.get("internal_ip") and _is_valid_ipv4(str(aliases["internal_ip"])):
            add_ent("IP_ADDRESS", str(aliases["internal_ip"]), "structured_log_field")
        if aliases.get("host"):
            add_ent("HOST", str(aliases["host"]), "structured_log_field")
        for em_key in ("sender", "rcpt"):
            v = str(fields.get(em_key) or "")
            if "@" in v:
                add_ent("EMAIL", v, "structured_log_field")
        if fields.get("device"):
            add_ent("DEVICE_ID", str(fields["device"]), "structured_log_field")
        if fields.get("id") and re.match(r"^(?:INC|CHG|HR|MAINT)-", str(fields["id"]), re.IGNORECASE):
            add_ent("TICKET_ID", str(fields["id"]), "structured_log_field")
        if fields.get("vendor"):
            add_ent("VENDOR", str(fields["vendor"]), "structured_log_field")
        if fields.get("rule"):
            add_ent("MAILBOX_RULE", str(fields["rule"]), "structured_log_field")
        if fields.get("service") and structured_json.get("type") == "SERVICE_INSTALL":
            add_ent("SERVICE", str(fields["service"]), "structured_log_field")
        if fields.get("task"):
            add_ent("SCHEDULED_TASK", str(fields["task"]), "structured_log_field")
        if fields.get("path"):
            add_ent("FILE_PATH", str(fields["path"]), "structured_log_field")
        if fields.get("amount"):
            curr = str(fields.get("currency") or "USD")
            add_ent("AMOUNT", f"{curr} {fields['amount']}", "structured_log_field")
        return found, "structured_log_schema"

    # 1. Deterministic forensic identifier patterns
    for m in EMAIL_RE.findall(text):
        add_ent("EMAIL", m, "regex")

    for m in IPV4_RE.finditer(text):
        # Skip CIDR subnet declarations like 10.20.0.0/16 so network masks are not treated as host IPs.
        if text[m.end():m.end() + 1] == "/":
            continue
        ip_val = m.group(0)
        if _is_valid_ipv4(ip_val):
            add_ent("IP_ADDRESS", ip_val, "regex")

    if structured_json and structured_json.get("log_event_id"):
        for m_user in LOG_USER_RE.finditer(text):
            add_ent("PERSON", m_user.group(1), "structured_log_field")

    for m in TXN_RE.findall(text):
        add_ent("TRANSACTION_ID", m.upper(), "regex")

    for m in ACCOUNT_RE.findall(text):
        add_ent("ACCOUNT_ID", m.upper(), "regex")

    for m in AMOUNT_RE.findall(text):
        add_ent("AMOUNT", m, "regex")

    for m in ORG_SUFFIX_RE.findall(text):
        add_ent("ORGANISATION", m, "regex")

    m_speaker = CHAT_SPEAKER_RE.match(text.strip())
    if m_speaker:
        has_ts_prefix = bool(m_speaker.group(1))
        candidate = m_speaker.group(2).strip()
        words = candidate.split()
        cand_low = candidate.lower()
        # Require either a timestamped chat prefix OR a multi-word name so document section headings
        # such as "Scenario:", "Important:", or "Evidence files:" are never extracted as PERSON entities.
        if (
            cand_low not in {"row", "page", "email from", "subject", "date", "system", "alert", "time unknown", "finance desk"}
            and (has_ts_prefix or len(words) >= 2)
        ):
            add_ent("PERSON", candidate, "chat_speaker_pattern")

    for m in INITIAL_NAME_RE.findall(text):
        add_ent("PERSON", m, "initial_name_pattern")

    org_norms = {e["normalized_value"] for e in found if e["entity_type"] == "ORGANISATION"}
    # Strip leading "Key: " labels so capitalized field headers (e.g. "Incident Reference:", "Subject:")
    # and CSV event/activity/status columns aren't misclassified as PERSON entities.
    prose_for_names = text
    if structured_json and any(k in structured_json for k in ("activity", "event", "status", "source_ip", "ip_address")):
        prose_for_names = ""
    elif re.match(r"^(?:from|to|subject|date|email\s+from|incident\s+\w+|statement\s+\w+|investigation\s+\w+|summary|reported\s+by|affected\s+employee|scenario|important|suggested\s+workflow|evidence\s+files)\s*:", prose_for_names, re.IGNORECASE):
        prose_for_names = re.sub(r"^[^:]+:\s*", "", prose_for_names)

    for m in CAP_PAIR_NAME_RE.findall(prose_for_names):
        low_m = m.lower()
        if low_m in NON_PERSON_PAIRS or low_m in org_norms:
            continue
        toks_m = low_m.split()
        if any(tok in NON_PERSON_HEAD_WORDS for tok in toks_m):
            continue
        if any(
            suffix in low_m
            for suffix in (
                "bank", "ltd", "limited", "corp", "inc", "systems", "desk", "invoice", "memo",
                "alert", "missing", "statement", "attached", "login", "reset", "mailbox",
                "activity", "verification", "reference", "employee", "review", "support",
            )
        ):
            continue
        add_ent("PERSON", m, "regex_name_pattern")

    # 2. Structured CSV / Email header fields
    if structured_json:
        for k, v in structured_json.items():
            if not v or not isinstance(v, (str, int, float)):
                continue
            val = str(v).strip()
            kl = k.lower()
            if any(h in kl for h in ("user", "actor", "sender", "recipient", "name", "customer", "beneficiary")):
                # If email header like "Rohan Verma <rohan@example.com>"
                if "<" in val and ">" in val:
                    display_part = val.split("<", 1)[0].strip().strip('"')
                    if display_part:
                        add_ent("PERSON", display_part, "structured_field")
                elif "@" not in val and not val.upper().startswith(("ACC", "TXN", "USR")):
                    add_ent("PERSON", val, "structured_field")
            elif any(h in kl for h in ("account", "acct")):
                add_ent("ACCOUNT_ID", val, "structured_field")
            elif any(h in kl for h in ("txn", "transaction", "utr", "reference")):
                add_ent("TRANSACTION_ID", val, "structured_field")
            elif kl in {"ip", "ip_address", "source_ip", "client_ip", "remote_ip"} and _is_valid_ipv4(val):
                add_ent("IP_ADDRESS", val, "structured_field")
            elif kl in {"location", "city", "branch", "geo"}:
                add_ent("LOCATION", val, "structured_field")
            elif kl in {"amount", "value", "txn_amount"}:
                add_ent("AMOUNT", val, "structured_field")
            elif kl in {"org", "organisation", "organization", "bank", "merchant"}:
                add_ent("ORGANISATION", val, "structured_field")

    # 3. spaCy statistical NER when model is loaded
    if nlp is not None and nlp.has_pipe("ner"):
        if doc is None:
            doc = nlp(text[:4000])
        # Machine log fields explicitly identify codes, hosts, users and addresses. NER sometimes
        # spans across key=value tokens and labels them as people, organizations, or truncated dates.
        machine_fields = []
        if structured_json and structured_json.get("log_event_id"):
            snippet = text[:4000]
            machine_fields = [m.span() for m in LOG_KV_RE.finditer(snippet)]
            ts_prefix = re.match(r"^\[[^\]]+\]", snippet)
            if ts_prefix:
                machine_fields.append(ts_prefix.span())
        for ent in doc.ents:
            if machine_fields and any(
                not (ent.end_char <= start or ent.start_char >= end) for start, end in machine_fields
            ):
                continue
            if ent.label_ == "PERSON":
                add_ent("PERSON", ent.text, "spacy_ner")
            elif ent.label_ == "ORG":
                add_ent("ORGANISATION", ent.text, "spacy_ner")
            elif ent.label_ in {"GPE", "LOC"}:
                add_ent("LOCATION", ent.text, "spacy_ner")
            elif ent.label_ == "DATE":
                add_ent("DATE", ent.text, "spacy_ner")
            elif ent.label_ == "TIME":
                add_ent("TIME", ent.text, "spacy_ner")

    return found, nlp_status


def compute_entity_similarity(entities_a: List[Dict[str, Any]], entities_b: List[Dict[str, Any]]) -> Tuple[float, List[Dict[str, str]]]:
    """Compute hybrid exact-identifier + fuzzy-entity match score M in [0, 1] and list matches."""
    if not entities_a or not entities_b:
        return 0.0, []

    strong_types = {"TRANSACTION_ID", "ACCOUNT_ID", "EMAIL", "IP_ADDRESS"}
    matches: List[Dict[str, str]] = []
    exact_strong = 0
    exact_other = 0
    fuzzy_sum = 0.0

    map_a = {(e["entity_type"], e["normalized_value"]): e for e in entities_a}
    map_b = {(e["entity_type"], e["normalized_value"]): e for e in entities_b}

    # Exact matches (exclude DATE/TIME so calendar-date overlap is scored strictly by temporal_T, not entity_M)
    for key, ent_a in map_a.items():
        if key[0] in {"DATE", "TIME"}:
            continue
        if key in map_b:
            etype, norm_val = key
            if etype in strong_types:
                exact_strong += 1
                matches.append({"type": etype, "value": ent_a["value"], "method": "exact_identifier"})
            else:
                exact_other += 1
                matches.append({"type": etype, "value": ent_a["value"], "method": "exact_entity"})

    # Fuzzy person/organisation name matching when not already exact
    fuzzy_types = {"PERSON", "ORGANISATION"}
    names_a = [e for e in entities_a if e["entity_type"] in fuzzy_types]
    names_b = [e for e in entities_b if e["entity_type"] in fuzzy_types]
    for ea in names_a:
        for eb in names_b:
            if ea["entity_type"] != eb["entity_type"]:
                continue
            if ea["normalized_value"] == eb["normalized_value"]:
                continue
            ratio = SequenceMatcher(None, ea["normalized_value"], eb["normalized_value"]).ratio()
            if ratio >= 0.82:
                fuzzy_sum += ratio
                matches.append(
                    {
                        "type": ea["entity_type"],
                        "value": f"{ea['value']} ~ {eb['value']}",
                        "method": f"fuzzy_match ({ratio:.2f})",
                    }
                )

    if not matches:
        return 0.0, []

    # Score saturates cleanly at 1.0; strong identifier overlap contributes strongly
    raw_score = min(1.0, exact_strong * 0.55 + exact_other * 0.30 + fuzzy_sum * 0.25)
    return round(raw_score, 4), matches
