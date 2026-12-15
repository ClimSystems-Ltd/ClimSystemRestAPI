"""Demo mode: synthetic /api/v3/app and /api/v3/index responses (CLIMATE_DATA_MOCK).

Ported from CSRD_Reporting_System_Website (apps/engine/demo.py). The responses
have the same shape as the ClimateHub v3 API's (as the worker reads them),
but every number is made up. Nothing here calls the network.
"""

import zlib

import numpy as np
import xarray as xr

SSPS = [119, 126, 245, 370, 585]
PTHS = [5, 50, 95]
YEARS = [2005, 2030, 2050, 2070, 2090]
ARIS = [100, 500]
HRS = [24]
DEPTHS = [0]
MONTHS = list(range(1, 13))

VARIABLES = sorted({
    'Air_Heatwave_Days', 'Cold_Spell_Duration_Index', 'Cooling_Degree_Days', 'Extreme_Precipitation',
    'Extreme_Water_Level', 'Extreme_Wind_Speed', 'Forest_Fire_Danger_Index', 'Frost_Days',
    'Heating_Degree_Days', 'KBDI_Fire_Risk', 'Landslide', 'Marine_Heatwave_Days',
    'Maximum_Temperature_Days_Higher_25degC', 'Maximum_Temperature_Days_Higher_30degC',
    'Maximum_Temperature_Days_Higher_35degC', 'Maximum_Temperature_Days_Higher_40degC',
    'Mean_Sea_Level_Rise', 'Monthly_Maximum_Temperature', 'Monthly_Mean_Precipitation',
    'Monthly_Mean_Runoff', 'Monthly_Mean_Snowfall', 'Monthly_Mean_Temperature',
    'Monthly_Minimum_Temperature', 'Monthly_Relative_Humidity', 'Monthly_Sea_Surface_Temperature',
    'Monthly_Sea_Water_Temperature', 'Monthly_Sea_Water_pH', 'Monthly_Wind_Speed',
    'SPEI_Drought_Probability_24mon', 'SPEI_Drought_Probability_3mon', 'Warm_Spell_Duration_Index',
    'Water_Stress_Category', 'Rainfall_Flood_Depth',
})

# Variables that have return-period (ari) and duration (hrs) dimensions.
EXTREME_VNS = {'Extreme_Precipitation', 'Extreme_Wind_Speed', 'Extreme_Water_Level', 'Rainfall_Flood_Depth'}


def _profile(vn):
    """(units, change_units, low, high, trend per century) for a variable name."""
    if 'pH' in vn:
        return 'pH', 'pH', 7.9, 8.1, -0.3
    if 'Temperature' in vn and vn.startswith('Monthly'):
        return 'degC', 'degC', 5, 30, 3.0
    if 'Humidity' in vn:
        return '%', '%', 55, 85, -0.05
    if 'Precipitation' in vn or 'Runoff' in vn or 'Snowfall' in vn:
        return 'mm', '%', 20, 200, 0.12
    if 'Wind' in vn:
        return 'km/h', '%', 15, 120, 0.05
    if 'Sea_Level' in vn or 'Water_Level' in vn or 'Flood_Depth' in vn:
        return 'm', 'm', 0.1, 2.5, 0.6
    if 'Probability' in vn:
        return '%', '%', 5, 40, 0.4
    if 'Degree_Days' in vn:
        return 'degC-days', '%', 200, 2500, 0.25
    if 'Days' in vn or 'Duration' in vn:
        return 'days', '%', 2, 60, 0.6
    return 'index', '%', 1, 10, 0.2


def _rng(params):
    seed = zlib.crc32(repr((params.get('lat'), params.get('lon'))).encode())
    return np.random.default_rng(seed)


def global_info():
    """Response of /api/v3/global/: the values each request option can take."""
    return {
        'ssp': SSPS, 'pth': PTHS, 'ari': ARIS, 'hrs': HRS, 'depth': DEPTHS,
        'month': MONTHS, 'year': YEARS, 'variable': VARIABLES,
    }


def _years(params):
    years = sorted({int(y) for y in params.get('year') or YEARS})
    return years if 2005 in years else [2005] + years


