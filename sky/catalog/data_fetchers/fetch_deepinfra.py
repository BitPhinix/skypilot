"""DeepInfra catalog fetcher.

DeepInfra does not (yet) expose a public pricing API for GPU containers, so
this script emits a hand-maintained CSV that mirrors the public pricing page
(https://deepinfra.com/gpu-instances). Update the rows below when DeepInfra
publishes new SKUs or changes prices, then run::

    python -m sky.catalog.data_fetchers.fetch_deepinfra \\
        --output-dir sky/catalog/_static

The generated ``deepinfra/vms.csv`` should match the ``_BUILTIN_CSV`` constant
in ``sky/catalog/deepinfra_catalog.py``.
"""

import argparse
import csv
import os
from typing import List, Tuple

# (InstanceType, AcceleratorName, AcceleratorCount, vCPUs, MemoryGiB, Price)
# Storage and region info are intentionally omitted from the catalog row:
# DeepInfra currently bundles storage with the SKU and operates a single
# (unnamed) region. ``Region`` is set to ``default`` for SkyPilot's filtering.
_PRICING_TABLE: List[Tuple[str, str, float, float, float, float]] = [
    ('1xB200-180GB', 'B200', 1.0, 16.0, 250.0, 2.79),
    ('2xB200-180GB', 'B200', 2.0, 32.0, 500.0, 5.58),
    ('4xB200-180GB', 'B200', 4.0, 64.0, 1000.0, 11.16),
    ('8xB200-180GB', 'B200', 8.0, 128.0, 1500.0, 22.32),
]

_REGION = 'default'
_COLUMNS = [
    'InstanceType', 'AcceleratorName', 'AcceleratorCount', 'vCPUs',
    'MemoryGiB', 'GpuInfo', 'Region', 'SpotPrice', 'Price'
]


def write_csv(output_path: str) -> None:
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, 'w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(_COLUMNS)
        for (instance_type, acc_name, acc_count, vcpus, mem_gib,
             price) in _PRICING_TABLE:
            writer.writerow([
                instance_type,
                acc_name,
                acc_count,
                vcpus,
                mem_gib,
                acc_name,  # GpuInfo: short form, matches Paperspace catalog.
                _REGION,
                '',  # SpotPrice: DeepInfra does not offer spot pricing.
                price,
            ])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir',
                        default='.',
                        help='Directory to write deepinfra/vms.csv into.')
    args = parser.parse_args()
    output_path = os.path.join(args.output_dir, 'deepinfra', 'vms.csv')
    write_csv(output_path)
    print(f'Wrote {output_path}')


if __name__ == '__main__':
    main()
