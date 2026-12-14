"""Report generators, keyed by the API's report_type."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from report_worker.reports.physical_risk import generator as physical_risk


@dataclass(frozen=True)
class ReportGenerator:
    required_variables: Callable[[dict], list[str]]
    generate: Callable


GENERATORS: dict[str, ReportGenerator] = {
    "physical_risk_report": ReportGenerator(
        required_variables=physical_risk.required_variables,
        generate=physical_risk.generate,
    ),
}
