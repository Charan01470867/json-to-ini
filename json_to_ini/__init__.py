"""
JSON-to-INI: build .INI response files from CMS response JSON and optional PROCESSED .TXT metadata.
Upload INI to FINALRESPONSE; move JSON to PROCESSED/<uniqueId>/.

Use an S3Adapter (see processor.S3Adapter) to provide storage operations.
When run standalone, use config.yaml + get_s3_adapter_from_config() and Boto3S3Adapter.
"""
from . import builder
from .processor import (
    S3Adapter,
    create_ini_from_response_json,
    create_ini_from_timestamp_json,
    get_doc_ref_from_response_json,
    get_processed_folder_for_unique_id,
    get_unique_id_from_response_json,
    process_type2_response_jsons,
    run_all,
)
from .config_loader import load_config, get_value, get_s3_config
from .s3_adapter_boto3 import Boto3S3Adapter


def get_s3_adapter_from_config(config_file=None):
    """Load config.yaml and return a Boto3S3Adapter. For standalone use."""
    cfg = get_s3_config(config_file)
    return Boto3S3Adapter(
        bucket=cfg["bucket"],
        region=cfg["region"],
        access_key=cfg["access_key"],
        secret_key=cfg["secret_key"],
    )


__all__ = [
    "S3Adapter",
    "Boto3S3Adapter",
    "builder",
    "create_ini_from_response_json",
    "create_ini_from_timestamp_json",
    "get_doc_ref_from_response_json",
    "get_processed_folder_for_unique_id",
    "get_unique_id_from_response_json",
    "process_type2_response_jsons",
    "run_all",
    "load_config",
    "get_value",
    "get_s3_config",
    "get_s3_adapter_from_config",
]
