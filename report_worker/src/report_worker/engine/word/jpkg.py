"""Local replacement for the remote ``Jpkg`` library.

The original app downloaded this library from ``/lib/Jpkg`` on an internal
server and ran it with ``exec()``. That endpoint no longer exists, so every
helper the app and the report engine use is reimplemented here from how the
code calls it.

Copied from CSRD_Reporting_System_Website apps/engine/jpkg.py. Worker change:
templates are also looked for in the worker's engine/assets folder.
"""

import datetime
import functools
import os
import re
from io import BytesIO

import numpy as np
import pandas as pd
import requests
import xarray as xr

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor, Emu
from scipy import spatial

_module_exist_ = True

# ----------------------------------------------------------------------------------------
# Constants used by the report engine
# ----------------------------------------------------------------------------------------

# Filled in by the report engine with the units of each variable it reads.
units = {}
change_units = {}


class _SSPNames(dict):
    """Maps an SSP code such as 245 to its label '2-4.5'."""
    def __missing__(self, key):
        s = str(int(key))
        return f'{s[0]}-{s[1]}.{s[2:]}' if len(s) >= 3 else s


ISO_name = _SSPNames()

season_to_month = {
    'DJF': ['Dec', 'Jan', 'Feb'],
    'MAM': ['Mar', 'Apr', 'May'],
    'JJA': ['Jun', 'Jul', 'Aug'],
    'SON': ['Sep', 'Oct', 'Nov'],
}

# Monthly variables whose annual / seasonal value is a sum rather than a mean.
accumulate_vns = [
    'Monthly Mean Precipitation',
    'Monthly Mean Snowfall',
    'Monthly Mean Runoff',
]

# Variables whose change is reported as a difference rather than a percentage.
anomaly_vns = [
    'Monthly Mean Temperature',
    'Monthly Maximum Temperature',
    'Monthly Minimum Temperature',
    'Monthly Sea Water Temperature',
    'Monthly Sea Surface Temperature',
    'Monthly Soil Temperature',
    'Monthly Sea Water pH',
    'Monthly Relative Humidity',
    'Monthly Soil Moisture',
]

# Categories to sum for categorical variables; others sum every category.
cat_calculate = {}

vn_abbr = {
    'Maximum Temperature Days Higher 30degC': 'Days Tmax > 30°C',
    'Maximum Temperature Days Higher 35degC': 'Days Tmax > 35°C',
    'Maximum Temperature Days Higher 40degC': 'Days Tmax > 40°C',
    'SPEI Drought Probability 3mon': 'SPEI-3 Drought Probability',
    'SPEI Drought Probability 24mon': 'SPEI-24 Drought Probability',
}

box_colors = {}

font = 'Arial'
table_fontsize = Pt(8)
rowheight = Pt(14)
cell_alignment = 'center'
table_color = '#1F4E79'
table_header_fontcolor = '#FFFFFF'
score_table_color = '#385723'
score_table_header_fontcolor = '#FFFFFF'
# Low to high risk, used to shade score cells 1..10.
row_heat_colors = [
    '#1A9850', '#66BD63', '#A6D96A', '#D9EF8B', '#FFFFBF',
    '#FEE08B', '#FDAE61', '#F46D43', '#D73027', '#A50026',
]

# Characters removed from addresses typed or uploaded by users.
translationTable = str.maketrans({c: ' ' for c in '\t\r\n"\'`'})
# Characters not allowed in file names.
fileNameTranslationTable = str.maketrans({c: '_' for c in '<>:"/\\|?*\t\r\n'})


# ----------------------------------------------------------------------------------------
# Paths
# ----------------------------------------------------------------------------------------

class Path(str):
    """A path string that can be rewritten for the local operating system."""

    def format(self, drives_mapping=None):
        out = str(self)
        if drives_mapping:
            for src, dst in drives_mapping.items():
                if src == '/':
                    continue
                out = out.replace(src, dst)
            return out.replace('/', '\\')
        return out.replace('/', os.sep).replace('\\', os.sep)


# ----------------------------------------------------------------------------------------
# Geometry
# ----------------------------------------------------------------------------------------

_EARTH_RADIUS_KM = 6371.0088


def _to_xyz(latlng):
    latlng = np.radians(np.asarray(latlng, dtype=float).reshape(-1, 2))
    lat, lng = latlng[:, 0], latlng[:, 1]
    return np.column_stack([np.cos(lat) * np.cos(lng), np.cos(lat) * np.sin(lng), np.sin(lat)])


def _haversine_km(p, q):
    p, q = np.radians(np.asarray(p, dtype=float)), np.radians(np.asarray(q, dtype=float))
    dlat, dlng = q[..., 0] - p[..., 0], q[..., 1] - p[..., 1]
    a = np.sin(dlat / 2) ** 2 + np.cos(p[..., 0]) * np.cos(q[..., 0]) * np.sin(dlng / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))


