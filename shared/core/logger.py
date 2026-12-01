"""전역 로거 설정.

uvicorn 등 다른 라이브러리가 먼저 핸들러를 붙여도 `force=True` 로 루트 로거를 재설정한다.
"""
from __future__ import annotations

import logging
import sys

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
_NOISY = ("httpx", "httpx2", "httpcore", "openai", "urllib3", "ragas", "datasets")


def setup_logging(level: str = "INFO") -> None:
    if hasattr(sys.stdout, "reconfigure"):
        # Windows 콘솔(cp949)에서 한글 로그가 깨지지 않도록
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:  # pragma: no cover
            pass
    logging.basicConfig(
        level=level.upper(),
        format=LOG_FORMAT,
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
        force=True,
    )
    for name in _NOISY:
        logging.getLogger(name).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
