from __future__ import annotations

import re

# Conservative field-name hints (not exhaustive).
# Purpose: flag schemas that LOOK like they may include PII.
PII_FIELD_HINTS = re.compile(
    r"(?i)\b("
    r"email|e-mail|mail\b|phone|mobile|msisdn|tel|telephone|"
    r"first\s*name|firstname|last\s*name|lastname|full\s*name|"
    r"address|street|zip|postal|postcode|city|state|province|country|"
    r"dob|date\s*of\s*birth|birth|passport|ssn|social\s*security|"
    r"national\s*id|dni|nie|nif|tax|vat|iban|swift|bank|"
    r"gender|sex\b|"
    r"ip\b|device|cookie|gaid|idfa"
    r")\b"
)