def get_nearest_distance(coords, latlng, k=1):
    """Nearest of ``coords`` (N x 2, lat/lng) to the first point of ``latlng``.

    With k=1 returns a scalar distance and one (lat, lng) pair; with k>1 returns
    lists of the k nearest, closest first.
    """
    coords = np.asarray(coords, dtype=float).reshape(-1, 2)
    query = np.asarray(latlng, dtype=float).reshape(-1, 2)[0]
    k = min(k, len(coords))
    _, idx = spatial.cKDTree(_to_xyz(coords)).query(_to_xyz(query)[0], k=k)
    idx = np.atleast_1d(idx)
    km = _haversine_km(query, coords[idx])
    nearest = coords[idx]
    if k == 1:
        return {'kilometre': float(km[0]), 'nearestCoords(lat,lng)': tuple(nearest[0].tolist())}
    return {'kilometre': km.tolist(), 'nearestCoords(lat,lng)': [tuple(c) for c in nearest.tolist()]}


def shape2coords(shp_path):
    """All vertices of a line/polygon shapefile as an N x 2 (lat, lng) array."""
    import geopandas as gpd
    from shapely import get_coordinates
    gdf = gpd.read_file(shp_path)
    xy = get_coordinates(gdf.geometry.values)
    return xy[:, ::-1].copy()


def get_country_continent(lat, lng, shp=None):
    import geopandas as gpd
    if shp is None:
        shp = gpd.read_file(f'CRA_Parameter{os.sep}countries.dbf')
    within = shp.geometry.contains(gpd.points_from_xy([lng], [lat])[0])
    return shp.loc[within, ['COUNTRY', 'CONTINENT']].values.tolist()


# ----------------------------------------------------------------------------------------
# Geocoding (OpenStreetMap Nominatim)
# ----------------------------------------------------------------------------------------

_NOMINATIM = 'https://nominatim.openstreetmap.org'
_HEADERS = {'User-Agent': 'csrd-reporting-system/1.0'}


def _nominatim(path, params):
    try:
        r = requests.get(f'{_NOMINATIM}/{path}', params={**params, 'format': 'jsonv2'}, headers=_HEADERS, timeout=15)
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


def get_locations(address, limit=5):
    """Up to ``limit`` matching place names for an address, or None."""
    res = _nominatim('search', {'q': address, 'limit': limit})
    names = [i['display_name'] for i in res] if res else []
    return names or None


def get_coords(address):
    """(lat, lng) of an address, or None."""
    res = _nominatim('search', {'q': address, 'limit': 1})
    return (float(res[0]['lat']), float(res[0]['lon'])) if res else None


def get_address(lat, lng):
    """[place name] for a coordinate, or None."""
    res = _nominatim('reverse', {'lat': lat, 'lon': lng})
    return [res['display_name']] if res and 'display_name' in res else None


# ----------------------------------------------------------------------------------------
# Rasters
# ----------------------------------------------------------------------------------------

def raster2xr(fn):
    """Read an ESRI ASCII grid into a DataArray with lat/lon coordinates."""
    header = {}
    with open(fn) as f:
        for _ in range(6):
            pos = f.tell()
            parts = f.readline().split()
            if len(parts) != 2 or parts[0][0].isdigit() or parts[0][0] == '-':
                f.seek(pos)
                break
            header[parts[0].lower()] = float(parts[1])
        values = np.loadtxt(f)
    ncols, nrows, cell = int(header['ncols']), int(header['nrows']), header['cellsize']
    x0 = header.get('xllcenter', header.get('xllcorner', 0) + cell / 2)
    y0 = header.get('yllcenter', header.get('yllcorner', 0) + cell / 2)
    nodata = header.get('nodata_value')
    if nodata is not None:
        values = np.where(values == nodata, np.nan, values)
    lat = y0 + cell * np.arange(nrows)[::-1]
    lon = x0 + cell * np.arange(ncols)
    return xr.DataArray(values, coords={'lat': lat, 'lon': lon}, dims=('lat', 'lon'))


def nc2xr(da, nodata=-9999.):
    """2-D grid (north up) and ESRI ASCII header from a lat/lon DataArray."""
    da = da.squeeze(drop=True)
    if da.lat[0] < da.lat[-1]:
        da = da.isel(lat=slice(None, None, -1))
    if da.lon[0] > da.lon[-1]:
        da = da.isel(lon=slice(None, None, -1))
    values = np.where(np.isnan(da.values), nodata, da.values)
    cell = float(abs(da.lon[1] - da.lon[0]))
    header = {
        'ncols': da.sizes['lon'],
        'nrows': da.sizes['lat'],
        'xllcorner': float(da.lon.min()) - cell / 2,
        'yllcorner': float(da.lat.min()) - cell / 2,
        'cellsize': cell,
        'NODATA_value': nodata,
    }
    return values, header


