"""
# Johnny (Zhaoquan) YU
# 05/03/2022

"""

# @@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
# gets
# @@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@

# English variation letter translator
translationTable = str.maketrans(
    'ÀàâÆæÇçÉéÈèÊêËëŒœÎîÏïÔôÙùÛûÜüŸÿÄäÖöÜüÅå',
    'AaaAaCcEeEeEeEeEeIiIiOoUuUuUuYyAaOoUuAa')

get_closest = lambda value, collection: min(collection,key=lambda x:abs(x-value))

def get_curve(key, version, GLOBAL_PARAS=None):
    if version in ['v1']: # AR5_curves
        return GLOBAL_PARAS['AR5_curves'][key]

    elif version in ['v2','v3']: # AR6_curves
        return GLOBAL_PARAS['AR6_curves'][key]

def get_distance_coast(latlng, COASTLINE=None, LANDLINE=None):

    if COASTLINE is None or LANDLINE is None: return None
    import numpy as np

    get_nearest_distance_coastline = get_nearest_distance(COASTLINE, latlng, k=5)

    r = np.ceil(abs(np.array(get_nearest_distance_coastline['nearestCoords(lat,lng)']) - latlng[0]).max()) * 2
    landline = LANDLINE[LANDLINE[:,0]>=latlng[0][0]-r]
    landline = landline[landline[:,0]<=latlng[0][0]+r]
    landline = landline[landline[:,1]>=latlng[0][1]-r]
    landline = landline[landline[:,1]<=latlng[0][1]+r]

    return {'queryCoords(lat,lng)': latlng[0], 'Distance_Coast': get_nearest_distance(landline, latlng) if landline.size>0 else {'kilometre': get_nearest_distance_coastline['kilometre'][0], 'nearestCoords(lat,lng)': get_nearest_distance_coastline['nearestCoords(lat,lng)'][0]}}

def get_fns(lat, lng, variables, version, COUNTRIES_SHP=None, GLOBAL_PARAS=None):
    import os, glob, geopandas as gpd
    if COUNTRIES_SHP is None:
        return []

    within = COUNTRIES_SHP['geometry'].geometry.contains( gpd.points_from_xy([lng],[lat])[0] )
    country_continent = COUNTRIES_SHP.iloc[within[within].index][['COUNTRY','CONTINENT']].values.tolist()
    country_name, continent_name = [country_continent[0][0].translate(translationTable).replace(' ','').replace(',','').replace('.','').replace('+','').replace('-',''), country_continent[0][1].translate(translationTable).replace(' ','').replace(',','').replace('.','').replace('+','').replace('-','')] if country_continent else ['','']
    
    Caribbean_country_names = ['Anguilla', 'AntiguaandBarbuda', 'Aruba', 'Bahamas', 'Barbados', 'Belize', 'BonaireSaintEustatiusandSaba', 'BritishVirginIslands', 'CaymanIslands', 'CostaRica', 'Cuba', 'Curacao', 'Dominica', 'DominicanRepublic', 'Grenada', 'Guadeloupe', 'Guatemala', 'Haiti', 'Honduras', 'Jamaica', 'Martinique', 'Montserrat', 'Nicaragua', 'Panama', 'PuertoRico', 'SaintBarthelemy', 'SaintKittsandNevis', 'SaintLucia', 'SaintMartin', 'SaintVincentandtheGrenadines', 'SintMaarten', 'TrinidadandTobago', 'TurksandCaicosIslands', 'VirginIslandsUS']

    CHIRPS2_lat_bounds = [-50, 50]

    fns = []
    for var_name in variables:
        # safe access to configured paths
        version_paras = GLOBAL_PARAS.get(version, {}) if GLOBAL_PARAS else {}
        path_region = version_paras.get('PATH_REGION_DATA', '')
        path_global = version_paras.get('PATH_GLOBAL_DATA', '')
        if version in ['v1']: # get source data full-path by "country->continent->CHIRPS2->global" level
            country_filenames = glob.glob(os.path.join(path_region,var_name,'%s_%s*.nc' % (country_name,var_name)))
            continent_filenames  = glob.glob(os.path.join(path_region,var_name,'%s_%s*.nc' % (continent_name,var_name)))
            chirps2_filenames = glob.glob(os.path.join(path_region,var_name,'%s_%s*.nc' % ('CHIRPS2',var_name)))
            global_filenames  = glob.glob(os.path.join(path_global,         '%s_%s*.nc' % ('Global',var_name)))
        elif version in ['v2', 'v3']: # get source data full-path by "country->caribbean->continent->CHIRPS2->global" level
            country_filenames = glob.glob(os.path.join(path_region,var_name,'%s_%s*.nc4' % (country_name,var_name)))
            caribbean_filenames  = glob.glob(os.path.join(path_region,var_name,'%s_%s*.nc4' % ('Caribbean',var_name)))
            continent_filenames  = glob.glob(os.path.join(path_region,var_name,'%s_%s*.nc4' % (continent_name,var_name)))
            chirps2_filenames = glob.glob(os.path.join(path_region,var_name,'%s_%s*.nc4' % ('CHIRPS2',var_name)))
            global_filenames  = glob.glob(os.path.join(path_global,         '%s_%s*.nc4' % ('Global',var_name)))
        else: return 'Error: the API version.'

        if country_filenames:
            fns.append(country_filenames[0])
        elif country_name in Caribbean_country_names and caribbean_filenames:
            fns.append(caribbean_filenames[0])
        elif continent_filenames:
            fns.append(continent_filenames[0])
        elif CHIRPS2_lat_bounds[0] < float(lat) < CHIRPS2_lat_bounds[1] and chirps2_filenames:
            fns.append(chirps2_filenames[0])
        elif global_filenames:
            fns.append(global_filenames[0])

    return fns

