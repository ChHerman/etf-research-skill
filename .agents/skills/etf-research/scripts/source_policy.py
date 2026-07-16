"""Conservative provenance checks for sources labelled as primary evidence.

The research workflow is intentionally offline-friendly, so it cannot prove that
the bytes behind a URL were actually inspected.  It can, however, refuse to
treat an arbitrary hostname as an issuer, index-provider, exchange, or regulator
merely because an overlay says ``tier: primary``.
"""

from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urlparse


PRIMARY_DOMAIN_ROLES: dict[str, frozenset[str]] = {
    # Index providers
    "csindex.com.cn": frozenset({"index_provider"}),
    "hsi.com.hk": frozenset({"index_provider"}),
    "hangseng.com": frozenset({"index_provider"}),
    "msci.com": frozenset({"index_provider"}),
    "spglobal.com": frozenset({"index_provider"}),
    "ftserussell.com": frozenset({"index_provider"}),
    "lseg.com": frozenset({"index_provider"}),
    "nasdaq.com": frozenset({"index_provider", "exchange"}),
    # Exchanges, disclosure repositories, and regulators
    "sse.com.cn": frozenset({"exchange", "index_provider"}),
    "szse.cn": frozenset({"exchange", "index_provider"}),
    "hkex.com.hk": frozenset({"exchange"}),
    "cninfo.com.cn": frozenset({"exchange"}),
    "sec.gov": frozenset({"regulator"}),
    "csrc.gov.cn": frozenset({"regulator"}),
    # Common ETF issuers used by the supported markets
    "vanguard.com": frozenset({"issuer"}),
    "ishares.com": frozenset({"issuer"}),
    "blackrock.com": frozenset({"issuer"}),
    "ssga.com": frozenset({"issuer"}),
    "spdrs.com": frozenset({"issuer"}),
    "kraneshares.com": frozenset({"issuer"}),
    "trackerfund.com.hk": frozenset({"issuer"}),
    "efunds.com.cn": frozenset({"issuer"}),
    "fullgoal.com.cn": frozenset({"issuer"}),
    "chinaamc.com": frozenset({"issuer"}),
    "harvestfund.com.cn": frozenset({"issuer"}),
    "bosera.com": frozenset({"issuer"}),
    # Primary company/government evidence is useful for industry analysis, but
    # does not satisfy the index/ETF product evidence gate.
    "stats.gov.cn": frozenset({"government"}),
    "cnnic.cn": frozenset({"government"}),
    "tencent.com": frozenset({"company"}),
    "alibabagroup.com": frozenset({"company"}),
    "pddholdings.com": frozenset({"company"}),
}

INDEX_EVIDENCE_ROLES = frozenset({"index_provider", "exchange", "regulator"})
FUND_EVIDENCE_ROLES = frozenset({"issuer", "exchange", "regulator"})


def source_hostname(source: Mapping[str, Any]) -> str:
    try:
        return (urlparse(str(source.get("url") or "")).hostname or "").casefold().rstrip(".")
    except ValueError:
        return ""


def source_roles(source: Mapping[str, Any]) -> frozenset[str]:
    host = source_hostname(source)
    roles: set[str] = set()
    for domain, domain_roles in PRIMARY_DOMAIN_ROLES.items():
        if host == domain or host.endswith(f".{domain}"):
            roles.update(domain_roles)
    return frozenset(roles)


def auditable_source(source: Mapping[str, Any]) -> bool:
    return bool(
        source.get("name")
        and str(source.get("url") or "").startswith(("https://", "http://"))
        and source.get("retrieved_at")
        and isinstance(source.get("fields"), list)
        and source.get("fields")
    )


def verified_primary_source(
    source: Mapping[str, Any], allowed_roles: frozenset[str] | None = None
) -> bool:
    """Return true only for an auditable HTTPS URL on a recognized official domain."""

    if source.get("tier") != "primary" or not auditable_source(source):
        return False
    if not str(source.get("url") or "").startswith("https://"):
        return False
    roles = source_roles(source)
    return bool(roles and (allowed_roles is None or roles.intersection(allowed_roles)))


def primary_verification_problem(source: Mapping[str, Any]) -> str | None:
    if source.get("tier") != "primary":
        return None
    if not auditable_source(source):
        return "primary source lacks auditable name/url/retrieved_at/fields"
    if not str(source.get("url") or "").startswith("https://"):
        return "primary source must use HTTPS"
    if not source_roles(source):
        return f"unrecognized official primary-source domain: {source_hostname(source) or 'missing host'}"
    return None
