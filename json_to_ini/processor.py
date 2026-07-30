"""
JSON-to-INI processing: read response JSON from storage, build INI, upload to final location, move JSON to processed.
Uses an S3 adapter interface so this package has no direct S3 dependency.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from . import builder

_logger = logging.getLogger(__name__)


class S3Adapter:
    """
    Adapter interface for S3-like storage. Caller must provide an object with these methods:
    - list_objects(prefix: str) -> List[str]
    - list_common_prefixes(prefix: str) -> List[str]
    - get_object(key: str) -> Optional[bytes]
    - copy_object(src_key: str, dest_key: str) -> bool
    - delete_object(key: str) -> bool
    - upload_file(key: str, content: bytes, content_type: str) -> bool
    """


def get_doc_ref_from_response_json(data: Dict) -> Optional[Dict]:
    """Extract DocumentReference from FHIR Bundle response JSON (first entry with resourceType DocumentReference)."""
    if not isinstance(data, dict):
        return None
    entries = data.get("entry") or []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        resource = entry.get("resource")
        if isinstance(resource, dict) and resource.get("resourceType") == "DocumentReference":
            return resource
    return None


def get_unique_id_from_response_json(data: Dict) -> str:
    """Extract unique ID from response JSON entry.extension (url = Esmd-Ext-UniqueId), valueString. Retain exact value."""
    if not isinstance(data, dict):
        return ""
    return builder.get_unique_id_from_extension(data.get("entry") or [])


def get_processed_folder_for_unique_id(
    processed_prefix: str,
    unique_id: str,
    s3: S3Adapter,
) -> str:
    """
    Find an existing folder under PROCESSED whose name contains the uniqueId (or uniqueId+timestamp).
    If found, return that folder prefix. If not, return PROCESSED/<unique_id>/. Retains exact unique_id (no / or - replacement).
    """
    prefix = processed_prefix if processed_prefix.endswith("/") else processed_prefix + "/"
    common_prefixes = s3.list_common_prefixes(prefix)
    for cp in common_prefixes:
        folder_part = cp[len(prefix) :].rstrip("/")
        if unique_id in folder_part:
            _logger.info("Using existing PROCESSED folder: %s", cp)
            return cp
    fallback = f"{prefix}{unique_id}/"
    _logger.info("No existing folder with uniqueId in name; using %s", fallback)
    return fallback


def _txt_content_matches_unique_id(txt_values: Dict[str, str], unique_id: str) -> bool:
    """True if .TXT content has uniqueID or entryUUID matching unique_id (case-insensitive)."""
    if not unique_id or not txt_values:
        return False
    val = builder._get_txt_value_case_insensitive(txt_values, "uniqueID", "entryUUID", "uniqueId")
    return bool(val and val.strip().lower() == unique_id.strip().lower())


def _get_txt_from_prefix(
    prefix: str,
    unique_id: str,
    s3: S3Adapter,
) -> tuple:
    """
    Find .TXT/.INI file by uniqueID in file content ONLY (ignore filename).
    Returns (txt_values, txt_key) or ({}, None) if not found.
    txt_key is the S3 key of the matching file (used to derive destination folder).
    """
    p = prefix if prefix.endswith("/") else prefix + "/"
    keys = s3.list_objects(p)
    txt_candidate_keys = [
        k for k in keys
        if k.lower().endswith(".txt") or k.lower().endswith(".ini")
    ]
    for k in txt_candidate_keys:
        raw = s3.get_object(k)
        parsed = builder.parse_txt_key_values(raw) if raw else {}
        if _txt_content_matches_unique_id(parsed, unique_id):
            _logger.info("Matched .TXT by uniqueID in content for uniqueId=%s: %s", unique_id, k)
            return (parsed, k)
    return ({}, None)


def _get_txt_from_processed(
    processed_prefix: str,
    unique_id: str,
    s3: S3Adapter,
) -> tuple:
    """
    Find .TXT file under PROCESSED by uniqueID in file content (never by filename).
    Tries, in order: PROCESSED/<uniqueId>/, then an existing folder whose name contains
    uniqueId (same rule as get_processed_folder_for_unique_id), then a full scan of PROCESSED.
    Returns (txt_values, txt_folder) where txt_folder is the S3 prefix of the folder
    containing the .TXT (for moving JSON). Returns ({}, None) if not found.
    """
    p = processed_prefix.rstrip("/")
    if not p:
        return ({}, None)

    exact_subfolder = f"{p}/{unique_id}"
    folder_from_layout = get_processed_folder_for_unique_id(
        processed_prefix, unique_id, s3
    ).rstrip("/")

    candidates: List[str] = [exact_subfolder]
    if folder_from_layout != exact_subfolder:
        candidates.append(folder_from_layout)

    for cand in candidates:
        txt_values, txt_key = _get_txt_from_prefix(cand, unique_id, s3)
        if txt_values and txt_key:
            txt_folder = txt_key.rsplit("/", 1)[0] + "/" if "/" in txt_key else f"{cand}/"
            return (txt_values, txt_folder)

    txt_values, txt_key = _get_txt_from_prefix(p, unique_id, s3)
    if not txt_values or not txt_key:
        _logger.warning(
            "No .TXT file with matching uniqueID found for uniqueId=%s under PROCESSED",
            unique_id,
        )
        return ({}, None)
    txt_folder = txt_key.rsplit("/", 1)[0] + "/" if "/" in txt_key else p + "/"
    return (txt_values, txt_folder)


def create_ini_from_response_json(
    response_prefix: str,
    processed_prefix: str,
    final_prefix: str,
    unique_id: str,
    doc_ref: Dict,
    s3: S3Adapter,
    transaction_id: str = "",
    source_json_key: Optional[str] = None,
    response_data: Optional[Dict] = None,
) -> bool:
    """
    For 1st response JSON (uniqueId_response.json or .JSON):
    - Read .TXT from PROCESSED/<folder with uniqueId>/
    - Get transaction ID from param, or full response (identifier->value), or doc_ref identifier
    - Build two .INI files (Submission + Response), upload to final_prefix
    - Move response JSON to PROCESSED/<uniqueId>/. Uses source_json_key for copy/delete if provided (handles .json vs .JSON).
    """
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    timestamp_short = __timestamp_short(ts)

    txt_values, txt_folder = _get_txt_from_processed(processed_prefix, unique_id, s3)
    # Resolve transactionID: param first, then get_transaction_id_from_response (identifier or entry.resource.extension)
    esmd_transaction_id = (
        transaction_id
        or (builder.get_transaction_id_from_response(response_data) if response_data else "")
    )

    ini1 = builder.build_ini_submission(ts, unique_id, txt_values)
    ini2 = builder.build_ini_response(ts, unique_id, esmd_transaction_id, txt_values)

    key1 = f"{final_prefix}/{unique_id}_response_{timestamp_short}_Submission.INI"
    key2 = f"{final_prefix}/{unique_id}_response_{timestamp_short}_Response.INI"
    s3.upload_file(key1, ini1.encode("utf-8"), "text/plain")
    s3.upload_file(key2, ini2.encode("utf-8"), "text/plain")
    _logger.info("Created INI files: %s, %s", key1, key2)

    dest_folder = txt_folder or get_processed_folder_for_unique_id(processed_prefix, unique_id, s3)
    # Use actual S3 key for copy/delete so .JSON vs .json is preserved
    response_key = source_json_key if source_json_key else f"{response_prefix}/{unique_id}_response.json"
    dest_basename = response_key.split("/")[-1] if "/" in response_key else f"{unique_id}_response.json"
    dest_key = f"{dest_folder.rstrip('/')}/{dest_basename}"
    if s3.copy_object(response_key, dest_key):
        s3.delete_object(response_key)
    return True


def __timestamp_short(ts: str) -> str:
    return ts.replace("-", "").replace(":", "")[:15]


def create_ini_from_timestamp_json(
    response_prefix: str,
    processed_prefix: str,
    final_prefix: str,
    unique_id: str,
    json_key: str,
    json_data: Dict,
    s3: S3Adapter,
) -> bool:
    """
    For 2nd type response JSON (uniqueId_timestamp.json):
    - Extract entry.resource.contained.issue -> display (responseType), code (action), diagnostics (messageType)
    - Build .INI (template 3) with transactionID/esMDTransactionID from response; move JSON to PROCESSED/<uniqueId>/.
    - Retains exact unique_id (no / or - replacement).
    """
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    timestamp_short = __timestamp_short(ts)

    entries = json_data.get("entry") or [] if isinstance(json_data, dict) else []
    txt_values, txt_folder = _get_txt_from_processed(processed_prefix, unique_id, s3)
    res = (entries[0].get("resource") or {}) if entries else {}
    transaction_id = builder.get_transaction_id_from_response(json_data)
    uuid_val = builder.get_id_from_response(json_data)
    status_from_response = builder.get_status_from_response(json_data)
    ini_content = builder.build_ini_type2(
        ts,
        unique_id,
        res,
        txt_values,
        uuid_val=uuid_val,
        transaction_id=transaction_id,
        status_from_response=status_from_response,
    )
    key_ini = f"{final_prefix}/{unique_id}_response_{timestamp_short}.INI"
    s3.upload_file(key_ini, ini_content.encode("utf-8"), "text/plain")
    _logger.info("Created INI from timestamp JSON: %s", key_ini)

    dest_folder = txt_folder or get_processed_folder_for_unique_id(processed_prefix, unique_id, s3)
    basename = json_key.split("/")[-1] if "/" in json_key else json_key
    dest_key = f"{dest_folder.rstrip('/')}/{basename}"
    if s3.copy_object(json_key, dest_key):
        s3.delete_object(json_key)
    return True


def _endswith_json(key_or_basename: str) -> bool:
    """True if key or basename ends with .json (case-insensitive)."""
    return key_or_basename.lower().endswith(".json")


def _endswith_response_json(key_or_basename: str) -> bool:
    """True if key or basename ends with _response.json (case-insensitive)."""
    return key_or_basename.lower().endswith("_response.json")


def _endswith_submission_error_json(key_or_basename: str) -> bool:
    """True if basename ends with _submission_error.json (case-insensitive)."""
    return key_or_basename.lower().endswith("_submission_error.json")


def _submission_error_basename_to_unique_id(basename: str) -> str:
    """uniqueId from {uniqueId}_submission_error.json (suffix match is case-insensitive)."""
    if not _endswith_submission_error_json(basename):
        return ""
    suffix = "_submission_error.json"
    return basename[: len(basename) - len(suffix)]


def move_submission_error_jsons(
    response_prefix: str,
    errored_prefix: str,
    s3: S3Adapter,
) -> Tuple[int, List[str]]:
    """
    Move each * _submission_error.json under response_prefix to errored_prefix/<uniqueId>/<basename>.
    uniqueId: Esmd-Ext-UniqueId from JSON when parseable, else parsed from filename.
    Returns (moved_count, error_messages).
    """
    err_root = (errored_prefix or "").strip().rstrip("/")
    if not err_root:
        return 0, []

    p = response_prefix if response_prefix.endswith("/") else response_prefix + "/"
    keys = s3.list_objects(p)
    error_keys = [
        k for k in keys
        if _endswith_submission_error_json(k.split("/")[-1] if "/" in k else k)
    ]
    moved = 0
    errors: List[str] = []

    for src_key in error_keys:
        basename = src_key.split("/")[-1] if "/" in src_key else src_key
        raw = s3.get_object(src_key)
        unique_id = ""
        if raw:
            try:
                data = json.loads(raw.decode("utf-8"))
                if isinstance(data, dict):
                    unique_id = get_unique_id_from_response_json(data)
            except Exception:
                pass
        if not unique_id:
            unique_id = _submission_error_basename_to_unique_id(basename)
        if not unique_id:
            errors.append(f"Skipped submission error (no unique_id): {src_key}")
            continue
        dest_key = f"{err_root}/{unique_id}/{basename}"
        if s3.copy_object(src_key, dest_key):
            s3.delete_object(src_key)
            moved += 1
            _logger.info("Moved submission error JSON: %s -> %s", src_key, dest_key)
        else:
            errors.append(f"Could not move {src_key} to {dest_key}")

    return moved, errors


def _response_basename_to_unique_id(basename: str) -> str:
    """Extract unique_id from response filename (e.g. xyz_response.json or xyz_response.JSON -> xyz). Case-insensitive extension."""
    if not _endswith_response_json(basename):
        return ""
    suffix = "_response.json"
    return basename[: len(basename) - len(suffix)]


def _type2_basename_to_unique_id(basename: str) -> str:
    """Derive unique_id from any .json basename so we can process every file. Strip .json, then use first segment before '_' or full stem."""
    if not _endswith_json(basename):
        return ""
    stem = basename[: basename.lower().rfind(".json")]
    if not stem:
        return ""
    # id_timestamp or id_2024_01_01 -> use first segment; singleword -> use as-is
    if "_" in stem:
        return stem.split("_")[0]
    return stem


def process_type2_response_jsons(
    response_prefix: str,
    processed_prefix: str,
    final_prefix: str,
    unique_id: str,
    s3: S3Adapter,
) -> None:
    """
    Find JSON files in JSON source prefix matching uniqueId_<timestamp>.json (not _response.json),
    create one .INI per file (template 3), upload to final_prefix, move JSON to PROCESSED/<uniqueId>/.
    Retains exact unique_id (no / or - replacement).
    """
    prefix = f"{response_prefix}/{unique_id}_"
    keys = s3.list_objects(prefix)
    response_json_key_lower = f"{response_prefix}/{unique_id}_response.json".lower()
    type2_keys = [
        k for k in keys
        if _endswith_json(k)
        and k.lower() != response_json_key_lower
        and not _endswith_response_json(k)
    ]
    for json_key in type2_keys:
        raw = s3.get_object(json_key)
        if not raw:
            continue
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as e:
            _logger.warning("Could not parse type-2 JSON %s: %s", json_key, e)
            continue
        # Get uniqueID from type-2 JSON extension (Esmd-Ext-UniqueId) to identify correct .TXT
        type2_unique_id = get_unique_id_from_response_json(data) or unique_id
        try:
            create_ini_from_timestamp_json(
                response_prefix=response_prefix,
                processed_prefix=processed_prefix,
                final_prefix=final_prefix,
                unique_id=type2_unique_id,
                json_key=json_key,
                json_data=data,
                s3=s3,
            )
        except Exception as e:
            _logger.warning("Could not create INI from type-2 JSON %s: %s", json_key, e)


def run_all(
    response_prefix: str,
    processed_prefix: str,
    final_prefix: str,
    s3: "S3Adapter",
    errored_prefix: str = "ERRORED",
) -> Dict[str, Any]:
    """
    Process every JSON file in response_prefix (e.g. JSONRESPONSES): convert to INI (final_prefix),
    move to PROCESSED/<uniqueId>/. First: *_submission_error.json -> errored_prefix/<uniqueId>/.
    Then: *_response.json (Submission + Response INI). Then type-2 JSON per unique_id. Second pass:
    any remaining .json (orphan type-2) using unique_id from JSON extension or filename so no file
    is left behind.
    Returns dict with processed_count, submission_errors_moved, errors, and list of unique_ids processed.
    """
    processed_ids: List[str] = []
    errors: List[str] = []
    submission_errors_moved, se_errors = move_submission_error_jsons(
        response_prefix, errored_prefix, s3
    )
    errors.extend(se_errors)

    prefix = response_prefix if response_prefix.endswith("/") else response_prefix + "/"
    keys = s3.list_objects(prefix)
    response_keys = [k for k in keys if _endswith_response_json(k)]

    for response_key in response_keys:
        # unique_id: prefer extension Esmd-Ext-UniqueId from JSON, else exact filename stem (no slash/underscore replacement)
        basename = response_key.split("/")[-1] if "/" in response_key else response_key
        raw = s3.get_object(response_key)
        if not raw:
            errors.append(f"Could not read {response_key}")
            continue
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as e:
            errors.append(f"Invalid JSON {response_key}: {e}")
            continue
        # Prefer unique_id from JSON extension; fallback to filename stem so we don't leave _response.json behind
        unique_id = get_unique_id_from_response_json(data) or _response_basename_to_unique_id(basename)
        if not unique_id:
            errors.append(f"Skipped (no unique_id): {response_key}")
            continue
        doc_ref = get_doc_ref_from_response_json(data)
        transaction_id = builder.get_transaction_id_from_response(data)
        try:
            create_ini_from_response_json(
                response_prefix=response_prefix,
                processed_prefix=processed_prefix,
                final_prefix=final_prefix,
                unique_id=unique_id,
                doc_ref=doc_ref or {},
                s3=s3,
                transaction_id=transaction_id,
                source_json_key=response_key,
                response_data=data,
            )
            processed_ids.append(unique_id)
        except Exception as e:
            _logger.exception("Failed to process %s", response_key)
            errors.append(f"{response_key}: {e}")
            continue
        try:
            process_type2_response_jsons(
                response_prefix=response_prefix,
                processed_prefix=processed_prefix,
                final_prefix=final_prefix,
                unique_id=unique_id,
                s3=s3,
            )
        except Exception as e:
            _logger.warning("Type-2 processing failed for %s: %s", unique_id, e)

    # Second pass: process every remaining .json (orphan type-2); use unique_id from extension or filename so none are left behind
    keys_after = s3.list_objects(prefix)
    orphan_json_keys = [
        k for k in keys_after
        if _endswith_json(k)
        and not _endswith_response_json(k)
        and not _endswith_submission_error_json(k.split("/")[-1] if "/" in k else k)
    ]
    for json_key in orphan_json_keys:
        raw = s3.get_object(json_key)
        if not raw:
            errors.append(f"Could not read {json_key}")
            continue
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as e:
            errors.append(f"Invalid JSON {json_key}: {e}")
            continue
        basename = json_key.split("/")[-1] if "/" in json_key else json_key
        unique_id = get_unique_id_from_response_json(data) or _type2_basename_to_unique_id(basename)
        if not unique_id:
            errors.append(f"Skipped (no unique_id): {json_key}")
            continue
        try:
            create_ini_from_timestamp_json(
                response_prefix=response_prefix,
                processed_prefix=processed_prefix,
                final_prefix=final_prefix,
                unique_id=unique_id,
                json_key=json_key,
                json_data=data,
                s3=s3,
            )
            if unique_id not in processed_ids:
                processed_ids.append(unique_id)
        except Exception as e:
            _logger.exception("Failed to process %s", json_key)
            errors.append(f"{json_key}: {e}")

    return {
        "processed_count": len(processed_ids),
        "processed_ids": processed_ids,
        "submission_errors_moved": submission_errors_moved,
        "errors": errors,
    }