def _variable(vn, params, rng, coords):
    units, change_units, lo, hi, trend = _profile(vn)
    monthly = vn.startswith('Monthly')
    dims = ['point', 'ssp', 'pth'] + (['ari', 'hrs'] if vn in EXTREME_VNS else []) + (['month'] if monthly else []) + ['year']
    shape = [len(coords[d]) for d in dims]

    base = rng.uniform(lo, (lo + hi) / 2, shape[:1] + [1] * (len(dims) - 1))
    if monthly:
        season = np.cos((np.array(coords['month']) - 1) / 12 * 2 * np.pi)
        base = base * (1 + 0.3 * season.reshape([-1 if d == 'month' else 1 for d in dims]))
    if 'ari' in dims:
        base = base * (1 + 0.25 * np.log10(np.array(coords['ari']) / 100) ).reshape([-1 if d == 'ari' else 1 for d in dims])

    years = np.array(coords['year'])
    ssp_strength = (np.array(coords['ssp']) / 585)
    growth = (years - 2005) / 100
    shape_year = [-1 if d == 'year' else 1 for d in dims]
    shape_ssp = [-1 if d == 'ssp' else 1 for d in dims]
    if change_units == units and units in ('degC', 'm', 'pH'):
        future = base + trend * growth.reshape(shape_year) * (0.4 + ssp_strength.reshape(shape_ssp))
    else:
        future = base * (1 + trend * growth.reshape(shape_year) * (0.4 + ssp_strength.reshape(shape_ssp)))

    spread = {5: -0.12, 50: 0.0, 95: 0.12}
    pth = np.array([spread[p] for p in coords['pth']]).reshape([-1 if d == 'pth' else 1 for d in dims])
    noise = rng.normal(0, 0.02, shape)
    values = future * (1 + pth * (years > 2005).reshape(shape_year) + noise * (years > 2005).reshape(shape_year))
    values = np.broadcast_to(values, shape).copy()

    data = xr.DataArray(values, coords={d: coords[d] for d in dims}, dims=dims, attrs={'units': units})
    baseline = data.sel(year=2005)
    if change_units == units:
        change = data - baseline
    else:
        change = (data / baseline - 1) * 100
    change.attrs['units'] = change_units

    # Annual risk score 1..10, rising with the change.
    annual = change.mean([d for d in ('month', 'ari', 'hrs') if d in change.dims])
    score = np.clip(np.round(3 + annual / (abs(annual).max() + 1e-9) * 6), 1, 10)
    score = score.transpose('point', 'ssp', 'pth', 'year')
    score.attrs['units'] = '1-10'
    return data.round(2), score, change.round(2)


def _information(rng):
    elevation = int(rng.integers(5, 400))
    return {
        'Elevation': {'m': elevation},
        'KG_Climate_Classification': {'Cfb': {'metric': ['Cfb', 'Temperate oceanic climate', 'No dry season, warm summer']}},
        'Earthquake_Intensity': {'4': ['Intensity V: Moderate', 'Felt by nearly everyone; some dishes and windows broken.']},
        'Cyclone_Intensity': {'0': ['Cyclone intensity: I', 'Maximum sustained wind 119-153 km/h.']},
        'Cyclone_Frequency': {'0': ['Cyclone frequency', 'Less than 1 event per 10 years']},
        'Tsunami': {'0': 2, '1': 1.2},
        'Tsunami_Maximum_Inundation_Height': {'0': ['Tsunami hazard: Low', 'Maximum inundation height: 1.2 m']},
        'Distance_Coast': {'km': round(float(rng.uniform(0.2, 30)), 2)},
    }


def app_response(params, index_list=None):
    """Response of /api/v3/app/ plus the per-point /api/v3/index/ information."""
    rng = _rng(params)
    n = len(params.get('lat') or [])
    variables = [v for v in (params.get('variable') or VARIABLES) if v in VARIABLES] or VARIABLES[:5]
    coords = {
        'point': list(range(n)),
        'ssp': sorted({int(s) for s in params.get('ssp') or [126, 245, 585]}),
        'pth': sorted({int(p) for p in params.get('pth') or PTHS} | {5, 50, 95}),
        'ari': ARIS, 'hrs': HRS, 'month': MONTHS, 'year': _years(params),
    }

    data, score, change = xr.Dataset(), xr.Dataset(), xr.Dataset()
    for vn in variables:
        data[vn], score[vn], change[vn] = _variable(vn, params, rng, coords)

    return {
        'data': data.to_dict(),
        'score': score.to_dict(),
        'change': change.to_dict(),
        'Point_Data_Source': {str(i): {vn: 'DEMO synthetic data' for vn in variables} for i in range(n)},
        'Request_Body': {**params, 'variable': variables},
        'Information': {i: _information(rng) for i in range(n)} if index_list else {},
    }


# ----------------------------------------------------------------------------
# Worker hook: an httpx transport that answers the worker's requests in-process
# ----------------------------------------------------------------------------

def index_response(latlng):
    """Response of /api/v3/index for one point ("lat,lon")."""
    rng = np.random.default_rng(zlib.crc32(str(latlng).encode()))
    return _information(rng)


def transport(data_path, index_path):
    """httpx transport serving data_path (POST) and index_path (GET) with synthetic data."""
    import json

    import httpx

    def handler(request):
        path = request.url.path
        if request.method == 'POST' and path == data_path:
            body = app_response(json.loads(request.content or b'{}'))
            return httpx.Response(200, content=json.dumps(body, default=str), headers={'Content-Type': 'application/json'})
        if request.method == 'GET' and index_path and path == index_path:
            return httpx.Response(200, json=index_response(request.url.params.get('latlng', '')))
        return httpx.Response(404, json={'detail': f'Mock climate API has no {request.method} {path}'})

    return httpx.MockTransport(handler)
