import json
import os
from datetime import datetime
from pathlib import Path

AUDIT_LOG_FILE = Path(os.getenv("OUTPUT_DIR", "./output")) / "audit_history.json"


def log_audit(component, action, details=None):
    """Appends an entry to the audit history file."""
    os.makedirs(AUDIT_LOG_FILE.parent, exist_ok=True)

    entry = {
        "timestamp": datetime.now().isoformat(),
        "component": component,
        "action": action,
        "details": details
    }

    history = []
    if AUDIT_LOG_FILE.exists():
        try:
            with open(AUDIT_LOG_FILE, "r") as f:
                history = json.load(f)
        except Exception:
            history = []

    history.append(entry)

    # Keep only the last 1000 entries to prevent file bloating
    if len(history) > 1000:
        history = history[-1000:]

    with open(AUDIT_LOG_FILE, "w") as f:
        json.dump(history, f, indent=4)