def savetxt(fobj, values, header, digits=2, silent=False):
    """Write a grid from nc2xr as an ESRI ASCII file (path or binary buffer)."""
    lines = [f'{k} {v}' for k, v in header.items()]
    body = '\n'.join(' '.join(f'{v:.{digits}f}' for v in row) for row in values)
    data = ('\n'.join(lines) + '\n' + body + '\n').encode()
    if isinstance(fobj, (str, os.PathLike)):
        with open(fobj, 'wb') as f:
            f.write(data)
    else:
        fobj.write(data)
    if not silent:
        print('saved ASCII grid')


def savetif(grid, fobj, digits=2, silent=False):
    """Write a grid from nc2xr as a GeoTIFF. Needs the optional rasterio package."""
    try:
        import rasterio
        from rasterio.transform import from_origin
    except ImportError as e:
        raise ImportError('GeoTIFF export needs rasterio: uv pip install rasterio') from e
    values, header = grid
    values = np.round(values, digits)
    top = header['yllcorner'] + header['nrows'] * header['cellsize']
    transform = from_origin(header['xllcorner'], top, header['cellsize'], header['cellsize'])
    with rasterio.MemoryFile() as mem:
        with mem.open(driver='GTiff', height=values.shape[0], width=values.shape[1], count=1,
                      dtype=values.dtype, crs='EPSG:4326', transform=transform,
                      nodata=header['NODATA_value']) as dst:
            dst.write(values, 1)
        fobj.write(mem.read())
    if not silent:
        print('saved GeoTIFF')


def get_xarray_from_AUS_GFPlain_tif_tile(lat, lon, path=None, **kwargs):
    """Flood zone tiles come from internal flood data that is not available here."""
    return None


# ----------------------------------------------------------------------------------------
# Metadata and Excel
# ----------------------------------------------------------------------------------------

def export_Metadata_from_data_source(data_ds, pds_df, meta_dict=None):
    """One row per variable: its attributes plus the data sources the API used."""
    meta_dict = meta_dict or {}
    rows = []
    for vn in data_ds.data_vars:
        attrs = data_ds[vn].attrs
        row = {'Indicator': vn}
        for key, default in meta_dict.items():
            row[key] = attrs.get(key, default)
        if 'Indicator' in pds_df.columns and 'Data Source' in pds_df.columns:
            sources = pds_df.loc[pds_df['Indicator'] == vn, 'Data Source'].dropna().astype(str).unique()
            row['Data Source'] = '; '.join(sources)
        rows.append(row)
    return pd.DataFrame(rows)


def add_img_excel(writer, sheet_name, img_filename, cell=None, scale=0.5):
    """Insert an image below the data on a sheet, if the image file exists."""
    if os.path.exists(img_filename):
        sheet = writer.sheets[sheet_name]
        sheet.insert_image(cell or 'D1', img_filename, {'x_scale': scale, 'y_scale': scale})
    return writer


def auto_set_excel(df, sheet_name, writer, max_width=60):
    """Fit column widths to their content and freeze the header row."""
    sheet = writer.sheets[sheet_name]
    for i, col in enumerate(df.columns):
        lengths = df[col].astype(str).str.len()
        width = max(len(str(col)), int(lengths.max()) if len(lengths) else 0) + 2
        sheet.set_column(i, i, min(width, max_width))
    sheet.freeze_panes(1, 0)
    return writer


# ----------------------------------------------------------------------------------------
# Maps
# ----------------------------------------------------------------------------------------

def load_map(width=None, height=None):
    import leafmap.foliumap as leafmap

    class Map(leafmap.Map):
        # leafmap reads its temporary HTML back with the system encoding, which
        # fails on Windows when an address has non-ASCII characters.
        def to_html(self, outfile=None, **kwargs):
            if outfile is not None:
                return super().to_html(outfile, **kwargs)
            if self.options['layersControl']:
                self.add_layer_control()
            return self.get_root().render()

    return Map(draw_control=False, measure_control=False)


def _tile_source(style):
    import cartopy.io.img_tiles as cimgt

    class EsriImagery(cimgt.GoogleWTS):
        def _image_url(self, tile):
            x, y, z = tile
            return f'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'

    style = (style or '').lower()
    if style == 'satellite':
        return EsriImagery()
    return cimgt.OSM()


