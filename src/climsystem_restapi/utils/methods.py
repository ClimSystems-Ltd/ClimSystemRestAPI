from __future__ import annotations

import numpy as np


# @@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
# methods
# @@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@


def cluster_centers(data, centers):
    import numpy as np
    from scipy.cluster.vq import vq
    idx = np.argsort(centers)
    mapping = np.zeros_like(idx)
    mapping[idx] = np.arange(len(centers)) + 1
    return mapping[np.array(vq(data,centers)[0])] # kmeans_centers

def cluster_breaks(data, breaks):
    import pandas as pd, numpy as np
    shape = np.array(data).shape
    if len(shape) > 1:
        return (pd.cut(np.array(data).flatten(), bins=breaks, labels=False, include_lowest=True)+1).reshape(shape) # jenks_breaks
    else:
        return pd.cut(data, bins=breaks, labels=False, include_lowest=True)+1 # jenks_breaks

