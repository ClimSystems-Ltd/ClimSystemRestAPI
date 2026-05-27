import glob
import os

import xarray as xr

from climsystem_restapi.services.BaseProcessor import BaseProcessor
from climsystem_restapi.utils.process import smart_sel


class GetAnomalyProcessor(BaseProcessor):
    def calculate(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, **kwargs):
        vn = da.name
        path_para = GLOBAL_PARAS[version].get('PATH_PARA', '') if GLOBAL_PARAS and version in GLOBAL_PARAS else ''

        anomaly_da = xr.open_mfdataset(glob.glob(os.path.join(path_para, f'Anomalys*{vn}*', '*.nc4')))['anomaly']
        anomaly = smart_sel(anomaly_da, tmp_crs)
        if isinstance(anomaly, str):
            return anomaly

        return anomaly
