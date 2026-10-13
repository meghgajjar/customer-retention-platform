"""CSV structure checks and customer-row validation."""

import csv
import io
import re

from pydantic import ValidationError

from backend.api.schemas import CustomerInput

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10_000


class CSVUploadError(ValueError):
    """The uploaded file cannot be accepted."""


class CSVRowError(ValueError):
    """An individual customer row is invalid."""


def parse_csv(content: bytes) -> list[dict[str, str]]:
    if len(content) > MAX_UPLOAD_BYTES:
        raise CSVUploadError("CSV exceeds the 5 MiB limit.")

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CSVUploadError("CSV must use UTF-8 encoding.") from None

    if "\x00" in text:
        raise CSVUploadError("CSV contains null characters.")

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)

    try:
        original_headers = next(reader, None)
        if not original_headers:
            raise CSVUploadError("CSV is empty or has no header.")

        headers = [
            "customer_id" if name.strip() == "customerID" else name.strip()
            for name in original_headers
        ]

        if any(not name for name in headers):
            raise CSVUploadError("CSV contains an empty column name.")

        if len(headers) != len(set(headers)):
            raise CSVUploadError("CSV contains duplicate column names.")

        allowed = set(CustomerInput.model_fields)
        required = {
            name
            for name, field in CustomerInput.model_fields.items()
            if field.is_required()
        }

        missing = required - set(headers)
        if missing:
            raise CSVUploadError(
                "Missing required columns: " + ", ".join(sorted(missing))
            )

        unknown = set(headers) - allowed
        if unknown:
            raise CSVUploadError(
                "Unexpected columns: "
                + ", ".join(sorted(unknown))
                + ". Upload customer features only; remove any Churn label."
            )

        rows = []
        for values in reader:
            # Ignore physically empty lines, but validate populated records.
            if not values:
                continue

            row_number = len(rows) + 1
            if row_number > MAX_ROWS:
                raise CSVUploadError("CSV exceeds the 10,000-row limit.")

            if len(values) != len(headers):
                raise CSVUploadError(
                    f"Data row {row_number} has the wrong number of columns."
                )

            rows.append(dict(zip(headers, values)))

    except csv.Error:
        raise CSVUploadError(
            "Malformed CSV or a field exceeds the CSV parser's size limit."
        ) from None

    if not rows:
        raise CSVUploadError("CSV contains no customer rows.")

    return rows


def validate_csv_row(raw: dict[str, str]) -> CustomerInput:
    data = {key: value.strip() for key, value in raw.items()}

    if data.get("customer_id") == "":
        data["customer_id"] = None

    for field in ("SeniorCitizen", "tenure"):
        value = data.get(field)
        if value is None or not re.fullmatch(r"[+-]?[0-9]+", value):
            raise CSVRowError(f"{field} must be a whole number.")
        try:
            data[field] = int(value)
        except ValueError:
            raise CSVRowError(f"{field} is too large.") from None

    for field in ("MonthlyCharges", "TotalCharges"):
        value = data.get(field)

        if field == "TotalCharges" and value in (None, ""):
            data[field] = None
            continue

        try:
            data[field] = float(value)
        except (ValueError, TypeError, OverflowError):
            raise CSVRowError(f"{field} must be a number.") from None

    try:
        return CustomerInput.model_validate(data)
    except ValidationError as exc:
        messages = []
        for error in exc.errors(
            include_url=False,
            include_context=False,
            include_input=False,
        ):
            location = ".".join(str(part) for part in error["loc"])
            messages.append(f"{location or 'row'}: {error['msg']}")

        raise CSVRowError("; ".join(messages)[:1000]) from None
