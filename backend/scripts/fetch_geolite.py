"""Download GeoLite2 databases during a private container build."""
import os
import shutil
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path


def main():
    key = Path("/run/secrets/maxmind_key").read_text().strip()
    target = Path("/app/backend/data/geoip")
    target.mkdir(parents=True, exist_ok=True)
    for edition in ("GeoLite2-City", "GeoLite2-ASN"):
        query = urllib.parse.urlencode({"edition_id": edition, "license_key": key, "suffix": "tar.gz"})
        try:
            with tempfile.TemporaryFile() as archive:
                with urllib.request.urlopen("https://download.maxmind.com/app/geoip_download?" + query, timeout=180) as response:
                    shutil.copyfileobj(response, archive)
                archive.seek(0)
                with tarfile.open(fileobj=archive, mode="r:gz") as tar:
                    member = next(m for m in tar.getmembers() if m.isfile() and m.name.endswith("/" + edition + ".mmdb"))
                    with tar.extractfile(member) as source, (target / (edition + ".mmdb")).open("wb") as output:
                        shutil.copyfileobj(source, output)
            from maxminddb import open_database
            with open_database(str(target / (edition + ".mmdb"))) as db:
                assert db.metadata().database_type == edition
            print("Verified", edition, flush=True)
        except Exception:
            raise RuntimeError("GeoLite2 download or validation failed for " + edition) from None


if __name__ == "__main__":
    main()