def get_nearest_distance(coords, request_coords, k=1, p=2):
    import numpy as np
    try:
        from scipy import spatial
    except Exception:
        spatial = None
    def transform_coordinates(coords):
        """ Transform coordinates from geodetic to cartesian

        Keyword arguments:
        coords - a set of lat/lon coordinates (e.g. a tuple or
                 an array of tuples)
        """
        # WGS 84 reference coordinate system parameters
        A = 6378.137 # major axis [km]
        E2 = 6.69437999014e-3 # eccentricity squared

        coords = np.asarray(coords).astype(np.float32)

        # is coords a tuple? Convert it to an one-element array of tuples
        if coords.ndim == 1:
            coords = np.array([coords])

        # convert to radiants
        lat_rad = np.radians(coords[:,0])
        lon_rad = np.radians(coords[:,1])

        # convert to cartesian coordinates
        r_n = A / (np.sqrt(1 - E2 * (np.sin(lat_rad) ** 2)))
        x = r_n * np.cos(lat_rad) * np.cos(lon_rad)
        y = r_n * np.cos(lat_rad) * np.sin(lon_rad)
        z = r_n * (1 - E2) * np.sin(lat_rad)

        return np.column_stack((x, y, z))

    # construct KD-tree
    KD_Tree = spatial.cKDTree(transform_coordinates(coords))
    distance, index = KD_Tree.query(transform_coordinates(request_coords), k=k, p=p)#, workers=-1)

    if len(request_coords) == 1: return {'kilometre': distance.tolist()[0], 'nearestCoords(lat,lng)': coords[index].tolist()[0]}
    else: return {'kilometre': distance.tolist(), 'nearestCoords(lat,lng)': coords[index].tolist()}

