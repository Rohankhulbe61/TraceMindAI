"""Regenerate the small synthetic IPDR fixture with known, reviewable cases."""

import csv
from datetime import datetime, timedelta
from pathlib import Path

from app.services.ipdr_service import IPDR_COLUMNS


def generate(path: Path):
    rows = []

    def add(number, start, up=1048576, dest="198.51.100.10", imei=None,
            public_ip="203.0.113.10", public_port=40000, dest_port=443,
            cell="CELL-A", application="HTTPS"):
        end = start + timedelta(minutes=10)
        rows.append({"record_id": f"IPDR-{len(rows)+1:04d}",
                     "start_time_ist": start.strftime("%Y-%m-%d %H:%M:%S"),
                     "end_time_ist": end.strftime("%Y-%m-%d %H:%M:%S"),
                     "duration_sec": "600", "msisdn": number,
                     "imsi": f"404001{int(number[-4:]):09d}",
                     "imei": imei or f"356000{int(number[-4:]):09d}",
                     "private_ip": "10.0.0.5", "private_port": "50100",
                     "public_ip": public_ip, "public_port": str(public_port),
                     "dest_ip": dest, "dest_port": str(dest_port), "protocol": "TCP",
                     "application": application, "uplink_bytes": str(up),
                     "downlink_bytes": "524288", "cell_id": cell, "rat": "4G"})

    # Six numbers share the ordinary destination; only number 1 has a large night upload.
    for n in range(1, 7):
        number = f"91900000000{n}"
        handset = "356000000000001" if n in (1, 2) else None
        for day in range(1, 7):
            for j in range(5):
                hour = 9 + j * 2 + ((day + n + j) % 2)
                minute = (day * 7 + n * 11 + j * 13) % 50
                add(number, datetime(2026, 1, day, hour, minute), imei=handset,
                    public_port=40000 + n, cell=f"CELL-{n}")

    first = "919000000001"
    second = "919000000002"
    add(first, datetime(2026, 1, 7, 1, 0), up=500 * 1048576,
        imei="356000000000001", dest="198.51.100.20", public_port=41001)
    add(first, datetime(2026, 1, 7, 2, 4), imei="356000000000001", public_port=41001)
    add(first, datetime(2026, 1, 7, 3, 10), imei="356000000000001", public_port=41001)
    for n in (1, 2, 3):
        add(f"91900000000{n}", datetime(2026, 1, 8, 11, n * 3), up=20 * 1048576,
            dest="198.51.100.30", imei="356000000000001" if n in (1, 2) else None,
            public_port=42000 + n)
    # Same public IP + source port + protocol at overlapping times: attribution must be ambiguous.
    add(first, datetime(2026, 1, 9, 9, 0), imei="356000000000001", public_port=49999)
    add(second, datetime(2026, 1, 9, 9, 5), imei="356000000000001", public_port=49999)

    # Deliberate duplicate and invalid row demonstrate accounting.
    duplicate = dict(rows[0], record_id="IPDR-DUP")
    rows.append(duplicate)
    invalid = dict(rows[0], record_id="IPDR-BAD", uplink_bytes="broken")
    rows.append(invalid)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=IPDR_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    generate(Path(__file__).with_name("ipdr_planted.csv"))
