import csv
import io
import json
from typing import Any


def rows_to_json(rows: list[dict[str, Any]]) -> str:
    return json.dumps(rows, ensure_ascii=False, indent=2)


def rows_to_csv(rows: list[dict[str, Any]], fieldnames: list[str]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        flat = {}
        for key in fieldnames:
            value = row.get(key)
            if isinstance(value, (dict, list)):
                flat[key] = json.dumps(value, ensure_ascii=False)
            elif isinstance(value, bool):
                flat[key] = "true" if value else "false"
            else:
                flat[key] = value
        writer.writerow(flat)
    return buf.getvalue()
