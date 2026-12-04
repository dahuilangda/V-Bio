import os


def monitor_database_url() -> str:
    """The monitor store's connection string, taken from the deployment environment."""
    url = os.environ.get("VBIO_MONITOR_DATABASE_URL", "").strip()
    if not url:
        raise SystemExit("VBIO_MONITOR_DATABASE_URL is required")
    return url