def add_geomap_to_doc_2(data, shape_feature=None, x='lon', y='lat', vmin=None, vmax=None, level=11,
                        length=1., alpha=0.6, col='time', col_wrap=1, cols=1, figx=5, markersize=50,
                        width=None, offset=0.1, cmap=None, bbox=None, style='satellite', **kwargs):
    """Render a map image (PNG in a BytesIO).

    ``data`` is either a list of (lat, lng) points, drawn as markers, or a
    DataArray with lat/lon (and an optional ``col`` dimension) drawn as an
    overlay. Background tiles are fetched from the web; without a connection
    the map is drawn without them.
    """
    import cartopy.crs as ccrs

    if isinstance(data, xr.DataArray):
        da = data.isel({col: 0}) if col in data.dims else data
        lats, lons = da[y].values, da[x].values
        extent = [lons.min() - offset, lons.max() + offset, lats.min() - offset, lats.max() + offset]
        points = []
    else:
        points = np.asarray(data, dtype=float).reshape(-1, 2)
        da = None
        extent = [points[:, 1].min() - offset, points[:, 1].max() + offset,
                  points[:, 0].min() - offset, points[:, 0].max() + offset]
    if bbox is not None:
        extent = list(bbox)

    tiles = _tile_source(style)
    fig = plt.figure(figsize=(figx, figx * 0.7))
    ax = fig.add_subplot(1, 1, 1, projection=tiles.crs)
    ax.set_extent(extent, crs=ccrs.PlateCarree())
    try:
        ax.add_image(tiles, int(level))
    except Exception:
        ax.set_facecolor('#E8EEF2')

    if da is not None:
        ax.pcolormesh(da[x], da[y], da.values, transform=ccrs.PlateCarree(), cmap=cmap,
                      alpha=alpha, vmin=vmin, vmax=vmax, shading='auto')
    if len(points) and markersize:
        ax.scatter(points[:, 1], points[:, 0], s=markersize, c='red', edgecolors='white',
                   linewidths=1, transform=ccrs.PlateCarree(), zorder=5)

    buf = BytesIO()
    fig.savefig(buf, format='png', dpi=150, bbox_inches='tight', pad_inches=0)
    plt.close(fig)
    buf.seek(0)
    return buf


# ----------------------------------------------------------------------------------------
# Report value formatting
# ----------------------------------------------------------------------------------------

def _baseline_label(v, baseline='2005'):
    return 'Baseline' if str(v) == baseline else str(v)


def convert2str_index_columns_baseline(df, baseline='2005'):
    """Index and column labels as strings, with the baseline year renamed 'Baseline'."""
    df = df.copy()
    for axis in ('index', 'columns'):
        labels = getattr(df, axis)
        if isinstance(labels, pd.MultiIndex):
            new = labels.set_levels([[_baseline_label(v, baseline) for v in lv] for lv in labels.levels])
        else:
            new = pd.Index([_baseline_label(v, baseline) for v in labels], name=labels.name)
        setattr(df, axis, new)
    return df


def score_format(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return str(x)
    if np.isnan(x):
        return '0'
    return f'{x:.0f}' if float(x).is_integer() else f'{x:.1f}'


_NUM = re.compile(r'-?\d+(?:\.\d+)?')


def dropDuplicates_floatString(s):
    """'1.20 (1.20, 1.20)' -> '1.20': collapse a value whose range is a single number."""
    s = str(s)
    nums = _NUM.findall(s)
    if nums and len(set(float(n) for n in nums)) == 1:
        return nums[0]
    return s


# ----------------------------------------------------------------------------------------
# Word documents
# ----------------------------------------------------------------------------------------

def _token(name):
    return f'%({name})s'


def _iter_paragraphs(doc):
    yield from doc.paragraphs
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                yield from cell.paragraphs


def _find_runs(doc, placeholder):
    token = _token(placeholder)
    found = []
    for p in _iter_paragraphs(doc):
        for run in p.runs:
            if run.text == token:
                found.append((p, run))
    return found


def _rgb(color):
    color = str(color).lstrip('#')
    return RGBColor.from_string(color.upper())


def _shade(cell, color):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), str(color).lstrip('#'))
    tc_pr.append(shd)


_ALIGN = {
    'left': WD_ALIGN_PARAGRAPH.LEFT,
    'center': WD_ALIGN_PARAGRAPH.CENTER,
    'right': WD_ALIGN_PARAGRAPH.RIGHT,
}


def _style_run(run, size=None, bold=None, italic=None, font=None, color=None):
    if size is not None:
        run.font.size = size
    if bold is not None:
        run.font.bold = bold
    if italic is not None:
        run.font.italic = italic
    if font:
        run.font.name = font
    if color:
        run.font.color.rgb = _rgb(color)


def add_text_to_doc(text, doc, placeholder=None, size=None, bold=None, font=None, alignment=None,
                    color=None, italic=None):
    """Replace a placeholder with text, or append a paragraph if no placeholder is given."""
    text = str(text).replace('\r\n', '\n')
    if placeholder is None:
        run = doc.add_paragraph().add_run(text)
        _style_run(run, size, bold, italic, font, color)
        return doc
    token = _token(placeholder)
    for p in _iter_paragraphs(doc):
        if token not in p.text:
            continue
        runs = [r for r in p.runs if token in r.text]
        if not runs:  # token split across runs: merge the paragraph's text into its first run
            merged = p.text
            for r in p.runs[1:]:
                r.text = ''
            p.runs[0].text = merged
            runs = [p.runs[0]]
        for run in runs:
            whole = run.text == token
            run.text = run.text.replace(token, text)
            if whole:  # restyle only runs that held nothing but the placeholder
                _style_run(run, size, bold, italic, font, color)
        if alignment in _ALIGN and p.text == text:
            p.alignment = _ALIGN[alignment]
    return doc


