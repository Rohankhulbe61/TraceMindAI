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
    for text in ('1. Amit Sharma - Complainant', 'Amit Sharma contacted Rahul Verma.'):
        entities, _ = extract_entities_for_record('Displayed text: ' + text, {'kind': 'ocr_displayed_text'})
        assert any(e['value'] == 'Amit Sharma' for e in entities)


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


def test_ocr_metadata_is_not_an_event():
    from app.services.timeline_service import is_event_worthy_record
    def row(text):
        return SimpleNamespace(content='Displayed text: ' + text,
                               structured_json={'kind': 'ocr_displayed_text'},
                               timestamp_raw=None, timestamp_normalized=None)
    assert not is_event_worthy_record(row('Incident Date: 19 Dec 2026'))
    assert not is_event_worthy_record(row('Officer details: Rajesh Kumar'))
    assert is_event_worthy_record(row('19 Dec 2026, 10:32 AM — Suspicious email received.'))
    assert is_event_worthy_record(row('19 Dec 2026, 10:41 AM — Chat discussion regarding files.'))
    from app.services.timestamp_utils import extract_timestamp_from_text
    raw, normalized, _ = extract_timestamp_from_text('19 Dec 2026, 10:32 AM — Suspicious email received.')
    assert raw == '19 Dec 2026, 10:32 AM' and normalized is not None


def test_graph_includes_finding_sources():
    from app.services.correlation_service import build_evidence_graph
    def evidence(id):
        return SimpleNamespace(id=id, original_filename=id, file_format='PNG', sha256_hash='hash',
                               file_size=1, processing_status='PROCESSED')
    def record(id, eid, amount):
        return SimpleNamespace(id=id, evidence_id=eid, content='Amount: INR ' + amount,
                               source_filename=eid, page_or_row='OCR page 1')
    finding = SimpleNamespace(id='f', title='Amount difference', inconsistency_type='AMOUNT_CONTRADICTION',
                              severity='MEDIUM', explanation='Review', review_status='PENDING',
                              record_a_id='a', record_b_id='b')
    graph = build_evidence_graph('test', [evidence('x'), evidence('y')],
                                 [record('a', 'x', '45,000'), record('b', 'y', '54,000')],
                                 [], [], [], consistency_findings=[finding])
    node = next(n for n in graph['nodes'] if n['id'] == 'finding:f')
    assert node['data']['absolute_difference'] == '9000'
    assert len([e for e in graph['edges'] if 'finding:f' in (e['source'], e['target'])]) == 2
