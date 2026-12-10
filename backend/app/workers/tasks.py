"""
Background RQ task definitions.

Only a minimal infrastructure heartbeat task is included in Itch 1.
Actual submission processing stages will be added in subsequent iterations.
"""

from datetime import datetime, timezone


def worker_heartbeat(source: str = "manual") -> dict[str, str]:
    """Minimal smoke-test task verifying RQ job execution."""
    return {
        "status": "ok",
        "source": source,
        "processed_at": datetime.now(timezone.utc).isoformat(),
    }