def _leading_int(value):
    m = _NUM.match(str(value).strip())
    if not m:
        return None
    v = float(m.group())
    return int(v) if v.is_integer() else None


def add_table_to_doc(df, doc, placeholder=None, font=None, fontsize=None, rowheight=None,
                     cell_alignment='center', color=None, row0_fontcolor=None, col0_fontcolor=None,
                     row_heat_colors=None):
    """Write a DataFrame (header + rows, index ignored) as a Word table.

    The table replaces the placeholder's paragraph, or is appended to the end of
    the document if no placeholder is given. Score cells (a leading integer
    1..len(row_heat_colors)) are shaded with the heat colours.
    """
    df = df.reset_index(drop=True)
    targets = [None] if placeholder is None else [p for p, _ in _find_runs(doc, placeholder)]

    for p in targets:
        table = doc.add_table(rows=len(df) + 1, cols=len(df.columns))
        table.style = 'Table Grid'
        table.alignment = WD_TABLE_ALIGNMENT.CENTER

        rows = [[str(c) for c in df.columns]] + df.astype(str).values.tolist()
        for i, values in enumerate(rows):
            row = table.rows[i]
            if rowheight is not None:
                row.height = rowheight
            for j, value in enumerate(values):
                cell = row.cells[j]
                cell.text = '' if value in ('nan', 'None') else value
                para = cell.paragraphs[0]
                para.alignment = _ALIGN.get('left' if j == 0 else cell_alignment, WD_ALIGN_PARAGRAPH.CENTER)
                for run in para.runs:
                    _style_run(run, size=fontsize, font=font, bold=(i == 0) or None)
                    if i == 0 and row0_fontcolor:
                        run.font.color.rgb = _rgb(row0_fontcolor)
                if i == 0 and color:
                    _shade(cell, color)
                elif i > 0 and row_heat_colors and j > 0:
                    level = _leading_int(value)
                    if level is not None and 1 <= level <= len(row_heat_colors):
                        _shade(cell, row_heat_colors[level - 1])

        if p is not None:
            p._p.addnext(table._tbl)
            p._p.getparent().remove(p._p)
    return doc


def _insert_figure(fig, doc, placeholder, width):
    buf = BytesIO()
    fig.savefig(buf, format='png', dpi=200)
    plt.close(fig)
    for _, run in _find_runs(doc, placeholder):
        buf.seek(0)
        run.text = ''
        run.add_picture(buf, width=Emu(int(width)) if width else None)
    return doc


def _colors_for(columns, cmaps):
    cmaps = list(cmaps or [])
    extra = 1 if 'Baseline' in columns and len(cmaps) < len(columns) else 0
    colors = (['#9E9E9E'] if extra else []) + cmaps
    while len(colors) < len(columns):
        colors.append(plt.cm.tab10(len(colors) % 10))
    return colors[:len(columns)]


def _legend_below(ax, ncol, fontsize):
    ax.legend(loc='upper center', bbox_to_anchor=(0.5, -0.3), ncol=max(ncol, 1), fontsize=fontsize - 2,
              frameon=False, handlelength=1.2, columnspacing=1)


def add_errorbar_to_doc(bars_DataFrame, yerr, doc_object, placeholder, title='', xlabel='', ylabel='',
                        xticks=None, xgridstyle='', ygridstyle='--', cmaps=None, figsize=(5, 2.8),
                        fontsize=10, title_fontsize=12, bar_width=.8, width=None, left=.1, right=.95,
                        ymax=None, ymin=None, xrot=0, yrot=0, **kwargs):
    """Grouped bar chart (median) with 5th-95th percentile error bars."""
    df = bars_DataFrame.astype(float)
    fig, ax = plt.subplots(figsize=figsize)
    df.plot.bar(ax=ax, yerr=yerr, color=_colors_for(list(df.columns), cmaps), width=bar_width,
                capsize=2, error_kw={'elinewidth': .8}, rot=xrot, fontsize=fontsize)
    ax.set_title(title, fontsize=title_fontsize)
    ax.set_xlabel(xlabel, fontsize=fontsize)
    ax.set_ylabel(str(ylabel).replace('\r\n', '\n'), fontsize=fontsize)
    if xticks is not None:
        ax.set_xticklabels(xticks)
    if ymin is not None and ymax is not None and np.isfinite([ymin, ymax]).all() and ymax > ymin:
        ax.set_ylim(ymin, ymax)
    if ygridstyle:
        ax.yaxis.grid(True, linestyle=ygridstyle, alpha=.5)
    if xgridstyle:
        ax.xaxis.grid(True, linestyle=xgridstyle, alpha=.5)
    ax.set_axisbelow(True)
    plt.setp(ax.get_yticklabels(), rotation=yrot)
    _legend_below(ax, len(df.columns), fontsize)
    fig.subplots_adjust(left=left, right=right, bottom=.34, top=.88)
    return _insert_figure(fig, doc_object, placeholder, width)


