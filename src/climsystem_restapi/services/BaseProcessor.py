class BaseProcessor:
    """Base class for data processing strategies."""

    def calculate(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version):
        """Compute and return processed DataArray/result.

        Subclasses must implement this method.
        """
        raise NotImplementedError()