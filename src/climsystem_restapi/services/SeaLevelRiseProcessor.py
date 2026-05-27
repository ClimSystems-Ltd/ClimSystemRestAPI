from climsystem_restapi.services.BaseProcessor import BaseProcessor
from climsystem_restapi.services.GetBaselineProcessor import GetBaselineProcessor
from climsystem_restapi.services.GetPatternProcessor import GetPatternProcessor
import xarray as xr
import glob
import os
import numpy as np
from climsystem_restapi.utils.process import smart_sel
from climsystem_restapi.utils.gets import get_curve, get_distance_coast


class SeaLevelRiseProcessor(BaseProcessor):
    baseline_processor = GetBaselineProcessor()
    pattern_processor = GetPatternProcessor()

    def calculate(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, **kwargs):
        vn = da.name
        path_para = GLOBAL_PARAS[version].get('PATH_PARA', '') if GLOBAL_PARAS and version in GLOBAL_PARAS else ''
        COASTLINE = kwargs.get('COASTLINE')
        LANDLINE = kwargs.get('LANDLINE')

        if not tmp_crs.get('pth') or not tmp_crs.get('ssp'):
            return f'{vn}.pth can not Null.' if not tmp_crs.get('pth') else f'{vn}.ssp can not Null.'

        bl = self.baseline_processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version)
        if isinstance(bl, str):
            return bl

        if 'define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']:
            bl = bl.where(False, 0) + tmp_crs['define_baseline'][vn]

        ptn = self.pattern_processor.calculate(da, tmp_crs, da_fillnan, GLOBAL_PARAS, version)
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
        fu = (ptn * curves - vlm * n_years)
        fu = fu.where(~np.isnan(bl))
        fu.name = vn

        if COASTLINE is not None and LANDLINE is not None:
            fu = fu.load()
            for i in range(fu.point.size):
                latlng = [(tmp_crs['lat'][i], tmp_crs['lon'][i])]
                distance_coords = get_distance_coast(latlng, COASTLINE=COASTLINE, LANDLINE=LANDLINE)['Distance_Coast']
                if distance_coords['kilometre'] > 5 and not ('define_baseline' in tmp_crs and vn in tmp_crs['define_baseline']):
                    fu.loc[{'point': i}] = -9999

        return fu