def add_boxplot_grouped_to_doc(table, doc_object, placeholder, by, columns, whis=(0, 100), title='',
                               xlabel='', ylabel='', legend='', figsize=(5, 2.8), fontsize=10,
                               title_fontsize=12, cmaps=None, box_width=0.5, width=None, left=.1,
                               right=.95, **kwargs):
    """Box plots of ``columns`` side by side within each group of ``by``."""
    groups = list(dict.fromkeys(table[by].tolist()))
    colors = _colors_for(columns, cmaps)
    n = len(columns)
    step = box_width / max(n, 1)

    fig, ax = plt.subplots(figsize=figsize)
    for j, column in enumerate(columns):
        values = [table.loc[table[by] == g, column].astype(float).dropna().values for g in groups]
        positions = [i + (j - (n - 1) / 2) * step for i in range(len(groups))]
        bp = ax.boxplot(values, positions=positions, widths=step * .9, whis=whis, patch_artist=True,
                        showfliers=False, manage_ticks=False)
        for box in bp['boxes']:
            box.set_facecolor(colors[j])
            box.set_edgecolor('#555555')
        for median in bp['medians']:
            median.set_color('#222222')
        ax.plot([], [], color=colors[j], linewidth=6, label=str(column))

    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels([str(g) for g in groups], fontsize=fontsize)
    ax.axhline(0, color='#999999', linewidth=.6)
    ax.set_title(title, fontsize=title_fontsize)
    ax.set_xlabel(xlabel, fontsize=fontsize)
    ax.set_ylabel(ylabel, fontsize=fontsize)
    ax.yaxis.grid(True, linestyle='--', alpha=.5)
    ax.set_axisbelow(True)
    _legend_below(ax, n, fontsize)
    fig.subplots_adjust(left=left, right=right, bottom=.34, top=.88)
    return _insert_figure(fig, doc_object, placeholder, width)


# ----------------------------------------------------------------------------------------
# Report template
# ----------------------------------------------------------------------------------------

_INDEX_SECTIONS = ['Climate Zone', 'Elevation', 'Earthquake', 'Tsunami', 'Cyclone']

_APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Worker: report_worker/engine/assets holds the template docx + xlsx.
_ASSETS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'assets')


def _template_dirs():
    """Folders searched for report templates, most specific first."""
    dirs = [os.environ.get('CSRD_TEMPLATE_DIR', ''),
            _ASSETS_DIR,
            os.path.join(_APP_DIR, 'CRA_report'),
            os.path.join(os.path.dirname(_APP_DIR), 'templatefile')]
    return [d for d in dirs if d and os.path.isdir(d)]


def _find_template_files(report_name):
    """(docx, xlsx) for a report: '<report_name>_template.docx' + '<report_name>.xlsx' if present,
    otherwise the first template pair found. Either may be None."""
    import glob
    for d in _template_dirs():
        docx = os.path.join(d, f'{report_name}_template.docx')
        if not os.path.exists(docx):
            found = sorted(glob.glob(os.path.join(d, '*_template.docx')))
            docx = found[0] if found else None
        if docx is None:
            continue
        stem = os.path.basename(docx)[:-len('_template.docx')]
        xlsx = next((x for x in (os.path.join(d, f'{report_name}.xlsx'), os.path.join(d, f'{stem}.xlsx'))
                     if os.path.exists(x)), None)
        return docx, xlsx
    return None, None


def _find_image(name):
    for d in _template_dirs():
        for sub in ('', 'images', 'icons', 'png'):
            path = os.path.join(d, sub, name)
            if os.path.exists(path):
                return path
    return None


def _is_set(value):
    return str(value).strip() in ('1', '1.0', 'True', 'true')


@functools.lru_cache(maxsize=8)
def _read_section_sheets(xlsx, mtime):
    """{sheet: {variable: [(header, value), ...]}} with empty cells dropped."""
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    sheets = {}
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if not header or header[0] != 'Variable':
            continue
        table = {}
        for row in rows:
            if not row or not row[0]:
                continue
            table[str(row[0]).strip()] = [(str(header[i]), row[i]) for i in range(1, min(len(row), len(header)))
                                          if header[i] is not None and row[i] not in (None, '')]
        sheets[ws.title] = table
    wb.close()
    return sheets


def template_report_types(report_name):
    """Report types (e.g. building types) defined by a report's section workbook."""
    _, xlsx = _find_template_files(report_name)
    return list(_read_section_sheets(xlsx, os.path.getmtime(xlsx))) if xlsx else []


def _section_items(xlsx, report_type):
    """Per-variable section content for a report type.

    A sheet named like the report type (e.g. 'warehouse') is used as is. For any
    other report type the first sheet is used without its building-specific
    points: list items (impacts, adaptation options) that differ between
    sheets are dropped, so text written for one kind of building does not end
    up in another report.
    """
    sheets = _read_section_sheets(xlsx, os.path.getmtime(xlsx))
    if not sheets:
        return {}
    key = str(report_type).strip().lower()[:31]
    for name, table in sheets.items():
        if name.strip().lower() == key:
            return table

    generic = {}
    for vn, items in next(iter(sheets.values())).items():
        others = [t[vn] for t in sheets.values() if vn in t]
        kept = [it for it in items if 'list' not in it[0].lower() or all(it in o for o in others)]
        # Drop a bold label ('Impacts:') whose following text was dropped.
        out = []
        for i, (header, value) in enumerate(kept):
            if header == 'Normal_bold':
                nxt = next((h for h, _ in kept[i + 1:] if not h.startswith('%(')), None)
                if nxt in (None, 'Normal_bold'):
                    continue
            out.append((header, value))
        generic[vn] = out
    return generic


