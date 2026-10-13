import csv
import io

import pytest

import backend.batch_csv as batch_csv
from backend.batch_csv import (
    CSVRowError,
    CSVUploadError,
    parse_csv,
    validate_csv_row,
)


@pytest.fixture
def csv_customer():
    return {
        "customerID": "DEMO-001",
        "gender": "Female",
        "SeniorCitizen": "0",
        "Partner": "Yes",
        "Dependents": "No",
        "tenure": "1",
        "PhoneService": "No",
        "MultipleLines": "No phone service",
        "InternetService": "DSL",
        "OnlineSecurity": "No",
        "OnlineBackup": "Yes",
        "DeviceProtection": "No",
        "TechSupport": "No",
        "StreamingTV": "No",
        "StreamingMovies": "No",
        "Contract": "Month-to-month",
        "PaperlessBilling": "Yes",
        "PaymentMethod": "Electronic check",
        "MonthlyCharges": "29.85",
        "TotalCharges": "",
    }


def encode_csv(headers, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(headers)
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def customer_file(customer):
    return encode_csv(list(customer), [list(customer.values())])


def test_bom_alias_and_blank_charges(csv_customer):
    content = b"\xef\xbb\xbf" + customer_file(csv_customer)
    row = parse_csv(content)[0]
    customer = validate_csv_row(row)

    assert customer.customer_id == "DEMO-001"
    assert customer.tenure == 1
    assert customer.MonthlyCharges == 29.85
    assert customer.TotalCharges is None


def test_optional_columns_can_be_omitted(csv_customer):
    csv_customer.pop("customerID")
    csv_customer.pop("TotalCharges")

    customer = validate_csv_row(parse_csv(customer_file(csv_customer))[0])

    assert customer.customer_id is None
    assert customer.TotalCharges is None


def test_missing_required_column(csv_customer):
    csv_customer.pop("tenure")
    with pytest.raises(CSVUploadError, match="Missing required"):
        parse_csv(customer_file(csv_customer))


def test_label_column_rejected(csv_customer):
    csv_customer["Churn"] = "Yes"
    with pytest.raises(CSVUploadError, match="Unexpected columns"):
        parse_csv(customer_file(csv_customer))


def test_duplicate_customer_alias_rejected(csv_customer):
    headers = list(csv_customer) + ["customer_id"]
    with pytest.raises(CSVUploadError, match="duplicate"):
        parse_csv(encode_csv(headers, []))


def test_wrong_column_count(csv_customer):
    with pytest.raises(CSVUploadError, match="number of columns"):
        parse_csv(encode_csv(list(csv_customer), [["one value"]]))


@pytest.mark.parametrize("content", [
    b"",
    b"\xff",
    b"a,\x00b\n1,2\n",
    b'"unterminated',
])
def test_invalid_file_rejected(content):
    with pytest.raises(CSVUploadError):
        parse_csv(content)


def test_header_only_rejected(csv_customer):
    with pytest.raises(CSVUploadError, match="no customer rows"):
        parse_csv(encode_csv(list(csv_customer), []))


def test_upload_size_limit(csv_customer, monkeypatch):
    content = customer_file(csv_customer)
    monkeypatch.setattr(batch_csv, "MAX_UPLOAD_BYTES", len(content) - 1)
    with pytest.raises(CSVUploadError, match="MiB"):
        parse_csv(content)


def test_row_limit(csv_customer, monkeypatch):
    monkeypatch.setattr(batch_csv, "MAX_ROWS", 1)
    values = list(csv_customer.values())
    with pytest.raises(CSVUploadError, match="row limit"):
        parse_csv(encode_csv(list(csv_customer), [values, values]))


@pytest.mark.parametrize(("field", "value"), [
    ("tenure", "1.5"),
    ("SeniorCitizen", "True"),
    ("MonthlyCharges", "-1"),
    ("MonthlyCharges", "nan"),
    ("TotalCharges", "inf"),
    ("Contract", "Unknown"),
    ("MultipleLines", "Yes"),
])
def test_bad_customer_values_rejected(csv_customer, field, value):
    csv_customer[field] = value
    row = parse_csv(customer_file(csv_customer))[0]

    with pytest.raises(CSVRowError):
        validate_csv_row(row)


def test_invalid_row_does_not_prevent_valid_row(csv_customer):
    invalid = dict(csv_customer, tenure="not-a-number")
    content = encode_csv(
        list(csv_customer),
        [list(invalid.values()), list(csv_customer.values())],
    )
    rows = parse_csv(content)

    with pytest.raises(CSVRowError):
        validate_csv_row(rows[0])

    assert validate_csv_row(rows[1]).customer_id == "DEMO-001"
