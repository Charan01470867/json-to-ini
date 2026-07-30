"""
Pure INI building from FHIR/JSON data. No S3 or I/O.
"""
from typing import Any, Dict, Optional

# FHIR extension URL for esMD unique ID
EXT_URL_UNIQUE_ID = "https://terminology.esmduat.cms.gov:8099/fhir/StructureDefinition/Esmd-Ext-UniqueId"


def parse_txt_key_values(txt_content: Optional[bytes]) -> Dict[str, str]:
    """Parse .TXT content into key=value dict. Supports [section] and key=value lines."""
    if not txt_content:
        return {}
    try:
        # utf-8-sig strips BOM so keys like esMDClaimID are not prefixed with \ufeff
        text = txt_content.decode("utf-8-sig") if isinstance(txt_content, bytes) else txt_content
    except Exception:
        text = str(txt_content)
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith(":"):
            continue
        if "=" in line:
            k, _, v = line.partition("=")
            values[k.strip()] = v.strip()
    return values


def _identifier_value(ident: Optional[Dict]) -> str:
    """Get value from FHIR identifier dict; value may be string or number. Returns stripped string or ''."""
    if not isinstance(ident, dict):
        return ""
    val = ident.get("value")
    if val is None:
        return ""
    return str(val).strip()


def get_transaction_id_from_response(data: Optional[Dict]) -> str:
    """
    Get transactionID from response JSON:
    1) If JSON has "identifier", use identifier[].value (first non-empty).
    2) Else, look for entry[].resource.extension[] where url contains "Esmd-Ext-TransactionId", use that extension's valueString.
    """
    if not isinstance(data, dict):
        return ""

    # 1) If "identifier" exists, get value from it (identifier is a single object)
    ident = data.get("identifier")
    if isinstance(ident, dict):
        v = _identifier_value(ident)
        if v:
            return v

    # 2) Else: entry[].resource.extension[] where url contains "Esmd-Ext-TransactionId" -> valueString
    for entry in data.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        resource = entry.get("resource")
        if not isinstance(resource, dict):
            continue
        for ext in resource.get("extension") or []:
            if not isinstance(ext, dict):
                continue
            url = ext.get("url") or ""
            if "Esmd-Ext-TransactionId" in url:
                val = ext.get("valueString")
                if val is not None:
                    return str(val).strip()

    return ""


def get_id_from_response(data: Optional[Dict]) -> str:
    """Extract id from JSON response for UUID in INI: Bundle-level 'id' or first entry.resource.id."""
    if not isinstance(data, dict):
        return ""
    bid = data.get("id")
    if bid is not None and str(bid).strip():
        return str(bid).strip()
    for entry in data.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        resource = entry.get("resource")
        if isinstance(resource, dict) and resource.get("id"):
            return str(resource.get("id", "")).strip()
    return ""


def get_unique_id_from_extension(entries: list) -> str:
    """
    Extract unique ID from JSON: look for extension where url contains Esmd-Ext-UniqueId, valueString.
    Searches entry.extension and entry.resource.extension (for type-2 response structure).
    """
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        for ext in entry.get("extension") or []:
            if not isinstance(ext, dict):
                continue
            url = ext.get("url") or ""
            if "Esmd-Ext-UniqueId" in url:
                val = ext.get("valueString") or ext.get("value")
                if val is not None:
                    return str(val).strip()
        resource = entry.get("resource")
        if isinstance(resource, dict):
            for ext in resource.get("extension") or []:
                if not isinstance(ext, dict):
                    continue
                url = ext.get("url") or ""
                if "Esmd-Ext-UniqueId" in url:
                    val = ext.get("valueString") or ext.get("value")
                    if val is not None:
                        return str(val).strip()
    return ""


def _get_txt_value_case_insensitive(txt_values: Dict[str, str], *keys: str) -> str:
    """Get first non-empty value from txt_values for any of the given keys (case-insensitive key match)."""
    if not txt_values:
        return ""
    key_lower = {k.lower(): k for k in txt_values}
    for key in keys:
        k_lower = key.lower()
        if k_lower in key_lower:
            v = txt_values.get(key_lower[k_lower], "")
            if v:
                return v
    return ""


