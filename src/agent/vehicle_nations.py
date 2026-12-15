"""Offline tech-tree lookup for unambiguous vehicle names."""

from ._nation_index import NATIONS
from .hudmsg import clean_text


def vehicle_nation(vehicle: str | None) -> str | None:
    return NATIONS.get(' '.join(clean_text(vehicle or '').split()).casefold())
