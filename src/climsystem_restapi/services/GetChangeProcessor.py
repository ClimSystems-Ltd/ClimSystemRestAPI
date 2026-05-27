import glob
import os

import xarray as xr

from climsystem_restapi.services.BaseProcessor import BaseProcessor
from climsystem_restapi.utils.process import smart_sel


class GetChangeProcessor(BaseProcessor):
    def calculate(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, **kwargs):
        vn = da.name
        path_para = GLOBAL_PARAS[version].get('PATH_PARA') if GLOBAL_PARAS and version in GLOBAL_PARAS else ''

        chgs = xr.open_mfdataset(glob.glob(os.path.join(path_para, f'Changes*{vn}*', '*.nc4')))['change']
        chg = smart_sel(chgs, tmp_crs)
        if isinstance(chg, str):
            return chg

        return chg