def _ensure_style(doc, name):
    """Return a paragraph style, creating look-alikes for the template's custom styles."""
    from docx.enum.style import WD_STYLE_TYPE
    from docx.shared import Inches
    try:
        return doc.styles[name]
    except KeyError:
        pass
    style = doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    style.base_style = doc.styles['Normal']
    style.font.name = 'Lato'
    style.font.size = Pt(10)
    style.paragraph_format.space_after = Pt(6)
    if 'bold' in name.lower():
        style.font.bold = True
        style.paragraph_format.space_before = Pt(6)
        style.paragraph_format.keep_with_next = True
    if 'list' in name.lower():
        style.paragraph_format.left_indent = Inches(0.3)
        style.paragraph_format.first_line_indent = Inches(-0.2)
        style.paragraph_format.space_after = Pt(3)
    return style


def _placeholder_paragraph(doc, *names, alignment=None):
    p = doc.add_paragraph()
    for i, name in enumerate(names):
        if i:
            p.add_run(' ')
        p.add_run(_token(name))
    if alignment in _ALIGN:
        p.alignment = _ALIGN[alignment]
    return p


def _score_block(doc, vn):
    _placeholder_paragraph(doc, f'placeholder.{vn}.score.text')
    _placeholder_paragraph(doc, f'placeholder.{vn}.score.table')


def _data_block(doc, vn, years):
    """Tables and charts the report engine fills for one variable."""
    _placeholder_paragraph(doc, f'placeholder.{vn}.annual.table.text')
    _placeholder_paragraph(doc, f'placeholder.{vn}.annual.table')
    _placeholder_paragraph(doc, f'placeholder.{vn}.errorbar', f'placeholder.{vn}.boxplot', alignment='center')
    _placeholder_paragraph(doc, f'placeholder.{vn}.figure.text')

    _placeholder_paragraph(doc, f'placeholder.{vn}.season.table.text')
    _placeholder_paragraph(doc, f'placeholder.{vn}.season.table')
    for y in years:
        _placeholder_paragraph(doc, f'placeholder.{vn}.season.errorbar.{y}',
                               f'placeholder.{vn}.season.boxplot.{y}', alignment='center')
    _placeholder_paragraph(doc, f'placeholder.{vn}.season.figure.text')

    _placeholder_paragraph(doc, f'placeholder.{vn}.mon.table.text')
    _placeholder_paragraph(doc, f'placeholder.{vn}.mon.table')
    for y in years:
        _placeholder_paragraph(doc, f'placeholder.{vn}.mon.errorbar.{y}',
                               f'placeholder.{vn}.mon.boxplot.{y}', alignment='center')
    _placeholder_paragraph(doc, f'placeholder.{vn}.mon.figure.text')


def _template_section(doc, vn, items, years, missing):
    """Write one variable's section from its template row; returns its heading text."""
    from docx.shared import Inches
    heading = vn
    last = None
    data_done = False
    for header, value in items:
        if header.startswith('%('):
            if not _is_set(value):
                continue
            name = header.split(' <<')[0].replace('{vn}', vn)[2:-2]
            if '.errorbar' in name or '.boxplot' in name:
                # The template lays out charts for its own report; the engine fills
                # its own tables and charts, so put those here once instead.
                if not data_done:
                    _data_block(doc, vn, years)
                    data_done = True
                last = None
                continue
            if '<<operator.link_to_previous>>' in header and last is not None:
                last.add_run(' ')
                last.add_run(_token(name))
            else:
                last = _placeholder_paragraph(doc, name)
        elif header == 'icon':
            path = _find_image(f'{vn}.png') if _is_set(value) else None
            if path:
                doc.add_paragraph().add_run().add_picture(path, width=Inches(0.45))
            elif _is_set(value):
                missing.add(f'icon for {vn} ({vn}.png)')
        elif header == 'png':
            path = _find_image(str(value))
            if path:
                last = doc.add_paragraph()
                last.add_run().add_picture(path, width=Inches(6))
                last.alignment = WD_ALIGN_PARAGRAPH.CENTER
            else:
                missing.add(str(value))
        else:
            style = _ensure_style(doc, header)
            bullet = 'list' in header.lower() and 'paragraph' in header.lower()
            for line in str(value).replace('\r\n', '\n').split('\n'):
                if not line.strip():
                    continue
                last = doc.add_paragraph(('• ' if bullet else '') + line.strip(), style=style)
            if header.lower().startswith('heading'):
                heading = str(value).strip()
    return heading


