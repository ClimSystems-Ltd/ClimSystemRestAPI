from climsystem_restapi.services.BaseProcessor import BaseProcessor


class CalculateFutureProcessor(BaseProcessor):
    def calculate(self, da, tmp_crs, da_fillnan, GLOBAL_PARAS, version, **kwargs):
        baseline = kwargs.get('baseline')
        delta = kwargs.get('delta')
        mode = kwargs.get('mode', 'add')
        clip = kwargs.get('clip')

        if baseline is None:
            return 'baseline can not Null.'
        if delta is None:
            return 'delta can not Null.'

        if mode == 'add':
            fu = baseline + delta
        elif mode == 'multiply':
            fu = baseline * (1 + delta / 100)
        else:
            return f'Unsupported future mode: {mode}'

        if clip is not None:
            if isinstance(clip, (list, tuple)) and len(clip) == 2:
                fu = fu.clip(min=clip[0], max=clip[1])
            else:
                return 'clip must be a 2-item sequence or None.'

        fu.name = da.name
        return fu