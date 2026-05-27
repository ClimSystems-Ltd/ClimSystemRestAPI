import glob
import os

import xarray as xr

from climsystem_restapi.services.BaseProcessor import BaseProcessor
from climsystem_restapi.utils.process import smart_sel


class GetPatternProcessor(BaseProcessor):
    def calculate(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, **kwargs):
        pattern_name = kwargs.get('pattern_name', da.name)
        path_para = GLOBAL_PARAS[version].get('PATH_PARA', '') if GLOBAL_PARAS and version in GLOBAL_PARAS else ''

        ptns = xr.open_mfdataset(glob.glob(os.path.join(path_para, f'Patterns*{pattern_name}*', '*.nc4')))['pattern']
        ptn = smart_sel(ptns, tmp_crs)
        if isinstance(ptn, str):
            return ptn

        return ptn