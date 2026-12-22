"""Compare explicit claims about the same transaction across evidence files."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import re

from app.services.entity_service import TXN_RE

AMOUNT = re.compile(r"(?:₹|INR\b|Rs\.?|USD\b|\$)\s*([\d,]+(?:\.\d{1,2})?)", re.I)
FIELD_AMOUNT = re.compile(r"(?:transaction\s+)?amount\s*:\s*(?:₹|INR|Rs\.?|USD|\$)?\s*([\d,]+(?:\.\d{1,2})?)", re.I)
AUTH = re.compile(r"\b(?:not authori[sz]ed|not approved|unauthori[sz]ed|did not (?:authori[sz]e|approve)|"
                  r"authori[sz]ed|approved)\b", re.I)


def claims(text):
    result = []
    for pattern in (AMOUNT, FIELD_AMOUNT):
        for match in pattern.finditer(text):
            try:
                value = Decimal(match.group(1).replace(',', ''))
            except InvalidOperation:
                continue
            if value > 0 and ('AMOUNT', value) not in result:
                result.append(('AMOUNT', value))
    for match in AUTH.finditer(text):
        word = match.group().lower()
        value = 'DENIED' if word.startswith(('not ', 'unauth', 'did not', 'denied', 'disputed')) else 'APPROVED'
        if ('AUTHORIZATION', value) not in result:
            result.append(('AUTHORIZATION', value))
    return result


def compare_claims(records):
    """Use a document context only when it contains exactly one transaction ID."""
    by_file = defaultdict(list)
    for record in records:
        by_file[record.evidence_id].append(record)
    grouped = defaultdict(list)
    for rows in by_file.values():
        ids = {m.upper().replace('-', '').replace('_', '') for r in rows for m in TXN_RE.findall(r.content or '')}
        if len(ids) != 1:
            continue
        transaction = next(iter(ids))
        for row in rows:
            for field, value in claims(row.content or ''):
                grouped[(transaction, field)].append((row, value))
    seen = set()
    for (transaction, field), entries in grouped.items():
        for i, (a, va) in enumerate(entries):
            for b, vb in entries[i+1:]:
                if a.evidence_id == b.evidence_id or va == vb:
                    continue
                key = (transaction, field, tuple(sorted((a.evidence_id, b.evidence_id))), tuple(sorted((str(va), str(vb)))))
                if key in seen:
                    continue
                seen.add(key)
                severity = 'HIGH' if field == 'AUTHORIZATION' else 'MEDIUM'
                yield a, b, field + '_CONTRADICTION', severity, (
                    f'Transaction {transaction} has differing {field.lower()} claims: {va} in '
                    f'{a.source_filename} ({a.page_or_row}) and {vb} in {b.source_filename} ({b.page_or_row}). '
                    'Review the original sources and context.'
                )
