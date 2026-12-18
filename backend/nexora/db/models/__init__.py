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
from nexora.db.models.docs import AccessRef, AccessSecret, AssetDoc, Service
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
from nexora.db.models.knowledge import DocRecord, DocRecordSecret, DocTemplate, Site
from nexora.db.models.netdev import InterfaceLink, NetworkClient, SnmpProfile, SnmpTarget
from nexora.db.models.report import Report
from nexora.db.models.ssh import AssetPackage, SshIdentity, SshTarget
from nexora.db.models.topology import TopologyEdge

__all__ = [
    "AccessRef",
    "AccessSecret",
    "AppSetting",
    "Asset",
    "AssetDoc",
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
    "DocRecord",
    "DocRecordSecret",
    "DocTemplate",
    "IdentityKind",
    "Interface",
    "InterfaceLink",
    "IpAddress",
    "Job",
    "JobLog",
    "JobSchedule",
    "JobStatus",
    "Network",
    "NetworkClient",
    "RecordSource",
    "RecoveryCode",
    "Report",
    "Role",
    "RunStatus",
    "Secret",
    "Service",
    "Site",
    "SnmpProfile",
    "SnmpTarget",
    "SourceKind",
    "SshIdentity",
    "SshTarget",
    "TlsMode",
    "TopologyEdge",
    "User",
    "WorkerHeartbeat",
]
