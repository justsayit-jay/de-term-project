"""Fetch an anonymous ORCID Public API record and save its full JSON."""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import requests


def validate_orcid_id(orcid_id: str) -> None:
    """Validate the hyphenated format and ISO 7064 MOD 11-2 checksum."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]", orcid_id):
        raise ValueError(
            f"{orcid_id!r}: Invalid ORCID iD format; "
            "expected 0000-0000-0000-0000 (final character may be X)."
        )

    digits = orcid_id.replace("-", "")
    total = 0
    for digit in digits[:-1]:
        total = (total + int(digit)) * 2
    checksum = (12 - total % 11) % 11
    expected = "X" if checksum == 10 else str(checksum)
    if digits[-1] != expected:
        raise ValueError(f"{orcid_id}: Invalid ORCID iD checksum.")


def fetch_orcid_record(orcid_id: str) -> Any:
    """Return the entire decoded JSON; raise ValueError or RuntimeError on failure."""
    validate_orcid_id(orcid_id)
    url = f"https://pub.orcid.org/v3.0/{orcid_id}/record"

    try:
        response = requests.get(
            url,
            headers={"Accept": "application/vnd.orcid+json"},
            timeout=(5, 30),
        )
        response.raise_for_status()
    except requests.Timeout as exc:
        raise RuntimeError(
            f"{orcid_id}: Timeout (connect: 5s, read: 30s)."
        ) from exc
    except requests.ConnectionError as exc:
        raise RuntimeError(f"{orcid_id}: Connection error: {exc}") from exc
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "unknown"
        if status == 404:
            raise RuntimeError(f"{orcid_id}: Record not found (HTTP 404).") from exc
        raise RuntimeError(f"{orcid_id}: HTTP error {status}.") from exc
    except requests.RequestException as exc:
        raise RuntimeError(f"{orcid_id}: Request error: {exc}") from exc

    try:
        return response.json()
    except ValueError as exc:
        raise RuntimeError(f"{orcid_id}: JSON parsing error: {exc}") from exc


def save_orcid_record(orcid_id: str, data: Any, output_dir: str | Path) -> Path:
    """Save JSON without changing its structure, and return the output path."""
    validate_orcid_id(orcid_id)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{orcid_id}.json"
    with output_path.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("orcid_id", help="ORCID iD, e.g. 0000-0002-3141-7859")
    args = parser.parse_args(argv)

    print(f"Fetching ORCID record: {args.orcid_id}", flush=True)
    try:
        data = fetch_orcid_record(args.orcid_id)
        output_path = save_orcid_record(args.orcid_id, data, Path("data/orcid/raw"))
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"Error processing ORCID {args.orcid_id}: {exc}", file=sys.stderr)
        return 1

    print(f"Saved: {output_path.as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
