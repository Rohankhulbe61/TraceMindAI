from types import SimpleNamespace

from app.services.entity_service import extract_entities_for_record
from app.services.claim_comparison import compare_claims


def test_ocr_form_labels_are_not_people():
    for label in ('Transaction Date', 'Transaction Time', 'Transaction Type', 'Transaction Amount'):
        entities, _ = extract_entities_for_record('Displayed text: ' + label + ': 2026-12-01',
                                                {'kind': 'ocr_displayed_text'})
        assert not any(e['entity_type'] == 'PERSON' for e in entities)
    entities, _ = extract_entities_for_record('Displayed text: Reported by: Amit Sharma',
                                            {'kind': 'ocr_displayed_text'})
    assert [(e['entity_type'], e['value']) for e in entities] == [('PERSON', 'Amit Sharma')]


def test_transaction_scoped_conflicts():
    def record(id, file, content):
        return SimpleNamespace(id=id, evidence_id=file, content=content,
                               source_filename=file, page_or_row='Line 1')
    rows = [record('1', 'receipt', 'TXN12345'), record('2', 'receipt', 'Amount: INR 45,000'),
            record('3', 'statement', 'TXN12345'), record('4', 'statement', 'Amount: INR 54,000'),
            record('5', 'other', 'TXN99999'), record('6', 'other', 'Amount: INR 12,000')]
    findings = list(compare_claims(rows))
    assert len(findings) == 1
    assert findings[0][2:4] == ('AMOUNT_CONTRADICTION', 'MEDIUM')
