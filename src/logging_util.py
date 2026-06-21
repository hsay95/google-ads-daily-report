"""Stdout + file logging. Call setup_logging() once from run.py."""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path


def setup_logging(logs_dir: Path) -> Path:
    logs_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = logs_dir / f"run-{stamp}.log"

    fmt = "%(asctime)s %(levelname)s %(name)s | %(message)s"
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    # Clear any prior handlers (safe for repeated invocations)
    root.handlers.clear()

    stream = logging.StreamHandler()
    stream.setFormatter(logging.Formatter(fmt))
    root.addHandler(stream)

    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(logging.Formatter(fmt))
    root.addHandler(fh)

    logging.getLogger("google.ads").setLevel(logging.WARNING)
    return log_file
