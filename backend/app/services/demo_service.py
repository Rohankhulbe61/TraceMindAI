"""Synthetic demonstration dataset generator and loader for TraceMind AI."""

import threading
from email.message import EmailMessage
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pymupdf as fitz
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import IS_VERCEL
from app.models.entities import Investigation
from app.services.analysis_orchestrator import run_investigation_analysis
from app.services.ingestion_service import ingest_evidence_bytes
from app.utils.security import deterministic_id_scope, generate_id

_DEMO_HYDRATE_LOCK = threading.Lock()
DEFAULT_VERCEL_DEMO_ID = "DEMO-SYNTHETIC01"


DEMO_INVESTIGATION_TITLE = "Multi-Channel Cyber-Enabled Financial Fraud Investigation [SYNTHETIC DEMO]"
DEMO_INVESTIGATION_DESC = (
    "SYNTHETIC DEMONSTRATION DATA — Fictional scenario modeling an unauthorized disbursement inquiry "
    "across corporate email, internal chat logs, server logs, authentication records, a PDF incident summary, "
    "and transaction exports. Designed to demonstrate cross-source correlation, ChronoTrace timeline reconstruction, "
    "EvidenceX inconsistency detection, and ECVE human verification."
)


def _build_eml(from_addr: str, to_addr: str, subject: str, date_str: str, x_ip: str, body: str) -> bytes:
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg["Date"] = date_str
    if x_ip:
        msg["X-Originating-IP"] = x_ip
    msg.set_content(body)
    return msg.as_bytes()