def get_value_from_NSEW_tile(lat, lon, path='/media/AsustorOne_Shared/Global_landcover_data/Global_GLC_FCS30_2020', offset=0, **kwargs):

    try:
        import pyproj, os, numpy as np, rioxarray as rio
    except Exception:
        import pyproj, os, numpy as np
        rio = None
    from shapely.geometry import Point
    from shapely.ops import transform

    # lon2WE
    if not (isinstance(lat, (int,float)) and isinstance(lon, (int,float))): return np.nan
    lon = (lon+180)%360-180

    if 'NASA_SRTM_30m_hgt' in path:
        fn = '%s%s%s%02d%s%03d.hgt' % (
            path, os.sep,
            'N' if lat>0 else 'S',
            int(lat) if lat>0 else abs(int(lat)-1),
            'E' if lon>0 else 'W',
            int(lon) if lon>0 else abs(int(lon)-1)
            )
    elif 'Global_AW3D30_DSM' in path:
        fn = '%s%sALPSMLC30_%s%03d%s%03d_DSM.tif' % (
            path, os.sep,
            'N' if lat>0 else 'S',
            int(lat) if lat>0 else abs(int(lat)-1),
            'E' if lon>0 else 'W',
            int(lon) if lon>0 else abs(int(lon)-1)
            )
    elif 'Global_GLC_FCS30_2020' in path:
        fn = '%s%sGLC_FCS30_2020_%s%s%s%s.tif' % (
            path, os.sep,
            'E' if lon>0 else 'W',
            int(lon-lon%5) if lon>0 else int(lon%5-lon),
            'N' if lat>0 else 'S',
            int(lat-lat%5+5) if lat>0 else int(lat%5-lat)-5
            )
    else:
        return 'Not find data.'

    if os.path.exists(fn):

        with rio.open_rasterio(fn) as da:
            da = da.sortby(da.y)
            if '_FillValue' in da.attrs: da = da.where(np.float32(da) != np.float32(da._FillValue))

            project_from_wgs84 = pyproj.Transformer.from_crs(pyproj.CRS('epsg:4326'), pyproj.CRS(da.rio.crs), always_xy=True).transform

            if isinstance(offset, (float,int)) and offset > 0:
                (left, bottom), (right, top) = transform(project_from_wgs84, Point(lon-offset, lat-offset)).coords[0], transform(project_from_wgs84, Point(lon+offset, lat+offset)).coords[0]
                da = da.sel(band=1, x=slice(left,right), y=slice(bottom,top)).rename({'y':'lat','x':'lon'})
            else:
                lon, lat = transform(project_from_wgs84, Point(lon, lat)).coords[0]
                da = da.sel(band=1, x=lon, y=lat, method='nearest').values.tolist()

            return da

