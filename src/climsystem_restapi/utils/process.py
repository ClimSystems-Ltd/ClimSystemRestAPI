"""
# Johnny (Zhaoquan) YU
# 05/03/2022

"""

# @@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
# process
# @@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@

get_closest = lambda value, collection: min(collection,key=lambda x:abs(x-value))

def xPreprocess(das, maxx=180, drop_null_coords=True, end_as_latlon=False):

    # Author: Zhaoquan YU - Johnny
    # Last Modify: 03/10/2023
    # Task: follow CF-compliant, preprocess xarray DataArray and Dataset before apply
    # Inputs:
    #     das: xarray DataArray and Dataset or their list
    #     maxx: set longitude maximum 180(-180~180) or 360(0~360)
    #     drop_null_coords: drop null coords
    #     end_as_latlon: coords end as [lat,lon], move ['lat,lon'] to end of corrds.

    import xarray as xr

    if isinstance(das, (xr.DataArray, xr.Dataset)):
        das['lat'], das['lon'] = das['lat'].astype('float32'), das['lon'].astype('float32')
        if drop_null_coords: das = das.drop([i for i in das.coords if i not in das.dims])
        if end_as_latlon: das = das.transpose(*sorted(set(das.dims)-set(['lat','lon'])), 'lat', 'lon')
        if maxx==180:
            das = das.assign_coords(lon=(((das.lon + 180) % 360) - 180)).sortby('lat', ascending=False).sortby('lon', ascending=True)
        elif maxx==360:
            das = das.assign_coords(lon=(das.lon % 360)).sortby('lat', ascending=False).sortby('lon', ascending=True)
    elif isinstance(das, list):
        das = [xPreprocess(da) for da in das]
    return das

def dims_copy(da1, da2):
    for dim in da1.dims:
        if dim in da2.dims:
            da2[dim] = da1[dim]
    return da2

def fillna(np_arr, method='nearest', invalid=None):
    """
    Replace the value of invalid 'np_arr' cells (indicated by 'invalid')
    by the value of the nearest valid data cell

    Input:
        np_arr:  numpy array of any dimension
        method:  None (interp.ravel()) or 'nearest'
        invalid: a binary array of same shape as 'np_arr'. True cells set where data
                 value should be replaced.
                 If None (default), use: invalid  = np.isnan(np_arr)

    Output:
        Return a filled array.

    modified date: 24/08/2020
    """
    import numpy as np
    import importlib
    try:
        nd = importlib.import_module('scipy.ndimage')
    except Exception:
        nd = None
    np_arr = np.copy(np_arr)

    if method == 'nearest':

        if nd is None:
            raise ImportError('scipy is required for fillna(method="nearest")')

        if invalid is None: invalid = np.isnan(np_arr)
        ind = nd.distance_transform_edt(invalid, return_distances=False, return_indices=True)
        return np_arr[tuple(ind)]

    else:

        no_nan = ~np.isnan(np_arr)
        xp = no_nan.ravel().nonzero()[0]
        fp = np_arr[~np.isnan(np_arr)]
        x  = np.isnan(np_arr).ravel().nonzero()[0]
        np_arr[np.isnan(np_arr)] = np.interp(x, xp, fp)
        return np_arr

def shape2coords(filename):

    import numpy as np, geopandas as gpd, shapely
    obj = gpd.read_file(filename).geometry

    coords = []
    for geoms in obj:
        if isinstance(geoms, shapely.geometry.multipolygon.MultiPolygon):
            for geom in geoms:
                coords += list(geom.exterior.coords)
        elif isinstance(geoms, shapely.geometry.polygon.Polygon):
            coords += list(geoms.exterior.coords)
        elif isinstance(geoms, shapely.geometry.linestring.LineString):
            coords += list(geoms.coords)

    return np.fliplr(coords)

def smart_sel(da, kwargs, lat='lat', lon='lon'):
    import xarray as xr
    kstr, kstr_nearest = [], []
    _kwargs = kwargs.copy()

    for key in _kwargs:
        if key in ['point']: continue
        if key in da.dims:
            if isinstance(_kwargs[key], (list, tuple)) and len(_kwargs[key]) == 0:
                continue
            if isinstance(_kwargs[key], (list, tuple)) and key not in [lat,lon]:
                closest = []
                for value in _kwargs[key]:
                    if value not in da[key] and not isinstance(value, (str)):
                        closest.append( get_closest(value, da[key].values.tolist()) )
                        print(f'WARNING:  The {da.name}.{key} is not included:{value}, use closest:{closest[-1]}')
                    else:
                        closest.append( value )
                _kwargs[key] = closest
            if key in [lat, lon]:
                da = eval(f'da.sel({key}=xr.DataArray(_kwargs[key], dims=["point"]), method="nearest")')
                da = da.assign_coords({'point':da.point})
            elif isinstance(_kwargs[key], (str)):
                kstr_nearest.append(f'{key}="{_kwargs[key]}"')
            elif isinstance(_kwargs[key], (list, tuple)):
                if len(_kwargs[key]) == 0:
                    continue
                if isinstance(_kwargs[key][0], (str)):
                    kstr.append(f'{key}={_kwargs[key]}')
                else:
                    kstr_nearest.append(f'{key}={_kwargs[key]}')
            else:
                kstr_nearest.append(f'{key}={_kwargs[key]}')

    if kstr: da = eval(f"da.sel({','.join(kstr)})")
    if kstr_nearest: da = eval(f"da.sel({','.join(kstr_nearest)}, method='nearest')")

    for key in kwargs:
        if key in ['point']: continue
        if key in da.dims:
            if isinstance(kwargs[key], (list, tuple)) and len(kwargs[key]) == 0:
                continue
            da[key] = kwargs[key]

    return da