def _build_incident_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    lines = [
        "SYNTHETIC DEMONSTRATION DATA - PRELIMINARY INCIDENT REPORT",
        "Organisation: Meridian FinTech Ltd (Fictional Demo Entity)",
        "Reported Date: 2026-03-14 11:30:00 IST",
        "",
        "1. Summary of Reported Event:",
        "Senior Finance Analyst Rohan Verma (rohan.verma@meridianfin.example, Account ACC-7712)",
        "reported suspicious mailbox access involving transaction TXN-2048.",
        "",
        "2. Initial Observations:",
        "An outbound email was recorded at 2026-03-14 10:30:00 IST requesting settlement of",
        "INR 25,000 (Rs. 25,000) under TXN-2048 to beneficiary account ACC-9941 (Vikram Nair,",
        "Apex Cloud Services). Chat logs at 2026-03-14 10:45:00 IST reflect confirmation.",
        "",
        "3. Open Questions for Investigator Verification:",
        "Authentication logs indicate remote login from IP 203.0.113.88 prior to 09:00 IST.",
        "Investigators should cross-check server logs, transaction ledger figures, and",
        "verify whether the transaction was authorized by the account holder.",
    ]
    y = 60
    for idx, line in enumerate(lines):
        fontsize = 13 if idx == 0 else 10.5
        page.insert_text((50, y), line, fontsize=fontsize)
        y += 20 if line else 12
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def generate_synthetic_demo_files() -> List[Tuple[str, str, bytes]]:
    """Generate all 8 synthetic demonstration evidence files in memory."""
    email_001 = _build_eml(
        from_addr="Rohan Verma <rohan.verma@meridianfin.example>",
        to_addr="Priya Sharma <priya.sharma@meridianfin.example>",
        subject="[SYNTHETIC DEMO] Urgent Vendor Settlement TXN-2048",
        date_str="Sat, 14 Mar 2026 10:30:00 +0530",
        x_ip="203.0.113.88",
        body=(
            "SYNTHETIC DEMONSTRATION DATA\n\n"
            "Hi Priya,\n\n"
            "Please approve the urgent vendor settlement TXN-2048 to beneficiary account ACC-9941 "
            "(Vikram Nair, Apex Cloud Services). A payment was initiated from account ACC-7712 "
            "for ₹25,000 and is authorized for immediate release.\n\n"
            "Regards,\nRohan Verma"
        ),
    )

    email_002 = _build_eml(
        from_addr="Ananya Iyer <ananya.iyer@meridianfin.example>",
        to_addr="Priya Sharma <priya.sharma@meridianfin.example>",
        subject="[SYNTHETIC DEMO] Re: SOC Review & Routine IT Maintenance",
        date_str="Sat, 14 Mar 2026 11:05:00 +0530",
        x_ip="198.51.100.42",
        body=(
            "SYNTHETIC DEMONSTRATION DATA\n\n"
            "Hi Priya,\n\n"
            "Please preserve all correspondence regarding TXN-2048 and IP 203.0.113.88 for review. "
            "Note that Karan Mehta (ACC-3105) is unrelated to this inquiry.\n\n"
            "Separately, routine quarterly SSL certificate maintenance for the intranet portal "
            "will occur on Sunday at 02:00 IST.\n\n"
            "Thanks,\nAnanya Iyer"
        ),
    )

    chat_001 = (
        "# SYNTHETIC DEMONSTRATION DATA - Internal Treasury Chat Export\n"
        "[2026-03-14 10:45:00 IST] Priya Sharma: Received email for TXN-2048. Confirming a transfer request was submitted from ACC-7712 to ACC-9941.\n"
        "[2026-03-14 10:47:00 IST] Rohan Verma: Wait, I did not authorize any payment for TXN-2048! My session appears compromised.\n"
        "Ananya Iyer: SOC desk opened ticket for ACC-9941 and Vikram Nair — timestamp missing in preliminary chat export.\n"
    ).encode("utf-8")

    chat_002 = (
        "# SYNTHETIC DEMONSTRATION DATA - General Operations Chat Export\n"
        "[2026-03-14 12:15:00 IST] Karan Mehta: Cafeteria catering invoice REF-8801 settled for ₹1,200.\n"
        "[2026-03-14 12:20:00 IST] Priya Sharma: A transfer request was submitted for quarterly office stationery supplies under REF-8802.\n"
    ).encode("utf-8")

    server_logs = (
        "timestamp,source_ip,user_email,endpoint,action,details\n"
        "2026-03-14 09:00:00 IST,198.51.100.42,rohan.verma@meridianfin.example,POST /api/payments/execute,PAYMENT_EXECUTED,Executed TXN-2048 from ACC-7712 to ACC-9941 (Vikram Nair)\n"
        "2026-03-14 11:10:00 IST,192.0.2.15,karan.mehta@meridianfin.example,GET /api/payroll/summary,VIEW_REPORT,Routine payroll export viewed\n"
    ).encode("utf-8")

    auth_logs = (
        "timestamp,user_email,ip_address,event_type,account_id,status,notes\n"
        "2026-03-14 08:52:00 IST,rohan.verma@meridianfin.example,203.0.113.88,LOGIN_SUCCESS,ACC-7712,SUCCESS,External IP session authenticated before transfer\n"
        "2026-03-14 10:25:00 IST,rohan.verma@meridianfin.example,198.51.100.42,VPN_SESSION,ACC-7712,SUCCESS,Corporate VPN login detected\n"
        "2026-03-14 11:00:00 IST,karan.mehta@meridianfin.example,192.0.2.15,LOGIN_SUCCESS,ACC-3105,SUCCESS,Standard workstation login\n"
    ).encode("utf-8")

    transaction_report = (
        "transaction_id,timestamp,source_account,destination_account,amount,status,beneficiary_notes\n"
        "TXN-2048,2026-03-14 09:02:00 IST,ACC-7712,ACC-9941,₹35,000,COMPLETED,Disbursement to Vikram Nair / Apex Cloud Services\n"
        "TXN-2055,2026-03-14 14:15:00 IST,ACC-3105,ACC-1102,₹4,500,COMPLETED,Routine cloud hosting renewal\n"
    ).encode("utf-8")

    incident_pdf = _build_incident_pdf()

    return [
        ("email_001.eml", "message/rfc822", email_001),
        ("email_002.eml", "message/rfc822", email_002),
        ("chat_001.txt", "text/plain", chat_001),
        ("chat_002.txt", "text/plain", chat_002),
        ("server_logs.csv", "text/csv", server_logs),
        ("authentication_logs.csv", "text/csv", auth_logs),
        ("incident_report.pdf", "application/pdf", incident_pdf),
        ("transaction_report.csv", "text/csv", transaction_report),
    ]