def get_values_latlngs(source, var_name=None, latlng=None, latlng_list=None, method='sel', fillnan=False, coarsen='', **kwargs):
    """
    :latlng_list:coordinates list as "[(lat0,lon0), (lat1,lon1), ... , (latN,lonN)]", return numpy array.
                 or "[([lat0,lat1,...,latN], [lon0,lon1,...,lonM])]", return "N*M" bbox numpy xarray.
                 if None return all xarray.
    :fillnan:    True - fill NAN with 'nearest' method; False - fill NAN with 0.
    :method:    'interp' or 'sel'
    :**kwargs:  very useful for netCDF/xarray Dataset, as: time=2050, ARI=100, ...
                set point for other dimensions
    """
    def isiterable(obj):
        if isinstance(obj, str): return False
        try:
            iter(obj)
            return True
        except TypeError: # not iterable
            return False

    try:
        import numpy as np, xarray as xr, rioxarray as rio, gc
    except Exception:
        import numpy as np, xarray as xr, gc
        rio = None

    ds, da, latlng_list = 0, 0, latlng or latlng_list
    if isinstance(source,(str)):
        if source.endswith("nc") or source.endswith("nc4"):
            ds = xr.open_dataset(source, decode_times=False)
            da = eval("ds.%s" % (var_name if var_name else list(ds.data_vars)[0])); ds.close()
        else:
            da = rio.open_rasterio(source).sel(band=1).drop_vars('band', errors='ignore').rename({'y':'lat','x':'lon'}); da.close()
            if '_FillValue' in da.attrs: da = da.where(np.float32(da) != np.float32(da._FillValue))
 
    elif isinstance(source,(list,tuple)):
        if isinstance(source[0],(np.ndarray)) and isinstance(source[1],(dict)):
            da,head= source
            right  = head['xllcorner'] + head['ncols']*head['cellsize']
            top    = head['yllcorner'] + head['nrows']*head['cellsize']
            left   = head['xllcorner']
            bottom = head['yllcorner']
            nodata = np.array(head['nodata_value']).astype(da.dtype)
            lat = np.linspace(top-head['cellsize']/2,bottom+head['cellsize']/2,head['nrows'])
            lon = np.linspace(left+head['cellsize']/2,right-head['cellsize']/2,head['ncols'])
            if ~np.isnan(nodata): da = np.where(da == nodata,np.nan,da)
            da = xr.DataArray(da, dims=("lat", "lon"), coords={"lat": lat, "lon": lon})
        else:
            ds = xr.open_mfdataset(source, combine='by_coords', decode_times=False)
            da = eval('ds.%s' % (var_name if var_name else list(ds.data_vars)[0])); ds.close()
    elif isinstance(source,(xr.Dataset)): da = eval('source.%s' % (var_name if var_name else list(source.data_vars)[0]))
    elif isinstance(source,(xr.DataArray)): da = source.copy()
    else:
        del source,ds,da; gc.collect()
        return 'Argument 1 "data source" type is error.'

    kstr,out = [],[]
    for key in kwargs:
        if key not in da.coords:
            print(f'The {da.name} coords is not included:"{key}"')
            continue
        else:
            if kwargs[key] not in da[key] and not isinstance(kwargs[key],(str)):
                # as: if 499 is not including list, take closest 500.
                closest = get_closest(kwargs[key], da[key].values.tolist())
                print(f'The {da.name}.{key} is not included:"{kwargs[key]}", use closest:"{closest}"')
                kwargs[key] = closest
            if isinstance(kwargs[key],(str)):
                kstr.append(f'{key}="{kwargs[key]}"')
            else:
                kstr.append(f'{key}={kwargs[key]}')

    if kstr: da = eval(f'da.sel({",".join(kstr)})')

    if fillnan: da = da.ffill('lon').bfill('lon')
    # if fillnan: da.values = fillna(da.values, method='nearest')

    if latlng_list is None:
        if 'latlng_list' in kwargs:
            latlng_list = kwargs['latlng_list']
        else:
            del source,ds; gc.collect()
            return da
    elif isinstance(latlng_list,(str)): latlng_list = eval(latlng_list)

    if len(latlng_list) == 1:
        lat, lon = latlng_list[0]
        if isiterable(lat) and isiterable(lon):
            latlng_list = []
            for j in lat:
                for i in lon:
                    latlng_list.append((j,i))
        elif isiterable(lat):
            latlng_list = []
            for j in lat:
                latlng_list.append((j,lon))
        elif isiterable(lon):
            latlng_list = []
            for i in lon:
                latlng_list.append((lat,i))

    for lat, lon in latlng_list:
        if isiterable(lat) or isiterable(lon):
            return f'Argument 3 "latlng_list" is error:{latlng_list}'
        else:
            if da.lon.min() < 0 and lon >= 180: da = da.assign_coords(lon=(da.lon % 360)).sortby('lon')
            elif da.lon.min() >= 0 and lon < 0: da = da.assign_coords(lon=(((da.lon + 180) % 360) - 180)).sortby('lon')

            left    = np.floor(da.lon.min().values)
            right   = np.ceil(da.lon.max().values)
            bottom  = np.floor(da.lat.min().values)
            top     = np.ceil(da.lat.max().values)

            if not (left <= lon <= right and bottom <= lat <= top):
                return f'The request latlng({lat}, {lon}) over the data range lat({bottom} : {top}), lon({left} : {right})'

            if method == 'interp':
                out.append(np.nan_to_num(da.interp(lat=lat, lon=lon, method='linear')))
            else:
                # out.append(np.nan_to_num(da.sel(lat=lat, lon=lon, method='nearest')))
                if coarsen in ['max','min','mean']: # coarsen 3*3
                    tmp = da.sel(lat=lat, lon=lon, method='nearest')
                    nlat, nlon = da.lat.values.tolist().index(tmp.lat.values), da.lon.values.tolist().index(tmp.lon.values)
                    out.append(np.nan_to_num(eval(f"da.isel(lat=[nlat-1,nlat,nlat+1], lon=[nlon-1,nlon,nlon+1]).{coarsen}(['lat','lon'], skipna=True)")))
                else:
                    out.append(np.nan_to_num(da.sel(lat=lat, lon=lon, method='nearest')))

    del source,ds,da; gc.collect()
    return np.array(out)
