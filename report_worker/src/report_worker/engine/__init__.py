"""Report engine, laid out like CSRD_Reporting_System_Website's apps/engine:

- report_engine.py  the report itself (analysis + PDF generation)
- jpkg.py           helpers: section workbook, charts, satellite maps
- demo.py           synthetic climate data (CLIMATE_DATA_MOCK)
- assets/           HTML templates, styles, images, section workbook

GENERATORS maps the API's report_type to its generator.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from report_worker.engine import report_engine


@dataclass(frozen=True)
class ReportGenerator:
    required_variables: Callable[[dict], list[str]]
    generate: Callable


GENERATORS: dict[str, ReportGenerator] = {
    "physical_risk_report": ReportGenerator(
        required_variables=report_engine.required_variables,
        generate=report_engine.generate,
    ),
}