def _ini_escape(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _split_metadata_from_txt(txt_values: Optional[Dict[str, str]]) -> tuple[str, str]:
    """
    Split load fields come only from .TXT metadata (keys matched case-insensitively).
    If SplitNumber has a value: splitLoadStatus is true, emit SplitNumber and ParentUniqueId lines.
    Otherwise splitLoadStatus from TXT or false; no split lines.
    """
    txt_values = txt_values or {}
    split_number = _get_txt_value_case_insensitive(txt_values, "SplitNumber")
    if split_number:
        parent_unique_id = _get_txt_value_case_insensitive(txt_values, "ParentUniqueId")
        split_load = "true"
        split_lines = (
            f"SplitNumber={_ini_escape(split_number)}\n"
            f"ParentUniqueId={_ini_escape(parent_unique_id)}\n"
        )
        return split_load, split_lines
    split_load = _get_txt_value_case_insensitive(txt_values, "splitLoadStatus") or "false"
    return split_load, ""


def build_ini_submission(
    timestamp: str,
    unique_id: str,
    txt_values: Optional[Dict[str, str]] = None,
) -> str:
    """Template 1: SUBMISSION."""
    txt_values = txt_values or {}
    split_load, split_lines = _split_metadata_from_txt(txt_values)
    return (
        "[esMDMessage]\n"
        "timestamp={ts}\n"
        "action=SUBMISSION\n"
        "messageType=XDR_Submission\n"
        "uniqueID={uid}\n"
        "esMDClaimID={claim}\n"
        "esMDCaseID={case}\n"
        "contentTypeCode={ct}\n"
        "patientID={patient}\n"
        "splitLoadStatus={split_load}\n"
        "{split_lines}"
        "hihProviderName=loiss\n"
        "tnFacility={tn_facility}\n"
        "tnPartNum={tn_part}\n"
        "tnRequest={tn_req}\n"
        "tnSubsys={tn_subsys}\n"
    ).format(
        ts=_ini_escape(
            timestamp or _get_txt_value_case_insensitive(txt_values, "timestamp")
        ),
        uid=_ini_escape(unique_id or _get_txt_value_case_insensitive(txt_values, "uniqueID")),
        claim=_ini_escape(_get_txt_value_case_insensitive(txt_values, "esMDClaimID")),
        case=_ini_escape(_get_txt_value_case_insensitive(txt_values, "esMDCaseID")),
        ct=_ini_escape(_get_txt_value_case_insensitive(txt_values, "contentTypeCode")),
        patient=_ini_escape(_get_txt_value_case_insensitive(txt_values, "patientID")),
        split_load=_ini_escape(split_load),
        split_lines=split_lines,
        tn_facility=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnFacility") or "0"),
        tn_part=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnPartNum") or "0"),
        tn_req=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnRequest") or "0"),
        tn_subsys=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnSubsys") or "0"),
    )


def build_ini_response(
    timestamp: str,
    unique_id: str,
    esmd_transaction_id: str,
    txt_values: Optional[Dict[str, str]] = None,
) -> str:
    """Template 2: RESPONSE with transactionID from first-response JSON (extension/identifier)."""
    txt_values = txt_values or {}
    split_load, split_lines = _split_metadata_from_txt(txt_values)
    uid = _ini_escape(unique_id or _get_txt_value_case_insensitive(txt_values, "uniqueID"))
    txn = _ini_escape(
        esmd_transaction_id
        or _get_txt_value_case_insensitive(txt_values, "transactionID")
    )
    return (
        "[esMDMessage]\n"
        "timestamp={ts}\n"
        "action=RESPONSE\n"
        "status=RequestAccepted\n"
        "messageType=XDR_Response\n"
        "uniqueID={uid}\n"
        "transactionID={txn}\n"
        "esMDClaimID={claim}\n"
        "esMDCaseID={case}\n"
        "contentTypeCode={ct}\n"
        "patientID={patient}\n"
        "splitLoadStatus={split_load}\n"
        "{split_lines}"
        "hihProviderName=loiss\n"
        "tnFacility={tn_facility}\n"
        "tnPartNum={tn_part}\n"
        "tnRequest={tn_req}\n"
        "tnSubsys={tn_subsys}\n"
    ).format(
        ts=_ini_escape(
            timestamp or _get_txt_value_case_insensitive(txt_values, "timestamp")
        ),
        uid=uid,
        txn=txn,
        claim=_ini_escape(_get_txt_value_case_insensitive(txt_values, "esMDClaimID")),
        case=_ini_escape(_get_txt_value_case_insensitive(txt_values, "esMDCaseID")),
        ct=_ini_escape(_get_txt_value_case_insensitive(txt_values, "contentTypeCode")),
        patient=_ini_escape(_get_txt_value_case_insensitive(txt_values, "patientID")),
        split_load=_ini_escape(split_load),
        split_lines=split_lines,
        tn_facility=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnFacility") or "0"),
        tn_part=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnPartNum") or "0"),
        tn_req=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnRequest") or "0"),
        tn_subsys=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnSubsys") or "0"),
    )


def _extract_issue_from_entry_resource(entry_resource: Dict) -> Dict:
    """Get first contained.issue from entry.resource (FHIR OperationOutcome style)."""
    contained = entry_resource.get("contained") or []
    for c in contained:
        if not isinstance(c, dict):
            continue
        issues = c.get("issue") or []
        for issue in issues:
            if isinstance(issue, dict):
                return issue
    return {}


def _first_coding_display(issue: Dict) -> str:
    details = issue.get("details") or {}
    coding = details.get("coding") if isinstance(details, dict) else None
    if isinstance(coding, list) and coding:
        return coding[0].get("display", "")
    return ""


def _first_coding_code(issue: Dict) -> str:
    details = issue.get("details") or {}
    coding = details.get("coding") if isinstance(details, dict) else None
    if isinstance(coding, list) and coding:
        return coding[0].get("code", "")
    return ""


def get_status_from_response(data: Optional[Dict]) -> str:
    """
    Get status code for INI from JSON at either:
    - entry[].resource.contained[].issue[].details.coding[].code
    - entry[].response.outcome.issue[].details.coding[].code
    Returns first non-empty code found.
    """
    if not isinstance(data, dict):
        return ""
    entries = data.get("entry") or []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        # Path 1: entry.resource.contained[].issue[].details.coding[].code
        resource = entry.get("resource")
        if isinstance(resource, dict):
            issue = _extract_issue_from_entry_resource(resource)
            code = _first_coding_code(issue)
            if code:
                return code
        # Path 2: entry.response.outcome.issue[].details.coding[].code
        response = entry.get("response")
        if isinstance(response, dict):
            outcome = response.get("outcome")
            if isinstance(outcome, dict):
                for issue in outcome.get("issue") or []:
                    if isinstance(issue, dict):
                        code = _first_coding_code(issue)
                        if code:
                            return code
    return ""


def build_ini_type2(
    timestamp: str,
    unique_id: str,
    entry_resource: Dict,
    txt_values: Optional[Dict[str, str]] = None,
    uuid_val: str = "",
    transaction_id: str = "",
    status_from_response: str = "",
) -> str:
    """Template 3: from entry.resource.contained.issue. Status from JSON (entry.resource.contained.issue or entry.response.outcome.issue) or txt."""
    txt_values = txt_values or {}
    split_load, split_lines = _split_metadata_from_txt(txt_values)
    txn = _ini_escape(
        transaction_id
        or _get_txt_value_case_insensitive(txt_values, "transactionID")
    )
    uid = _ini_escape(unique_id or _get_txt_value_case_insensitive(txt_values, "uniqueID"))
    issue = _extract_issue_from_entry_resource(entry_resource)
    response_type = _first_coding_display(issue)
    action = _first_coding_code(issue)
    message_type = issue.get("diagnostics", "")
    status = _ini_escape(
        status_from_response or _get_txt_value_case_insensitive(txt_values, "status")
    )
    return (
        "[esMDMessage]\n"
        "timestamp={ts}\n"
        "UUID={uuid}\n"
        "uniqueID={uid}\n"
        "responseType={rtype}\n"
        "action={action}\n"
        "messageType={mtype}\n"
        "Status={status}\n"
        "transactionID={txn}\n"
        "esMDClaimID={claim}\n"
        "esMDCaseID={case}\n"
        "contentTypeCode={ct}\n"
        "patientID={patient}\n"
        "hihProviderName=loiss\n"
        "splitLoadStatus={split_load}\n"
        "{split_lines}"
        "tnFacility={tn_facility}\n"
        "tnPartNum={tn_part}\n"
        "tnRequest={tn_req}\n"
        "tnSubsys={tn_subsys}\n"
    ).format(
        ts=_ini_escape(
            timestamp or _get_txt_value_case_insensitive(txt_values, "timestamp")
        ),
        uuid=_ini_escape(
            uuid_val or _get_txt_value_case_insensitive(txt_values, "UUID")
        ),
        uid=uid,
        rtype=_ini_escape(response_type),
        action=_ini_escape(action),
        mtype=_ini_escape(message_type),
        status=status,
        txn=txn,
        claim=_ini_escape(_get_txt_value_case_insensitive(txt_values, "esMDClaimID")),
        case=_ini_escape(_get_txt_value_case_insensitive(txt_values, "esMDCaseID")),
        ct=_ini_escape(_get_txt_value_case_insensitive(txt_values, "contentTypeCode")),
        patient=_ini_escape(_get_txt_value_case_insensitive(txt_values, "patientID")),
        split_load=_ini_escape(split_load),
        split_lines=split_lines,
        tn_facility=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnFacility") or "0"),
        tn_part=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnPartNum") or "0"),
        tn_req=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnRequest") or "0"),
        tn_subsys=_ini_escape(_get_txt_value_case_insensitive(txt_values, "tnSubsys") or "0"),
    )