def write_sample_files_to_disk(target_dir: Path) -> None:
    """Persist the 8 synthetic sample files on disk under backend/sample_data/ if missing."""
    target_dir.mkdir(parents=True, exist_ok=True)
    for fname, _, payload in generate_synthetic_demo_files():
        out_path = target_dir / fname
        if not out_path.exists():
            out_path.write_bytes(payload)


def load_demo_investigation(
    db: Session,
    run_analysis: bool = True,
    owner_uid: str = "local-default",
    fixed_id: Optional[str] = None,
) -> Dict:
    """Create a synthetic demo investigation scoped to owner_uid, ingest all 8 files, and run pipeline."""
    target_id = fixed_id or (DEFAULT_VERCEL_DEMO_ID if IS_VERCEL else generate_id("DEMO"))

    # If deterministic demo already exists in this DB, return it idempotently
    existing = (
        db.query(Investigation)
        .filter(Investigation.id == target_id, Investigation.owner_uid == owner_uid)
        .first()
    )
    if existing and IS_VERCEL and fixed_id is None and target_id == DEFAULT_VERCEL_DEMO_ID:
        return {
            "investigation_id": existing.id,
            "title": existing.title,
            "is_demo": True,
            "ingested_evidence_ids": [e.id for e in existing.evidence_files],
            "analysis": None,
        }
    if existing and fixed_id:
        return {
            "investigation_id": existing.id,
            "title": existing.title,
            "is_demo": True,
            "ingested_evidence_ids": [e.id for e in existing.evidence_files],
            "analysis": None,
        }

    with deterministic_id_scope(target_id):
        inv = Investigation(
            id=target_id,
            owner_uid=owner_uid,
            title=DEMO_INVESTIGATION_TITLE,
            description=DEMO_INVESTIGATION_DESC,
            notes=(
                "SYNTHETIC DEMONSTRATION DATA: Inspect TXN-2048 across email_001.eml (₹25,000 @ 10:30 IST), "
                "transaction_report.csv (₹35,000 @ 09:02 IST), server_logs.csv (09:00 IST), chat_001.txt (10:45 IST + missing timestamp), "
                "and chat_002.txt (false-positive semantic match REF-8802)."
            ),
            status="ACTIVE",
            is_demo=True,
        )
        db.add(inv)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.query(Investigation).filter(Investigation.id == target_id).first()
            if existing:
                return {
                    "investigation_id": existing.id,
                    "title": existing.title,
                    "is_demo": True,
                    "ingested_evidence_ids": [e.id for e in existing.evidence_files],
                    "analysis": None,
                }
            raise
        db.refresh(inv)

        ingested_ids = []
        for fname, mime, payload in generate_synthetic_demo_files():
            ev = ingest_evidence_bytes(db, inv, fname, mime, payload, owner_uid=owner_uid, storage_mode="LOCAL")
            ingested_ids.append(ev.id)

        analysis_summary = None
        if run_analysis:
            analysis_summary = run_investigation_analysis(db, inv)

        return {
            "investigation_id": inv.id,
            "title": inv.title,
            "is_demo": True,
            "ingested_evidence_ids": ingested_ids,
            "analysis": analysis_summary,
        }


def ensure_demo_hydrated(
    db: Session,
    investigation_id: str = DEFAULT_VERCEL_DEMO_ID,
    owner_uid: str = "local-default",
) -> Optional[Investigation]:
    """Thread-safely hydrate a deterministic DEMO-* case on cold serverless /tmp containers."""
    inv = (
        db.query(Investigation)
        .filter(Investigation.id == investigation_id, Investigation.owner_uid == owner_uid)
        .first()
    )
    if inv is not None:
        return inv
    with _DEMO_HYDRATE_LOCK:
        inv = (
            db.query(Investigation)
            .filter(Investigation.id == investigation_id, Investigation.owner_uid == owner_uid)
            .first()
        )
        if inv is not None:
            return inv
        load_demo_investigation(db, run_analysis=True, owner_uid=owner_uid, fixed_id=investigation_id)
        return (
            db.query(Investigation)
            .filter(Investigation.id == investigation_id, Investigation.owner_uid == owner_uid)
            .first()
        )
