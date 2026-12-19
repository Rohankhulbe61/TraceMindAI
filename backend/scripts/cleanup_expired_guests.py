"""CLI job for safely cleaning up expired temporary guest workspaces.

Usage (from backend/):
  python -m scripts.cleanup_expired_guests --dry-run
  python -m scripts.cleanup_expired_guests [--delete-auth-users]
"""

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import SessionLocal, ensure_runtime_initialized
from app.services.cleanup_service import cleanup_expired_guests


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean up expired TraceMind AI guest workspaces.")
    parser.add_argument("--dry-run", action="store_true", help="Simulate cleanup without deleting records.")
    parser.add_argument(
        "--delete-auth-users",
        action="store_true",
        help="Also delete expired anonymous Supabase Auth users via service role key.",
    )
    args = parser.parse_args()

    ensure_runtime_initialized()
    db = SessionLocal()
    try:
        summary = cleanup_expired_guests(
            db,
            dry_run=args.dry_run,
            delete_auth_users=args.delete_auth_users,
        )
        print(json.dumps(summary, indent=2, default=str))
        return 1 if summary.get("failed_count", 0) > 0 else 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
