"""Globale Suche über Assets, Netze, Dienste, Zugänge und Dokumentation (ohne Geheimnisse)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Text, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.db.models import AccessRef, Asset, DocRecord, DocTemplate, Network, Service, Site
from nexora.services import assets as asset_service

PER_GROUP = 8


def like_pattern(term: str) -> str:
    """Suchmuster für ILIKE; Platzhalterzeichen des Benutzers werden maskiert."""
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


async def search(db: AsyncSession, term: str) -> dict[str, list[dict[str, Any]]]:
    pattern = like_pattern(term)
    rows, _ = await asset_service.list_assets(
        db, asset_service.AssetFilter(q=term), limit=PER_GROUP, cursor=None
    )
    extras = await asset_service.list_extras(db, rows)
    found_assets = [
        {
            "id": a.id,
            "name": a.name,
            "asset_type": a.asset_type.value,
            "primary_address": extras[a.id]["primary_address"],
        }
        for a in rows
    ]
    networks = (
        await db.execute(
            select(Network)
            .where(
                or_(
                    Network.name.ilike(pattern),
                    cast(Network.cidr, Text).ilike(pattern),
                    Network.purpose.ilike(pattern),
                    Network.dns_suffix.ilike(pattern),
                )
            )
            .order_by(Network.name)
            .limit(PER_GROUP)
        )
    ).scalars()
    services = (
        await db.execute(
            select(Service, Asset.name)
            .join(Asset, Asset.id == Service.asset_id)
            .where(
                or_(
                    Service.name.ilike(pattern),
                    Service.url.ilike(pattern),
                    Service.description.ilike(pattern),
                )
            )
            .order_by(Service.name)
            .limit(PER_GROUP)
        )
    ).all()
    access = (
        await db.execute(
            select(AccessRef, Asset.name)
            .outerjoin(Asset, Asset.id == AccessRef.asset_id)
            .where(
                or_(
                    AccessRef.name.ilike(pattern),
                    AccessRef.username.ilike(pattern),
                    AccessRef.url.ilike(pattern),
                )
            )
            .order_by(AccessRef.name)
            .limit(PER_GROUP)
        )
    ).all()
    from nexora.services.knowledge import values_text

    records = (
        await db.execute(
            select(DocRecord, DocTemplate.name)
            .join(DocTemplate, DocTemplate.id == DocRecord.template_id)
            .where(or_(DocRecord.title.ilike(pattern), values_text().ilike(pattern)))
            .order_by(DocRecord.title)
            .limit(PER_GROUP)
        )
    ).all()
    sites = (
        await db.execute(
            select(Site)
            .where(or_(Site.name.ilike(pattern), Site.address.ilike(pattern)))
            .order_by(Site.name)
            .limit(PER_GROUP)
        )
    ).scalars()
    return {
        "records": [
            {"id": r.id, "title": r.title, "template": name, "template_id": r.template_id}
            for r, name in records
        ],
        "sites": [{"id": s.id, "name": s.name} for s in sites],
        "assets": found_assets,
        "networks": [{"id": n.id, "name": n.name, "cidr": str(n.cidr)} for n in networks],
        "services": [
            {"id": s.id, "name": s.name, "asset_id": s.asset_id, "asset_name": name, "url": s.url}
            for s, name in services
        ],
        "access": [
            {
                "id": r.id,
                "name": r.name,
                "asset_id": r.asset_id,
                "asset_name": name,
                "username": r.username,
            }
            for r, name in access
        ],
    }
