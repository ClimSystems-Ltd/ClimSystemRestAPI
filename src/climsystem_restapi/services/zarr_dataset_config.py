from __future__ import annotations

PROCESSOR_CLASS_MAP = {
    "Mean_Sea_Level_Rise": "SeaLevelRiseProcessor",
    "Extreme_Water_Level": "ExtremeWaterLevelProcessor",
    "FireRiskVegetationCoverage": "FireRiskVegetationCoverageProcessor",
}

VARIABLE_PIPELINE_CONFIG = {
    "Snowfall_Cat": {
        "applies_to": ["year"],
        "required_keys": ["year"],
        "steps": [
            {"type": "select", "output": "baseline", "apply_define_baseline": True},
            {"type": "anomaly", "source": "file", "glob_pattern": "Anomalys*%s*", "data_var": "anomaly", "output": "delta"},
            {"type": "future", "mode": "add", "clip": [0, 100], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Mean_Snowfall": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "anomaly", "output": "delta"},
            {"type": "future", "mode": "add", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Mean_Runoff": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "change", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Mean_Precipitation": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Relative_Humidity": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Solar_Radiation": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Wind_Speed": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Snow_Depth": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Mean_Temperature": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "add", "clip": None, "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Maximum_Temperature": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "add", "clip": None, "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Minimum_Temperature": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "add", "clip": None, "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Soil_Moisture": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Soil_Temperature": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "add", "clip": None, "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Sea_Surface_Temperature": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "SST", "output": "delta"},
            {"type": "future", "mode": "add", "clip": None, "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Sea_Water_Temperature": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "SWT", "output": "delta"},
            {"type": "future", "mode": "add", "clip": None, "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Sea_Water_Salinity": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "SWS", "output": "delta"},
            {"type": "future", "mode": "add", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Sea_Water_pH": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "SWP", "output": "delta"},
            {"type": "future", "mode": "add", "clip": [0, 14], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Monthly_Marine_Net_Primary_Production": {
        "applies_to": ["month"],
        "required_keys": ["pth", "month", "ssp"],
        "expand_pth": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "NPP", "output": "delta"},
            {"type": "future", "mode": "add", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Wind_Power_Density": {
        "applies_to": ["year"],
        "required_keys": ["pth", "ari", "ssp"],
        "expand_pth": True,
        "apply_define_baseline": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "change", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Extreme_Wind_Speed": {
        "applies_to": ["year"],
        "required_keys": ["pth", "ari", "ssp"],
        "expand_pth": True,
        "apply_define_baseline": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "change", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Land_Extreme_Wind_Speed": {
        "applies_to": ["year"],
        "required_keys": ["pth", "ari", "ssp"],
        "expand_pth": True,
        "apply_define_baseline": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "change", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Marine_Extreme_Wind_Speed": {
        "applies_to": ["year"],
        "required_keys": ["pth", "ari", "ssp"],
        "expand_pth": True,
        "apply_define_baseline": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "change", "output": "delta"},
            {"type": "future", "mode": "multiply", "clip": [0, None], "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Extreme_Maximum_Temperature": {
        "applies_to": ["year"],
        "required_keys": ["ari"],
        "expand_pth": False,
        "apply_define_baseline": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "add", "clip": None, "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Riverine_Flood_Depth": {
        "applies_to": ["year"],
        "required_keys": ["ari"],
        "expand_pth": False,
        "apply_define_baseline": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "add", "clip": None, "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Extreme_Precipitation": {
        "applies_to": ["year"],
        "required_keys": ["ari"],
        "expand_pth": False,
        "apply_define_baseline": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "add", "clip": None, "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Probable_Maximum_Precipitation": {
        "applies_to": ["year"],
        "required_keys": ["ari"],
        "expand_pth": False,
        "apply_define_baseline": True,
        "steps": [
            {"type": "baseline", "output": "baseline"},
            {"type": "pattern", "curve": "GMT", "output": "delta"},
            {"type": "future", "mode": "add", "clip": None, "baseline": "baseline", "delta": "delta", "output": "future"},
        ],
    },
    "Mean_Sea_Level_Rise": {
        "applies_to": ["year"],
        "required_keys": ["pth", "ssp"],
        "steps": [{"type": "special", "processor": "Mean_Sea_Level_Rise"}],
    },
    "Extreme_Water_Level": {
        "applies_to": ["year"],
        "required_keys": ["pth", "ari", "ssp"],
        "steps": [{"type": "special", "processor": "Extreme_Water_Level"}],
    },
    "KBDI_Fire_Risk": {
        "applies_to": ["year"],
        "steps": [
            {"type": "select", "output": "baseline"},
            {
                "type": "transform",
                "processor": "FireRiskVegetationCoverage",
                "input": "baseline",
                "output": "future",
                "landcover_dir": "Global_GLC_FCS30_2020",
                "min_landcover": 10,
                "max_landcover": 180,
                "offset": 0.0015,
            },
        ],
    },
    "FFDI_Fire_Risk": {
        "applies_to": ["year"],
        "steps": [
            {"type": "select", "output": "baseline"},
            {
                "type": "transform",
                "processor": "FireRiskVegetationCoverage",
                "input": "baseline",
                "output": "future",
                "landcover_dir": "Global_GLC_FCS30_2020",
                "min_landcover": 10,
                "max_landcover": 180,
                "offset": 0.0015,
            },
        ],
    },
    "Forest_Fire_Danger_Index": {
        "applies_to": ["year"],
        "steps": [
            {"type": "select", "output": "baseline"},
            {
                "type": "transform",
                "processor": "FireRiskVegetationCoverage",
                "input": "baseline",
                "output": "future",
                "landcover_dir": "Global_GLC_FCS30_2020",
                "min_landcover": 10,
                "max_landcover": 180,
                "offset": 0.0015,
            },
        ],
    },
}