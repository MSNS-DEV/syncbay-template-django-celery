import pytest

from newsletter.csvio import CsvFormatError, decode_upload, parse_subscribers_csv, write_csv


def test_header_with_name_and_skips():
    text = (
        "Email,Name\n"
        "Ada@Example.com, Ada  Lovelace \n"
        "not-an-email,Bob\n"
        ",Nobody\n"
        "\n"
        "ada@example.com,Duplicate\n"
        "grace@example.com,\n"
    )
    result = parse_subscribers_csv(text)
    assert [(r.row, r.email, r.name) for r in result.rows] == [
        (2, "ada@example.com", "Ada Lovelace"),
        (7, "grace@example.com", ""),
    ]
    assert [(s.row, s.reason) for s in result.skipped] == [
        (3, "invalid email"),
        (4, "missing email"),
        (6, "duplicate in file"),
    ]
    assert result.total == 5


def test_semicolon_and_first_last_name_columns():
    text = "first_name;last_name;E-mail\nAlan;Turing;alan@example.com\n"
    result = parse_subscribers_csv(text)
    assert result.rows[0].email == "alan@example.com"
    assert result.rows[0].name == "Alan Turing"


def test_headerless_file():
    result = parse_subscribers_csv("a@example.com,A\nb@example.com\n")
    assert [r.email for r in result.rows] == ["a@example.com", "b@example.com"]
    assert result.rows[0].row == 1


def test_missing_email_column():
    with pytest.raises(CsvFormatError):
        parse_subscribers_csv("name,company\nAda,Analytical\n")


def test_empty_and_binary():
    with pytest.raises(CsvFormatError):
        parse_subscribers_csv("")
    with pytest.raises(CsvFormatError):
        parse_subscribers_csv("email\n\x00\x01")


def test_decode_upload_handles_bom_and_cp1252():
    assert decode_upload("﻿email\n".encode()) == "email\n"
    assert decode_upload("email,name\nz@example.com,Zoë\n".encode("cp1252")).endswith("Zoë\n")


def test_export_neutralises_formulas():
    lines = list(write_csv([["x@example.com", "=HYPERLINK(1)", "active", "form", None, None]]))
    assert lines[0].startswith("email,name,status")
    assert "'=HYPERLINK(1)" in lines[1]
