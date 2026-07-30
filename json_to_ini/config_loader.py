"""Load config.yaml from the package directory. No Secrets Manager dependency."""
import os
import logging
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

_logger = logging.getLogger(__name__)


def _find_config_file(config_file=None):
    """Resolve config path: explicit path, then json_to_ini/config.yaml, then cwd config.yaml."""
    if config_file and os.path.isfile(config_file):
        return config_file
    base = Path(__file__).resolve().parent
    local = base / "config.yaml"
    if local.exists():
        return str(local)
    if Path("config.yaml").exists():
        return "config.yaml"
    return str(local)


def load_config(config_file=None):
    """Load config.yaml; returns dict. Uses PyYAML if available. Returns {} if file not found (e.g. Lambda env-only)."""
    path = _find_config_file(config_file)
    if yaml is None:
        raise ImportError("PyYAML is required for config loading. Install with: pip install pyyaml")
    if not os.path.isfile(path):
        _logger.info("Config file not found at %s; using env/defaults", path)
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    _logger.info("Config loaded from %s", path)
    return data or {}


def get_value(config, key_path, default=None):
    """Get nested value by dot path, e.g. get_value(cfg, 'LoissS3Bucket.Response_Prefix')."""
    obj = config
    for key in key_path.split("."):
        obj = (obj or {}).get(key)
        if obj is None:
            return default
    return obj


def get_s3_config(config_file=None):
    """
    Load config and return S3-related values, with env override for credentials and prefixes.
    Use in Lambda: set S3_BUCKET or LOISS_S3_BUCKET for bucket, and optionally AWS_REGION, JSON_SOURCE_PREFIX, INI_DEST_PREFIX, PROCESSED_PREFIX, ERRORED_PREFIX.
    Returns dict: bucket, region, access_key, secret_key, response_prefix (JSON source), processed_prefix, final_prefix (INI dest), errored_prefix.
    Semantics: response_prefix = where to read JSON (Final_Response_Prefix / JSONRESPONSES);
               final_prefix = where to write INI (Response_Prefix / RESPONSES).
    """
    try:
        config = load_config(config_file)
    except Exception:
        config = {}
    loiss = config.get("LoissS3Bucket") or {}
    # Prefer Lambda env vars; fall back to config.yaml
    bucket = os.getenv("S3_BUCKET") or os.getenv("LOISS_S3_BUCKET") or loiss.get("Loiss_S3_Bucket", "")
    region = os.getenv("AWS_REGION") or loiss.get("Region_Name", "us-east-1")
    # Prefer Lambda env vars; fall back to config.yaml
    access_key = os.getenv("S3_BUCKET_AWS_ACCESS_KEY_ID", "") or loiss.get("S3_Bucket_Aws_Access_Key_Id", "")
    secret_key = os.getenv("S3_BUCKET_AWS_SECRET_ACCESS_KEY", "") or loiss.get("S3_Bucket_Aws_Secret_Access_Key", "")
    # JSON source = Final_Response_Prefix (JSONRESPONSES); INI dest = Response_Prefix (RESPONSES)
    json_source = os.getenv("JSON_SOURCE_PREFIX") or loiss.get("Final_Response_Prefix", "JSONRESPONSES")
    ini_dest = os.getenv("INI_DEST_PREFIX") or loiss.get("Response_Prefix", "RESPONSES")
    processed = os.getenv("PROCESSED_PREFIX") or loiss.get("Processed_Files", "PROCESSED")
    errored = os.getenv("ERRORED_PREFIX") or loiss.get("Errored_Prefix", "ERRORED")
    return {
        "bucket": bucket,
        "region": region,
        "access_key": access_key,
        "secret_key": secret_key,
        "response_prefix": json_source,
        "processed_prefix": processed,
        "final_prefix": ini_dest,
        "errored_prefix": errored,
    }
