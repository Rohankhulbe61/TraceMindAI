"""Administrator utility to inspect or assign legacy 'local-default' investigations.

Historical investigations created under 'local-default' are never exposed to guests
and are never automatically assigned to the first registered user. Run this script
explicitly when you want to transfer historical local-default cases to an approved
Supabase investigator UUID.

Usage (from backend/):
  python -m scripts.assign_legacy_workspace --list
  python -m scripts.assign_legacy_workspace --target-uid <SUPABASE_USER_UUID> --confirm
"""

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.auth.supabase_auth import LEGACY_LOCAL_UID
from app.config import settings
from app.database import SessionLocal, ensure_runtime_initialized
from app.models.entities import (
    ActivityEvent,
    ArchiveStagingSession,
    EvidenceFile,
    EvidenceProvenanceEvent,
    Investigation,
    NotificationItem,
    WorkspaceMember,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect or reassign legacy local-default workspace data.")
    parser.add_argument("--list", action="store_true", help="List investigations currently owned by local-default.")
    parser.add_argument("--target-uid", type=str, help="Approved investigator Supabase UUID to receive ownership.")
    parser.add_argument("--confirm", action="store_true", help="Apply the reassignment.")
    args = parser.parse_args()

    ensure_runtime_initialized()
    db = SessionLocal()
    try:
        invs = db.query(Investigation).filter(Investigation.owner_uid == LEGACY_LOCAL_UID).all()
        if args.list or not args.target_uid:
            print(f"Found {len(invs)} investigation(s) owned by '{LEGACY_LOCAL_UID}':")
            for inv in invs:
                print(f"  - {inv.id}: {inv.title} (status={inv.status}, created={inv.created_at})")
            return 0

        target_uid = args.target_uid.strip()
        if not target_uid or target_uid == LEGACY_LOCAL_UID:
            print("Invalid --target-uid.", file=sys.stderr)
            return 2

        is_approved = target_uid in settings.allowed_user_id_set or (
            db.query(WorkspaceMember)
            .filter(WorkspaceMember.uid == target_uid, WorkspaceMember.is_active.is_(True))
            .first()
            is not None
        )
        if not is_approved:
            print(
                f"Target UID '{target_uid}' is not in TRACEMIND_ALLOWED_USER_IDS or active workspace_members.",
                file=sys.stderr,
            )
            return 2

        if not args.confirm:
            print(f"Dry preview: would reassign {len(invs)} investigation(s) from '{LEGACY_LOCAL_UID}' to '{target_uid}'. Pass --confirm to apply.")
            return 0

        inv_count = (
            db.query(Investigation)
            .filter(Investigation.owner_uid == LEGACY_LOCAL_UID)
            .update({"owner_uid": target_uid}, synchronize_session=False)
        )
        ev_count = (
            db.query(EvidenceFile)
            .filter(EvidenceFile.owner_uid == LEGACY_LOCAL_UID)
            .update({"owner_uid": target_uid}, synchronize_session=False)
        )
        prv_count = (
            db.query(EvidenceProvenanceEvent)
            .filter(EvidenceProvenanceEvent.owner_uid == LEGACY_LOCAL_UID)
            .update({"owner_uid": target_uid}, synchronize_session=False)
        )
        stg_count = (
            db.query(ArchiveStagingSession)
            .filter(ArchiveStagingSession.owner_uid == LEGACY_LOCAL_UID)
            .update({"owner_uid": target_uid}, synchronize_session=False)
        )
        act_count = (
            db.query(ActivityEvent)
            .filter(ActivityEvent.owner_uid == LEGACY_LOCAL_UID)
            .update({"owner_uid": target_uid}, synchronize_session=False)
        )
        ntf_count = (
            db.query(NotificationItem)
            .filter(NotificationItem.owner_uid == LEGACY_LOCAL_UID)
            .update({"owner_uid": target_uid}, synchronize_session=False)
        )
        db.commit()
        print(
            f"Reassigned legacy data to '{target_uid}': "
            f"investigations={inv_count}, evidence_files={ev_count}, provenance={prv_count}, "
            f"staging={stg_count}, activity={act_count}, notifications={ntf_count}"
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
