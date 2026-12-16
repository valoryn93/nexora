"""Alle ORM-Modelle. Der Import hier registriert sie in ``Base.metadata``."""

from nexora.db.models.app_setting import AppSetting
from nexora.db.models.auth import AuditEvent, AuthSession, RecoveryCode, Role, Secret, User
from nexora.db.models.discovery import (
    CandidateStatus,
    DiscoveryCandidate,
    DiscoverySource,
    RunStatus,
    SourceKind,
    TlsMode,
)
from nexora.db.models.inventory import (
    Asset,
    AssetFact,
    AssetIdentity,
    AssetStatus,
    AssetType,
    ChangeEvent,
    IdentityKind,
    Interface,
    IpAddress,
    Network,
    RecordSource,
)
from nexora.db.models.jobs import Job, JobLog, JobSchedule, JobStatus, WorkerHeartbeat
from nexora.db.models.ssh import AssetPackage, SshIdentity, SshTarget

__all__ = [
    "AppSetting",
    "Asset",
    "AssetFact",
    "AssetIdentity",
    "AssetPackage",
    "AssetStatus",
    "AssetType",
    "AuditEvent",
    "AuthSession",
    "CandidateStatus",
    "ChangeEvent",
    "DiscoveryCandidate",
    "DiscoverySource",
    "IdentityKind",
    "Interface",
    "IpAddress",
    "Job",
    "JobLog",
    "JobSchedule",
    "JobStatus",
    "Network",
    "RecordSource",
    "RecoveryCode",
    "Role",
    "RunStatus",
    "Secret",
    "SourceKind",
    "SshIdentity",
    "SshTarget",
    "TlsMode",
    "User",
    "WorkerHeartbeat",
]
