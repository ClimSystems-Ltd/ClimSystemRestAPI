"""Report types the API accepts, and how each one's request is validated.

A report type defines:
- ``site_properties``: a model for each site's ``properties`` dict,
- ``options``: a model for request-wide options (scenarios, years ...).

The worker has the matching generator for each key in ``REPORT_TYPES``. Adding a
report type means adding it here and in ``report_worker/src/report_worker/reports``.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Building types with their own text in the Physical Risk Report section workbook
# (report_worker/src/report_worker/templates/physical_risk/Physical_Risk_Report.xlsx).
# Excel limits sheet names to 31 characters, so the worker matches on the first 31.
PHYSICAL_RISK_BUILDING_TYPES: tuple[str, ...] = (
    "store",
    "commercial",
    "warehouse",
    "manufacture factory",
    "distribution center",
    "landfill",
    "biodiesel manufacturing facility",
    "fuel terminal",
    "research and development asset",
    "offices",
    "complex",
    "chemical manufacturing plant",
    "petroleum products storage facility",
    "residential",
    "township",
    "data centre",
    "shipyard",
    "golf courses & resorts",
    "town gas plant",
    "desalination plant",
    "power plant",
    "district heating and cooling system",
    "waste to energy plant",
    "resource recovery facility",
    "transfer station",
)

SUPPORTED_SSPS: tuple[int, ...] = (119, 126, 245, 370, 585)
SUPPORTED_YEARS: tuple[int, ...] = tuple(range(2005, 2101, 5))


class PhysicalRiskSiteProperties(BaseModel):
    model_config = ConfigDict(extra="forbid")

    building_type: str = Field(
        description="One of the building types in GET /reports/types.",
    )

    @field_validator("building_type")
    @classmethod
    def _known_building_type(cls, value: str) -> str:
        normalized = " ".join(value.split()).lower()
        if normalized not in PHYSICAL_RISK_BUILDING_TYPES:
            raise ValueError(
                "unknown building_type; use one of: "
                + ", ".join(PHYSICAL_RISK_BUILDING_TYPES)
            )
        return normalized


class ScenarioOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ssp: list[int] = Field(
        default_factory=lambda: [126, 245, 585], min_length=1, max_length=5
    )
    years: list[int] = Field(
        default_factory=lambda: [2005, 2030, 2050, 2070],
        min_length=2,
        max_length=5,
        description="The first year is the baseline.",
    )

    @field_validator("ssp")
    @classmethod
    def _known_ssp(cls, value: list[int]) -> list[int]:
        bad = [s for s in value if s not in SUPPORTED_SSPS]
        if bad:
            raise ValueError(f"unsupported ssp {bad}; use {list(SUPPORTED_SSPS)}")
        return sorted(set(value))

    @field_validator("years")
    @classmethod
    def _known_years(cls, value: list[int]) -> list[int]:
        bad = [y for y in value if y not in SUPPORTED_YEARS]
        if bad:
            raise ValueError(f"unsupported years {bad}; use 2005-2100 in steps of 5")
        return value

    @model_validator(mode="after")
    def _baseline_first(self) -> ScenarioOptions:
        if len(set(self.years)) != len(self.years):
            raise ValueError("years must not repeat")
        if self.years[0] != min(self.years):
            raise ValueError("the first year is the baseline and must be the earliest")
        return self


@dataclass(frozen=True)
class ReportTypeSpec:
    key: str
    title: str
    site_properties: type[BaseModel]
    options: type[BaseModel]
    description: str = ""


REPORT_TYPES: dict[str, ReportTypeSpec] = {
    "physical_risk_report": ReportTypeSpec(
        key="physical_risk_report",
        title="Physical Risk Report",
        site_properties=PhysicalRiskSiteProperties,
        options=ScenarioOptions,
        description="Climate-related physical risk report, one PDF per site.",
    ),
}


def get_report_type(key: str) -> ReportTypeSpec | None:
    return REPORT_TYPES.get(key.strip().lower())


def describe_report_types() -> list[dict]:
    out = []
    for spec in REPORT_TYPES.values():
        item = {
            "report_type": spec.key,
            "title": spec.title,
            "description": spec.description,
            "site_properties_schema": spec.site_properties.model_json_schema(),
            "options_schema": spec.options.model_json_schema(),
        }
        if spec.key == "physical_risk_report":
            item["building_types"] = list(PHYSICAL_RISK_BUILDING_TYPES)
        out.append(item)
    return out
