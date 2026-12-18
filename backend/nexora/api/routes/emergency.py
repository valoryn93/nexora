"""Notfallexport (verschlüsseltes Archiv mit allen Geheimnissen)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Request, Response
from pydantic import StringConstraints

from nexora.api.deps import AdminPrincipal, Db
from nexora.api.schemas import Input
from nexora.emergency import export
from nexora.services.secrets import SecretStore

router = APIRouter(tags=["emergency"])

Secret = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class EmergencyIn(Input):
    # Erneute Anmeldung: der Export enthält alle Passwörter
    login_password: Secret
    passphrase: Secret
    passphrase_repeat: Secret


@router.post(
    "/emergency-export",
    response_class=Response,
    responses={200: {"content": {"application/x-7z-compressed": {}}}},
)
async def emergency_export(
    body: EmergencyIn, principal: AdminPrincipal, db: Db, request: Request
) -> Response:
    """Nur Admins mit dem Recht „Passwörter abrufen“; jeder Export steht im Audit-Log."""
    store: SecretStore = request.app.state.secret_store
    name, archive = await export.build(
        db,
        principal.user,
        store,
        login_password=body.login_password,
        passphrase=body.passphrase,
        passphrase_repeat=body.passphrase_repeat,
    )
    return Response(
        content=archive,
        media_type="application/x-7z-compressed",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )
