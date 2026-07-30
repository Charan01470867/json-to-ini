"""
AWS Lambda handler for json_to_ini.

Invoked by EventBridge (schedule or event). Reads JSON from S3 prefix JSONRESPONSES (config: Final_Response_Prefix),
converts to .INI, writes to RESPONSES (config: Response_Prefix), and moves JSON to PROCESSED/<uniqueId>/.

Configure via config.yaml in the deployment package or environment variables:
  S3_BUCKET (required in Lambda if no config file)
  AWS_REGION, JSON_SOURCE_PREFIX, INI_DEST_PREFIX, PROCESSED_PREFIX, ERRORED_PREFIX
  S3_BUCKET_AWS_ACCESS_KEY_ID, S3_BUCKET_AWS_SECRET_ACCESS_KEY (optional; use IAM role in Lambda)
"""
import logging
import os

from json_to_ini import get_s3_config, get_s3_adapter_from_config, run_all

logger = logging.getLogger(__name__)


def _configure_logging():
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(level=getattr(logging, level, logging.INFO))
    logging.getLogger("json_to_ini").setLevel(getattr(logging, level, logging.INFO))


def handler(event, context):
    """
    Lambda entrypoint. Ignores event payload; lists JSON in JSONRESPONSES, processes all, returns summary.
    """
    _configure_logging()
    cfg = get_s3_config()
    bucket = cfg.get("bucket")
    if not bucket:
        logger.error("S3_BUCKET (or Loiss_S3_Bucket in config) is required")
        return {"statusCode": 400, "body": "S3_BUCKET not configured", "processed_count": 0}

    s3 = get_s3_adapter_from_config()
    result = run_all(
        response_prefix=cfg["response_prefix"],
        processed_prefix=cfg["processed_prefix"],
        final_prefix=cfg["final_prefix"],
        errored_prefix=cfg.get("errored_prefix") or "ERRORED",
        s3=s3,
    )
    status_code = 200 if not result.get("errors") else 207
    return {
        "statusCode": status_code,
        "processed_count": result["processed_count"],
        "processed_ids": result["processed_ids"],
        "submission_errors_moved": result.get("submission_errors_moved", 0),
        "errors": result["errors"],
    }
