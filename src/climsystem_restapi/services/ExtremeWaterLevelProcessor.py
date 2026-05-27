from climsystem_restapi.services.BaseProcessor import BaseProcessor
from climsystem_restapi.services.GetBaselineProcessor import GetBaselineProcessor
from climsystem_restapi.services.GetPatternProcessor import GetPatternProcessor
import xarray as xr
import glob
import os
import numpy as np
from climsystem_restapi.utils.process import smart_sel
from climsystem_restapi.utils.gets import get_curve, get_distance_coast


class ExtremeWaterLevelProcessor(BaseProcessor):
    baseline_processor = GetBaselineProcessor()
    pattern_processor = GetPatternProcessor()

    def calculate(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, **kwargs):
        vn = da.name
        path_para = (GLOBAL_PARAS[version].get('PATH_PARA') if GLOBAL_PARAS and version in GLOBAL_PARAS else '')
        path_global_data = (GLOBAL_PARAS[version].get('PATH_GLOBAL_DATA') if GLOBAL_PARAS and version in GLOBAL_PARAS else '')
        COASTLINE = kwargs.get('COASTLINE')
        LANDLINE = kwargs.get('LANDLINE')

        for k in ['pth', 'ari', 'ssp']:
            if not tmp_crs.get(k):
                return f'{vn}.{k} can not Null.'

        bl_ewl = self.baseline_processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version)
        if isinstance(bl_ewl, str):
            return bl_ewl

        if 'define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']:
            bl_ewl = bl_ewl.where(False, 0) + tmp_crs['define_baseline'][vn]

        da_ews = xr.open_dataarray(glob.glob(os.path.join(path_global_data, '%s_%s*.nc4' % ('Global', 'Extreme_Wind_Speed')))[0])
        bl_ews = smart_sel(da_ews, tmp_crs)
        if isinstance(bl_ews, str):
            return bl_ews
        if getattr(da_ews, 'units', '').lower() == 'km/h':
            bl_ews = bl_ews / 3.6

        chg_da = xr.open_mfdataset(glob.glob(os.path.join(path_para, 'Changes*%s*' % 'Extreme_Wind_Speed', '*.nc4')))['change']
        chg = smart_sel(chg_da, tmp_crs)
        if isinstance(chg, str):
            return chg
        chg_ews = (bl_ews * chg / 100).clip(0)

        ptn = self.pattern_processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, pattern_name='Mean_Sea_Level_Rise')
        if isinstance(ptn, str):
            return ptn

        vlm_da = xr.open_dataarray(os.path.join(path_para, 'VLM_IDW(v2)_pth_r.nc4')).sel(pth=50).drop(['pth'], errors='ignore')
        vlm = smart_sel(vlm_da, tmp_crs)
        if isinstance(vlm, str):
            return vlm
        if getattr(vlm_da, 'units', '').lower() == 'mm':
            vlm = vlm / 10

        bl_year = list(get_curve('SLR50', version, GLOBAL_PARAS=GLOBAL_PARAS)[tmp_crs['ssp'][0]].keys())[0]
        n_years = xr.DataArray([i - bl_year for i in tmp_crs['year']], dims=("year"), coords={"year": tmp_crs['year']})
        curve_list = [[get_curve('SLR50', version, GLOBAL_PARAS=GLOBAL_PARAS)[ssp][year] for year in tmp_crs['year']] for ssp in tmp_crs['ssp']]
        curves = xr.DataArray(curve_list, dims=("ssp", "year"), coords={"ssp": tmp_crs['ssp'], "year": tmp_crs['year']})
        fu_slr = (ptn * curves - vlm * n_years)
        fu_slr.name = 'Mean_Sea_Level_Rise'

        fu = (bl_ewl + fu_slr / 100 + chg_ews * 0.03).clip(0)
        fu = xr.where(bl_ewl == 0, 0, fu)
        fu.name = vn

        if COASTLINE is not None and LANDLINE is not None:
            fu = fu.load()
            for i in range(fu.point.size):
                latlng = [(tmp_crs['lat'][i], tmp_crs['lon'][i])]
                distance_coords = get_distance_coast(latlng, COASTLINE=COASTLINE, LANDLINE=LANDLINE)['Distance_Coast']
                if distance_coords['kilometre'] > 5 and not ('define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']):
                    fu.loc[{'point': i}] = -9999

        return fu
