"""CSV parsing for imports and CSV writing for exports. Pure functions, no database access."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

MAX_NAME_LENGTH = 200
EXPORT_COLUMNS = ["email", "name", "status", "source", "created_at", "confirmed_at"]


class CsvFormatError(ValueError):
    """The file cannot be imported at all (no email column, not text, …)."""


@dataclass(frozen=True)
class Row:
    row: int  # 1-based line number in the file, header included
    email: str
    name: str


@dataclass(frozen=True)
class Skipped:
    row: int
    email: str
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {"row": self.row, "email": self.email, "reason": self.reason}


@dataclass
class ParseResult:
    rows: list[Row]
    skipped: list[Skipped]
    total: int  # data rows seen (excluding the header and blank lines)


def decode_upload(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise CsvFormatError("The file is not a text CSV file (UTF-8 or Windows-1252).")


def normalise_email(value: str) -> str:
    return value.strip().strip("<>").strip().lower()


def is_valid_email(value: str) -> bool:
    if not value or len(value) > 254:
        return False
    try:
        validate_email(value)
    except ValidationError:
        return False
    return True


def _dialect(sample: str) -> type[csv.Dialect] | csv.Dialect:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        return csv.excel


def parse_subscribers_csv(text: str) -> ParseResult:
    """Parse subscriber rows.

    The header must contain an ``email`` column (case-insensitive; ``e-mail`` and
    ``email address`` also work) and may contain ``name``, or ``first_name`` + ``last_name``.
    A file without a header is accepted when its first cell is an email address; columns are
    then ``email, name``.
    """
    if "\x00" in text:
        raise CsvFormatError("The file contains NUL bytes; it is not a CSV file.")
    reader = csv.reader(io.StringIO(text, newline=""), _dialect(text[:4096]))
    try:
        first = next(reader)
    except StopIteration as exc:
        raise CsvFormatError("The file is empty.") from exc
    except csv.Error as exc:
        raise CsvFormatError(f"The file is not valid CSV: {exc}") from exc

    header = [cell.strip().lower().replace("_", " ").replace("-", "") for cell in first]
    email_aliases = {"email", "email address", "emailaddress", "mail"}
    email_col = next((i for i, h in enumerate(header) if h in email_aliases), None)
    name_col = first_col = last_col = None
    data_rows: Iterable[list[str]]
    start = 2
    if email_col is not None:
        name_col = next((i for i, h in enumerate(header) if h in {"name", "full name"}), None)
        first_col = next((i for i, h in enumerate(header) if h in {"first name", "firstname"}), None)
        last_col = next((i for i, h in enumerate(header) if h in {"last name", "lastname"}), None)
        data_rows = reader
    elif first and is_valid_email(normalise_email(first[0])):
        email_col, name_col, start = 0, 1, 1
        data_rows = _chain([first], reader)
    else:
        raise CsvFormatError('No "email" column found in the header row.')

    rows: list[Row] = []
    skipped: list[Skipped] = []
    seen: set[str] = set()
    total = 0
    try:
        for offset, cells in enumerate(data_rows):
            line = start + offset
            if not any(cell.strip() for cell in cells):
                continue
            total += 1
            raw_email = cells[email_col] if email_col < len(cells) else ""
            email = normalise_email(raw_email)
            if not email:
                skipped.append(Skipped(line, "", "missing email"))
                continue
            if not is_valid_email(email):
                skipped.append(Skipped(line, raw_email.strip()[:254], "invalid email"))
                continue
            if email in seen:
                skipped.append(Skipped(line, email, "duplicate in file"))
                continue
            seen.add(email)
            rows.append(Row(line, email, _name(cells, name_col, first_col, last_col)))
    except csv.Error as exc:
        raise CsvFormatError(f"The file is not valid CSV: {exc}") from exc
    return ParseResult(rows=rows, skipped=skipped, total=total)


def _chain(head: list[list[str]], tail: Iterator[list[str]]) -> Iterator[list[str]]:
    yield from head
    yield from tail


def _cell(cells: list[str], index: int | None) -> str:
    if index is None or index >= len(cells):
        return ""
    return cells[index].strip()


def _name(cells: list[str], name_col: int | None, first_col: int | None, last_col: int | None) -> str:
    name = _cell(cells, name_col)
    if not name:
        name = " ".join(p for p in (_cell(cells, first_col), _cell(cells, last_col)) if p)
    return " ".join(name.split())[:MAX_NAME_LENGTH]


def _safe_cell(value: str) -> str:
    # Neutralise spreadsheet formula injection (=, +, -, @ at the start of a cell).
    return "'" + value if value[:1] in {"=", "+", "-", "@", "\t", "\r"} else value


def write_csv(rows: Iterable[Iterable[object]]) -> Iterator[str]:
    """Yield CSV lines for a streaming response."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(EXPORT_COLUMNS)
    yield buffer.getvalue()
    for row in rows:
        buffer.seek(0)
        buffer.truncate()
        writer.writerow(["" if v is None else _safe_cell(str(v)) for v in row])
        yield buffer.getvalue()
