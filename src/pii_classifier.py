"""Step 3a: classify columns that probably hold sensitive data.

The agent never reads a single row, so no personal data can leak through it.
What can still leak is the *column names* - `salary`, `ssn`, `aadhaar` are
revealing on their own, and the report ends up on disk and on a dashboard.

So we do two things with the same pass: produce a data-classification inventory
(the artefact a compliance review actually asks for), and give report_builder
the list of names to mask.

Matching is on names and types only. It is a heuristic: it will miss a column
called `col_17` that holds phone numbers, and it will flag `email_template_id`
if the patterns are loose. Treat the inventory as a starting point for a human,
not as a compliance certificate.
"""

import re

# category -> (exact tokens, substring patterns)
# Exact matches are high confidence; substring matches are medium.
PII_PATTERNS = {
    "secret": (
        {"password", "passwd", "pwd", "password_hash", "api_key", "apikey", "secret",
         "secret_key", "token", "api_token", "access_token", "refresh_token",
         "private_key", "client_secret", "otp", "salt"},
        {"password", "secret", "api_key", "apikey", "token", "private_key"},
    ),
    "identity": (
        {"ssn", "social_security_number", "aadhaar", "aadhar", "pan", "pan_number",
         "passport", "passport_number", "national_id", "nic", "driving_licence",
         "drivers_license", "tax_id", "date_of_birth", "dob", "birth_date", "gender"},
        {"ssn", "aadhaar", "aadhar", "passport", "national_id", "date_of_birth",
         "birth_date", "tax_id"},
    ),
    "financial": (
        {"salary", "ctc", "compensation", "card_number", "cardno", "cvv", "iban",
         "account_number", "account_no", "bank_account", "routing_number",
         "upi_id", "pay_rate", "annual_income"},
        {"salary", "card_number", "cvv", "iban", "bank_account", "account_number",
         "routing_number", "income"},
    ),
    "contact": (
        {"email", "email_address", "work_email", "personal_email", "phone",
         "phone_number", "mobile", "mobile_number", "telephone", "address",
         "address_line1", "address_line2", "street", "postcode", "zip", "zipcode",
         "pincode", "latitude", "longitude", "ip_address"},
        {"email", "phone", "mobile", "address_line", "postcode", "zipcode",
         "ip_address"},
    ),
    "health": (
        {"diagnosis", "medical_record_number", "mrn", "blood_group", "allergy",
         "medication", "disability", "health_condition"},
        {"diagnosis", "medical", "blood_group", "medication"},
    ),
    "name": (
        {"full_name", "first_name", "last_name", "middle_name", "maiden_name",
         "father_name", "mother_name"},
        set(),
    ),
}

# Sensitivity ranking, used to sort the inventory and to pick a severity.
CATEGORY_SEVERITY = {
    "secret": "high",
    "identity": "high",
    "financial": "high",
    "health": "high",
    "contact": "medium",
    "name": "low",
}

# A hashed or encrypted secret is the correct design, not a finding.
PROTECTED_SUFFIXES = ("_hash", "_hashed", "_digest", "_encrypted", "_enc", "_bcrypt")


def _normalise(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def classify_column(column_name):
    """Returns {category, confidence, protected} for a sensitive column, else None."""
    normalised = _normalise(column_name)
    protected = normalised.endswith(PROTECTED_SUFFIXES)

    for category, (exact, substrings) in PII_PATTERNS.items():
        if normalised in exact:
            return {"category": category, "confidence": "high", "protected": protected}

    for category, (_, substrings) in PII_PATTERNS.items():
        for pattern in substrings:
            if pattern in normalised:
                return {"category": category, "confidence": "medium", "protected": protected}

    return None


def build_inventory(schema):
    """Walks every column in the schema and returns the classification map."""
    entries = []
    for table in schema["tables"]:
        for column in table["columns"]:
            match = classify_column(column["name"])
            if match is None:
                continue
            entries.append({
                "table": table["name"],
                "column": column["name"],
                "type": column["type"],
                "category": match["category"],
                "confidence": match["confidence"],
                "protected": match["protected"],
                "severity": CATEGORY_SEVERITY[match["category"]],
            })

    by_category = {}
    for entry in entries:
        by_category.setdefault(entry["category"], []).append(f"{entry['table']}.{entry['column']}")

    return {
        "columns": sorted(entries, key=lambda e: (e["table"], e["column"])),
        "by_category": {k: sorted(v) for k, v in sorted(by_category.items())},
        "table_count": len({e["table"] for e in entries}),
        "column_count": len(entries),
    }


def redacted_names(inventory):
    """`{"table.column": "<redacted:category>"}` for report_builder to substitute."""
    return {
        f"{entry['table']}.{entry['column']}": f"<redacted:{entry['category']}>"
        for entry in inventory["columns"]
    }
