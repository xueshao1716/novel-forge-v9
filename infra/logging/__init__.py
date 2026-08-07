"""infra/logging — 统一 logging 配置。

用法::

    from infra.logging import setup_logging, get_logger
    setup_logging()
    log = get_logger(__name__)
    log.info("hello")
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

_CONFIGURED = False


def setup_logging(level: str | None = None, log_file: str | Path | None = None) -> None:
    """一次性配置根 logger。多次调用只生效第一次。"""
    global _CONFIGURED
    if _CONFIGURED:
        return

    lvl = (level or os.getenv("NF_LOG_LEVEL", "INFO")).upper()
    fmt = "%(asctime)s %(levelname)-5s [%(name)s] %(message)s"
    datefmt = "%H:%M:%S"

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if log_file:
        p = Path(log_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(p, encoding="utf-8"))

    logging.basicConfig(level=lvl, format=fmt, datefmt=datefmt, handlers=handlers, force=True)
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
