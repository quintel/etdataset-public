"""
Data processors for emissions transformations.

Provides processors for:
- data_fixer: Dataset-specific fixes (NL mobile machinery, residuals)
- etm_mapper: CRT→ETM mapping, LULUCF splitting, GHG filtering
- er_crt_mapper: ER→CRT mapping and mobile machinery reallocation (Dutch regional datasets)
- regional_aggregator: municipal → province / RES region aggregation (Dutch regional datasets)
"""

from .data_fixer import reallocate_nl_mobile_machinery, set_child_residual, ensure_row
from .etm_mapper import ETMMapper
from . import er_crt_mapper
from . import regional_aggregator

__all__ = [
    "reallocate_nl_mobile_machinery",
    "set_child_residual",
    "ensure_row",
    "ETMMapper",
    "er_crt_mapper",
    "regional_aggregator",
]
