"""Optional WebFinger (RFC 7033) issuer discovery - given an identifier like
"user@partner-org.com", look up that domain's own ".well-known/webfinger" endpoint for its
OpenID Connect issuer (per OpenID Connect Discovery's own documented WebFinger profile), instead
of itlc always pointing at ITlusions' own hardcoded sts.itlusions.com/itlusions realm.

Off by default, and fails safe: any problem (no flag, no identifier, network error, a malformed
or missing response) returns None, never raises - every caller falls back to the existing
hardcoded KeycloakClient defaults exactly as before. This only matters once more than one
organization's realm is in play (see the trust-type discussion in ITL.CertManager.CA's docs) -
for a single-realm setup it does nothing, by design.
"""

import os
from typing import Optional
from urllib.parse import quote

import requests

ENABLED_ENV = "ITLC_WEBFINGER_ENABLED"
OIDC_ISSUER_REL = "http://openid.net/specs/connect/1.0/issuer"
REQUEST_TIMEOUT_SECONDS = 3


def is_enabled() -> bool:
    return os.getenv(ENABLED_ENV, "false").strip().lower() in ("1", "true", "yes")


def discover_issuer(identifier: str) -> Optional[str]:
    """Returns the discovered OIDC issuer URL for `identifier` (e.g. "user@example.com"), or
    None if WebFinger is disabled, the identifier doesn't look like an "acct" address, or the
    lookup fails or returns nothing usable. Never raises."""
    if not is_enabled():
        return None
    if not identifier or "@" not in identifier:
        return None

    domain = identifier.rsplit("@", 1)[-1].strip()
    if not domain:
        return None

    resource = f"acct:{identifier}"
    url = (
        f"https://{domain}/.well-known/webfinger"
        f"?resource={quote(resource)}&rel={quote(OIDC_ISSUER_REL)}"
    )

    try:
        response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
        if response.status_code != 200:
            return None
        links = response.json().get("links", [])
        for link in links:
            if link.get("rel") == OIDC_ISSUER_REL and link.get("href"):
                return link["href"].rstrip("/")
    except (requests.RequestException, ValueError, KeyError, AttributeError):
        return None
    return None


def discover_keycloak_url_and_realm(identifier: str) -> Optional[tuple]:
    """Splits a discovered issuer ("https://sts.example.com/realms/example") into
    (keycloak_url, realm) the same shape KeycloakClient already takes - Keycloak's own issuer
    URL always ends in "/realms/<realm>", so this does not guess at a different convention.
    None if discovery didn't produce something in that shape."""
    issuer = discover_issuer(identifier)
    if not issuer or "/realms/" not in issuer:
        return None
    keycloak_url, _, realm = issuer.rpartition("/realms/")
    if not keycloak_url or not realm:
        return None
    return keycloak_url, realm
