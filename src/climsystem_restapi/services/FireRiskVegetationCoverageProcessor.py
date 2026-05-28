from __future__ import annotations

import os

import numpy as np

from climsystem_restapi.services.BaseProcessor import BaseProcessor
from climsystem_restapi.utils.gets import get_value_from_NSEW_tile


class FireRiskVegetationCoverageProcessor(BaseProcessor):
    def calculate(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, **kwargs):
        path_para = kwargs.get('path_para')
        if not path_para:
            path_para = GLOBAL_PARAS[version].get('PATH_PARA', '') if GLOBAL_PARAS and version in GLOBAL_PARAS else ''

        landcover_dir = kwargs.get('landcover_dir', 'Global_GLC_FCS30_2020')
        min_landcover = kwargs.get('min_landcover', 10)
        max_landcover = kwargs.get('max_landcover', 180)
        offset = kwargs.get('offset', 0.0015)

        if 'point' not in da.dims:
            return da
        if 'lat' not in tmp_crs or 'lon' not in tmp_crs:
            return 'lat/lon can not Null.'

        fu = da.load()
        for i in range(fu.point.size):
            landcover = get_value_from_NSEW_tile(
                tmp_crs['lat'][i],
                tmp_crs['lon'][i],
                path=os.path.join(path_para, landcover_dir),
                offset=offset,
            )
            vegetation_coverage = (
                np.where((min_landcover <= landcover) & (landcover <= max_landcover), 1, 0).sum() / landcover.size
            ) if landcover is not None else 1
            fu.loc[{'point': i}] = fu.sel(point=i) * vegetation_coverage

        fu.name = da.name
        return fu