def generate_template(report_name, report_type, vns, years, root=None):
    """Build the report skeleton: one placeholder for every piece the engine fills.

    With a Word template ('<name>_template.docx') the report starts from it (cover,
    disclaimer, overview) and its section workbook ('<name>.xlsx') supplies each
    variable's heading, description, impacts and adaptation text. Templates are
    looked for in CSRD_TEMPLATE_DIR, CRA_report/ and ../templatefile/. Variables
    the workbook does not cover, or every variable when there is no template, get
    a generated layout. Returns (document, sections), where sections are the
    names listed in the report's contents.
    """
    years = [str(y) for y in years]
    vns = list(vns)
    if 'Rainfall Flood Depth' in vns:  # the engine always adds it; keep it only if it has data
        vns.remove('Rainfall Flood Depth')
    index_vns = [v for v in vns if v in _INDEX_SECTIONS]
    indicators = [v for v in vns if v not in _INDEX_SECTIONS]

    docx_path, xlsx_path = _find_template_files(report_name)
    if docx_path is None:
        return _generated_template(report_name, index_vns, indicators, years)

    doc = Document(docx_path)
    add_text_to_doc(str(datetime.date.today().year), doc, placeholder='placeholder.report_year')
    items = _section_items(xlsx_path, report_type) if xlsx_path else {}
    heading_style = 'Heading 4'
    missing = set()
    sections = []

    for vn in index_vns:
        if vn in items:
            sections.append(_template_section(doc, vn, items[vn], years, missing))
        else:
            doc.add_paragraph(vn, style=heading_style)
            _placeholder_paragraph(doc, f'placeholder.{vn}.text')
            sections.append(vn)

    doc.add_paragraph('Climate Risk Score Summary', style=heading_style)
    _placeholder_paragraph(doc, 'placeholder.Climate Risk Score.summary.table.text')
    _placeholder_paragraph(doc, 'placeholder.Climate Risk Score.summary.table')
    _placeholder_paragraph(doc, 'placeholder.page_break')

    for vn in indicators:
        if vn in items:
            sections.append(_template_section(doc, vn, items[vn], years, missing))
            if not any(h.startswith('%(') and '.score.' in h for h, _ in items[vn]):
                _score_block(doc, vn)
        else:
            doc.add_paragraph(vn, style=heading_style)
            _score_block(doc, vn)
            _data_block(doc, vn, years)
            _placeholder_paragraph(doc, 'placeholder.page_break')
            sections.append(vn)

    if missing:
        print('Template images not found (skipped):', ', '.join(sorted(missing)))
    return doc, sections


def _generated_template(report_name, index_vns, indicators, years):
    """Layout used when no Word template is available."""
    doc = Document()
    section = doc.sections[0]
    section.left_margin = section.right_margin = Emu(int(914400 * 0.8))

    style = doc.styles['Normal']
    style.font.name = font
    style.font.size = Pt(10)

    doc.add_heading(report_name.replace('_', ' '), level=0)
    _placeholder_paragraph(doc, 'placeholder.report_type')
    _placeholder_paragraph(doc, 'placeholder.report_date')

    doc.add_heading('Location', level=1)
    _placeholder_paragraph(doc, 'placeholder.address.list')
    _placeholder_paragraph(doc, 'placeholder.latlng.text')
    _placeholder_paragraph(doc, 'placeholder.address.map', alignment='center')

    doc.add_heading('Contents', level=1)
    _placeholder_paragraph(doc, 'placeholder.variable.list')
    _placeholder_paragraph(doc, 'placeholder.page_break')

    doc.add_heading('Site Information', level=1)
    for key in index_vns:
        doc.add_heading(key, level=2)
        _placeholder_paragraph(doc, f'placeholder.{key}.text')

    doc.add_heading('Climate Risk Score Summary', level=1)
    _placeholder_paragraph(doc, 'placeholder.Climate Risk Score.summary.table.text')
    _placeholder_paragraph(doc, 'placeholder.Climate Risk Score.summary.table')
    _placeholder_paragraph(doc, 'placeholder.page_break')

    for vn in indicators:
        doc.add_heading(vn, level=1)
        _score_block(doc, vn)
        _data_block(doc, vn, years)
        _placeholder_paragraph(doc, 'placeholder.page_break')

    return doc, index_vns + indicators


_LEFTOVER = re.compile(r'%\(placeholder\.[^)]*\)s')


def remove_unused_placeholders(doc):
    """Delete placeholders nothing filled, and paragraphs left empty by that."""
    for p in list(doc.paragraphs):
        if not _LEFTOVER.search(p.text):
            continue
        for run in p.runs:
            run.text = _LEFTOVER.sub('', run.text)
        has_content = p.text.strip() or p._p.xpath('.//w:drawing') or p._p.xpath('.//w:br[@w:type="page"]')
        if not has_content:
            p._p.getparent().remove(p._p)
    return doc
