"""DeepInfra | Catalog

This module loads the service catalog file and can be used to
query instance types and pricing information for DeepInfra GPU containers.

DeepInfra currently offers a small, hand-maintained catalog (NVIDIA B200 in
1x/2x/4x/8x configurations). The catalog is shipped in-tree and bootstrapped
into the user's ``~/.sky/catalogs/`` cache on first import. Once DeepInfra is
upstreamed, the CSV can be hosted alongside other catalogs on the SkyPilot
catalog CDN and this bootstrap step can be removed.
"""

import os
import typing
from typing import Dict, List, Optional, Tuple, Union

from sky.catalog import common
from sky.utils import ux_utils

if typing.TYPE_CHECKING:
    from sky.clouds import cloud

# Bundled catalog. Kept in sync by hand; see
# ``sky/catalog/data_fetchers/fetch_deepinfra.py`` for the source of truth.
_BUILTIN_CSV = """\
InstanceType,AcceleratorName,AcceleratorCount,vCPUs,MemoryGiB,GpuInfo,Region,SpotPrice,Price
1xB200-180GB,B200,1.0,16.0,250.0,B200,default,,2.79
2xB200-180GB,B200,2.0,32.0,500.0,B200,default,,5.58
4xB200-180GB,B200,4.0,64.0,1000.0,B200,default,,11.16
8xB200-180GB,B200,8.0,128.0,1500.0,B200,default,,22.32
"""


_CATALOG_PATH = common.get_catalog_path('deepinfra/vms.csv')


def _ensure_catalog_file() -> bool:
    """Seeds the local catalog cache from the bundled CSV if missing.

    DeepInfra is not yet published to the SkyPilot catalog CDN, so
    ``common.read_catalog`` would 404. Pre-populating the file lets the
    LazyDataFrame load it without a network round-trip. Returns True if the
    file was (re)written, so ``LazyDataFrame`` refreshes its in-memory copy.
    """
    if os.path.exists(_CATALOG_PATH):
        return False
    os.makedirs(os.path.dirname(_CATALOG_PATH), exist_ok=True)
    with open(_CATALOG_PATH, 'w', encoding='utf-8') as f:
        f.write(_BUILTIN_CSV)
    return True


_df = common.LazyDataFrame(_CATALOG_PATH,
                           update_if_stale_func=_ensure_catalog_file)


def instance_type_exists(instance_type: str) -> bool:
    return common.instance_type_exists_impl(_df, instance_type)


def validate_region_zone(
        region: Optional[str],
        zone: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    if zone is not None:
        with ux_utils.print_exception_no_traceback():
            raise ValueError('DeepInfra does not support zones.')
    return common.validate_region_zone_impl('DeepInfra', _df, region, zone)


def get_hourly_cost(instance_type: str,
                    use_spot: bool = False,
                    region: Optional[str] = None,
                    zone: Optional[str] = None) -> float:
    if zone is not None:
        with ux_utils.print_exception_no_traceback():
            raise ValueError('DeepInfra does not support zones.')
    return common.get_hourly_cost_impl(_df, instance_type, use_spot, region,
                                       zone)


def get_vcpus_mem_from_instance_type(
        instance_type: str) -> Tuple[Optional[float], Optional[float]]:
    return common.get_vcpus_mem_from_instance_type_impl(_df, instance_type)


def get_default_instance_type(
        cpus: Optional[str] = None,
        memory: Optional[str] = None,
        disk_tier: Optional[str] = None,
        local_disk: Optional[str] = None,
        region: Optional[str] = None,
        zone: Optional[str] = None,
        use_spot: bool = False,
        max_hourly_cost: Optional[float] = None) -> Optional[str]:
    del disk_tier, local_disk  # DeepInfra does not support disk tiers.
    return common.get_instance_type_for_cpus_mem_impl(_df, cpus, memory, region,
                                                      zone, use_spot,
                                                      max_hourly_cost)


def get_accelerators_from_instance_type(
        instance_type: str) -> Optional[Dict[str, Union[int, float]]]:
    return common.get_accelerators_from_instance_type_impl(_df, instance_type)


def get_instance_type_for_accelerator(
    acc_name: str,
    acc_count: int,
    cpus: Optional[str] = None,
    memory: Optional[str] = None,
    use_spot: bool = False,
    local_disk: Optional[str] = None,
    region: Optional[str] = None,
    zone: Optional[str] = None,
    max_hourly_cost: Optional[float] = None
) -> Tuple[Optional[List[str]], List[str]]:
    del local_disk  # unused
    return common.get_instance_type_for_accelerator_impl(
        df=_df,
        acc_name=acc_name,
        acc_count=acc_count,
        cpus=cpus,
        memory=memory,
        use_spot=use_spot,
        region=region,
        zone=zone,
        max_hourly_cost=max_hourly_cost)


def get_region_zones_for_instance_type(instance_type: str,
                                       use_spot: bool) -> List['cloud.Region']:
    df = _df[_df['InstanceType'] == instance_type]
    return common.get_region_zones(df, use_spot)


def list_accelerators(
        gpus_only: bool,
        name_filter: Optional[str],
        region_filter: Optional[str],
        quantity_filter: Optional[int],
        case_sensitive: bool = True,
        all_regions: bool = False,
        require_price: bool = True) -> Dict[str, List[common.InstanceTypeInfo]]:
    del require_price  # Unused.
    return common.list_accelerators_impl('DeepInfra', _df, gpus_only,
                                         name_filter, region_filter,
                                         quantity_filter, case_sensitive,
                                         all_regions)
