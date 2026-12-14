"""Entry point of the Container Apps Job: python -m report_worker"""

from __future__ import annotations

import logging
import sys

from report_worker.config import get_settings
from report_worker.worker import run_once


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("azure", "weasyprint", "fontTools", "matplotlib", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return run_once(get_settings())


if __name__ == "__main__":
    sys.exit(main())
