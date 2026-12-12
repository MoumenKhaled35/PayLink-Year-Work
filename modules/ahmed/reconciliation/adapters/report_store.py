import json
import os
from datetime import date, datetime, timezone
from pathlib import Path


class FileReportStore:
    """One JSON file per (biller, day, file checksum). The checksum makes a corrected file for the
    same day a new report, and an identical file a no-op."""

    def __init__(self, directory):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, biller: str, day: date, checksum: str) -> Path:
        return self.dir / f"reconciliation-{biller}-{day.isoformat()}-{checksum[:12]}.json"

    def is_processed(self, biller: str, day: date, checksum: str) -> bool:
        return self._path(biller, day, checksum).exists()

    def save(self, report, checksum: str, source_file: str) -> Path:
        return self._write(report.biller, report.date, checksum, {
            **report.to_dict(), "status": "RECONCILED", "source_file": source_file})

    def save_rejected(self, biller: str, day: date, checksum: str, source_file: str,
                      reason: str) -> Path:
        return self._write(biller, day, checksum, {
            "biller": biller, "date": day.isoformat(), "status": "REJECTED", "reason": reason,
            "source_file": source_file})

    def _write(self, biller, day, checksum, data) -> Path:
        data.update(checksum=checksum, processed_at=datetime.now(timezone.utc).isoformat())
        path = self._path(biller, day, checksum)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
        os.replace(tmp, path)             # atomic: a reader never sees half a report
        return path
