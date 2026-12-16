"""Alle ORM-Modelle. Der Import hier registriert sie in ``Base.metadata``."""

from nexora.db.models.app_setting import AppSetting

__all__ = ["AppSetting"]
