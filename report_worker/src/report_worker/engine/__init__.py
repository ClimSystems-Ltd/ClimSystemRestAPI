"""Report engine, laid out like CSRD_Reporting_System_Website's apps/engine:

PDF:
- pdf_generator.py      the PDF reports (HTML templates + WeasyPrint)
- pdf_report_engine.py  the PDF report's analysis (numbers for each site)
- pdf_jpkg.py           helpers for the PDFs: section workbook, charts, satellite maps

Word:
- docx_generator.py     the Word reports (runs word/)
- word/                 the website's Report_engine.py + jpkg.py, copied as is

- demo.py               synthetic climate data (CLIMATE_DATA_MOCK)
- assets/               HTML templates, styles, images, section workbook, Word template

GENERATORS maps the API's report_type to its generator.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from report_worker.climate_data import ClimateData
from report_worker.config import WorkerSettings
from report_worker.engine import docx_generator, pdf_generator, pdf_report_engine

logger = logging.getLogger(__name__)


def generate_physical_risk_report(
    job: dict,
    climate: ClimateData,
    out_dir: Path,
    settings: WorkerSettings,
    on_site_done: Callable[[int], None] | None = None,
) -> list[Path]:
    """The PDFs, then (REPORT_WORD) the Word files: everything for reports.zip."""
    files = pdf_generator.generate(job, climate, out_dir, settings, on_site_done)
    if settings.report_word:
        docx = docx_generator.generate(job, climate, out_dir.parent / "word")
        logger.info("Word reports: %d files", len(docx))
        files.extend(docx)
    return files


@dataclass(frozen=True)
class ReportGenerator:
    required_variables: Callable[[dict], list[str]]
    generate: Callable


GENERATORS: dict[str, ReportGenerator] = {
    "physical_risk_report": ReportGenerator(
        required_variables=pdf_report_engine.required_variables,
        generate=generate_physical_risk_report,
    ),
}
