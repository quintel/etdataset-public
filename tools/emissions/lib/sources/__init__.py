"""
Data sources for emissions processing.

Provides fetcher classes for different data sources:
- UFCCCAPISource: UNFCCC Detailed Inventory API
- UFCCCExcelSource: UNFCCC CRT Excel submissions
- UKNISource: Northern Ireland DA_GHGI data
- emissieregistratie: Emissieregistratie (ER) export handling (Dutch regional datasets)
"""

from .base import DataSource
from .unfccc_api import UFCCCAPISource
from .unfccc_excel import UFCCCExcelSource
from .ukni import UKNISource
from . import emissieregistratie

__all__ = [
    "DataSource",
    "UFCCCAPISource",
    "UFCCCExcelSource",
    "UKNISource",
    "emissieregistratie",
]
