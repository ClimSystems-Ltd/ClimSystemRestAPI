from climsystem_restapi.services.BaseProcessor import BaseProcessor
import numpy as np
import xarray as xr
from climsystem_restapi.utils.process import smart_sel


class GetBaselineProcessor(BaseProcessor):
    def calculate(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, **kwargs):
        apply_define_baseline = kwargs.get('apply_define_baseline', False)
        bl = smart_sel(da, tmp_crs)
        if isinstance(bl, str):
            return bl

        if da_fillnan is not None:
            fillnan = smart_sel(da_fillnan, tmp_crs)
            if isinstance(fillnan, str):
                return fillnan
            bl = xr.where(np.isnan(bl), fillnan, bl)

        if apply_define_baseline and 'define_baseline' in tmp_crs and da.name in tmp_crs['define_baseline']:
            bl = bl.where(False, 0) + tmp_crs['define_baseline'][da.name]

        return bl
