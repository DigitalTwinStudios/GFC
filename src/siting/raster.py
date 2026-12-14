"""Clip the CPRA coastal flood-depth raster to the parish.

Raw file covers a ~540km x 209km coastal basin model tile; the parish is
~79km x 85km, so clipping cuts it down substantially (19MB -> 0.7MB). This
is a depth projection raster, separate from the FEMA NFHL vector zones used
for the pct_fema_sfha flag; the two aren't interchangeable.
"""
import geopandas as gpd
import rasterio
from rasterio.mask import mask

from . import config

CPRA_RASTER = config.RAW / "MP2023_Lower_FWOA_U00_42_42_CLARA_10.0_aep_depths50_ft.tif"
CPRA_CLIPPED = config.OUT / "MP2023_Lower_FWOA_U00_42_42_CLARA_10.0_aep_depths50_ft_iberia.tif"


def clip_cpra_raster(iberia: gpd.GeoDataFrame) -> tuple[int, int]:
    """Returns (raw size bytes, clipped size bytes) for the caller to report."""
    with rasterio.open(CPRA_RASTER) as src:
        iberia_native = iberia.to_crs(src.crs)
        clipped, transform = mask(src, iberia_native.geometry, crop=True)
        profile = src.profile.copy()
        profile.update(
            height=clipped.shape[1],
            width=clipped.shape[2],
            transform=transform,
            compress="lzw",
        )

    with rasterio.open(CPRA_CLIPPED, "w", **profile) as dst:
        dst.write(clipped)

    return CPRA_RASTER.stat().st_size, CPRA_CLIPPED.stat().st_size
