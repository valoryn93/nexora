"""Nexora – selbst gehostete Dokumentations- und Wartungsplattform für das Homelab."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("nexora")
except PackageNotFoundError:  # pragma: no cover - nur bei nicht installiertem Paket
    __version__ = "0.0.0+unknown"
