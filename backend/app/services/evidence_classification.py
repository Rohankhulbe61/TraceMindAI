"""Shared evidence classification helpers separating archive containers, documentation, and incident artifacts."""

from pathlib import PurePosixPath
import re
from typing import Any, Dict, List, Literal, Set, Tuple

from app.models.entities import EvidenceFile, EvidenceRecord

EvidenceRole = Literal["ARCHIVE_CONTAINER", "DOCUMENTATION", "INCIDENT_EVIDENCE"]

_DOC_FILENAME_RE = re.compile(
    r"^(?:readme|instructions?|dataset[-_ ]?notes?|overview[-_ ]?notes?|changelog|license|about)(?:[-_ ].+)?(?:\.(?:txt|md|rst|docx|pdf))?$",
    re.IGNORECASE,
)

_DOC_CONTENT_MARKERS = (
    "suggested workflow:",
    "synthetic evidence dataset",
    "this dataset is for software testing only",
    "for demonstration and evaluation purposes only",
    "create a separate synthetic investigation",
)


def classify_evidence_role(ev: EvidenceFile) -> EvidenceRole:
    """Classify an EvidenceFile row into ARCHIVE_CONTAINER, DOCUMENTATION, or INCIDENT_EVIDENCE."""
    if bool(getattr(ev, "is_archive_container", False)) or (ev.file_format or "").upper() == "ZIP":
        return "ARCHIVE_CONTAINER"

    raw_name = str(getattr(ev, "archive_relative_path", None) or ev.original_filename or "")
    leaf_name = PurePosixPath(raw_name.replace("\\", "/")).name.strip()
    fmt = (ev.file_format or "").upper()

    if fmt in {"TXT", "MD", "DOCX", "PDF"} and _DOC_FILENAME_RE.match(leaf_name):
        return "DOCUMENTATION"

    text_low = (getattr(ev, "extracted_text", "") or "").lower()[:4000]
    if fmt == "TXT" and text_low:
        marker_hits = sum(1 for marker in _DOC_CONTENT_MARKERS if marker in text_low)
        if marker_hits >= 2:
            return "DOCUMENTATION"

    return "INCIDENT_EVIDENCE"


def split_evidence_population(evidence_files: List[EvidenceFile]) -> Dict[str, Any]:
    """Return consistent, non-overlapping populations and counts across containers, docs, and incident files."""
    archive_containers: List[EvidenceFile] = []
    documentation_files: List[EvidenceFile] = []
    incident_files: List[EvidenceFile] = []
    extracted_files: List[EvidenceFile] = []

    for ev in evidence_files:
        role = classify_evidence_role(ev)
        if role == "ARCHIVE_CONTAINER":
            archive_containers.append(ev)
            continue
        if getattr(ev, "parent_archive_id", None):
            extracted_files.append(ev)
        if role == "DOCUMENTATION":
            documentation_files.append(ev)
        else:
            incident_files.append(ev)

    return {
        "all_rows": evidence_files,
        "archive_containers": archive_containers,
        "extracted_files": extracted_files,
        "documentation_files": documentation_files,
        "incident_files": incident_files,
        "archive_container_count": len(archive_containers),
        "extracted_file_count": len(extracted_files),
        "documentation_count": len(documentation_files),
        "incident_evidence_count": len(incident_files),
        "incident_evidence_ids": {ev.id for ev in incident_files},
        "documentation_ids": {ev.id for ev in documentation_files},
        "archive_container_ids": {ev.id for ev in archive_containers},
    }


def filter_incident_records(
    evidence_files: List[EvidenceFile],
    records: List[EvidenceRecord],
) -> Tuple[List[EvidenceFile], List[EvidenceRecord], Dict[str, Any]]:
    """Filter evidence files and records down to genuine incident artifacts using shared classification."""
    pop = split_evidence_population(evidence_files)
    inc_ids: Set[str] = pop["incident_evidence_ids"]
    inc_records = [r for r in records if r.evidence_id in inc_ids]
    return pop["incident_files"], inc_records, pop
