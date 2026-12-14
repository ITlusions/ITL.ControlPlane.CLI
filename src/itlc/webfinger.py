"""Optional WebFinger (RFC 7033) issuer discovery - given an identifier like
"user@partner-org.com", look up that domain's own ".well-known/webfinger" endpoint for its
OpenID Connect issuer (per OpenID Connect Discovery's own documented WebFinger profile), instead
of itlc always pointing at ITlusions' own hardcoded sts.itlusions.com/itlusions realm.

Off by default, and fails safe: any problem (no flag, no identifier, network error, a malformed
or missing response) returns None, never raises - every caller falls back to the existing
hardcoded KeycloakClient defaults exactly as before. This only matters once more than one
organization's realm is in play (see the trust-type discussion in ITL.CertManager.CA's docs) -
for a single-realm setup it does nothing, by design.

Includes one itlc-specific extra, NOT part of RFC 7033: if the domain's own
".well-known/webfinger" isn't reachable (a domain that wants its real WebFinger discovery hosted
on a different, dedicated host - e.g. a "discovery.<domain>" service - rather than on the apex
domain itself), itlc falls back to a DNS TXT record at "_webfinger.<domain>" naming that real
host. This is NOT something other WebFinger clients understand or will ever look for - it only
helps itlc's own discovery, never breaks interop with anything else, since it's only consulted
after the standard lookup has already failed. Because a plain DNS answer can be spoofed
(cache poisoning, a compromised resolver), this fallback only trusts a TXT answer that a
DNSSEC-validating resolver has actually authenticated (the DNS response's own "AD" flag) - an
unsigned or unvalidated answer is treated exactly like "no TXT record exists".
"""

import logging
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlparse

import requests

ENABLED_ENV = "ITLC_WEBFINGER_ENABLED"
# Comma-separated extra hosts that discovery may use besides the identifier's own domain,
# e.g. "sts.itlusions.com" for "itlc@itlusions.nl". Used when a caller passes no allow-list.
ALLOWED_HOSTS_ENV = "ITLC_WEBFINGER_ALLOWED_HOSTS"
# Hosts that discovery may always use besides the identifier's own domain: the ITlusions
# Keycloak host that itlc@itlusions.nl resolves to. Extra hosts go in ALLOWED_HOSTS_ENV.
BUILTIN_ALLOWED_HOSTS = ("sts.itlusions.com",)
OIDC_ISSUER_REL = "http://openid.net/specs/connect/1.0/issuer"
REQUEST_TIMEOUT_SECONDS = 3

# CA-certificate trust discovery - the same WebFinger mechanism as OIDC_ISSUER_REL above, but
# answering "which CA cert(s) should I trust for this org" instead of "which issuer". Matches
# itl.website's src/base/routers/static.py exactly (not itlc-invented values). Three rels can
# come back during a rotation: "current" is today's actual trust anchor; the other two are a
# new offline root/sub-root chain published ALONGSIDE it during a deliberate overlap period
# (see ITL.CertManager.CA's 1.6-offline-root.md "Rotation" section) - trusting them early
# doesn't stop anything signed under "current" from still working.
CA_CERT_RELS = {
    "current": "https://itlusions.nl/rel/ca-cert",
    "offline-root": "https://itlusions.nl/rel/ca-cert-offline-root",
    "offline-subroot-chain": "https://itlusions.nl/rel/ca-cert-offline-subroot-chain",
}

# A public, DNSSEC-validating DoH resolver - used only for the itlc-specific TXT fallback
# below, never for the standard WebFinger lookup itself (which always talks to the target
# domain directly, exactly as RFC 7033 requires).
DOH_RESOLVER_URL = "https://cloudflare-dns.com/dns-query"
TXT_FALLBACK_LABEL = "_webfinger"

log = logging.getLogger("itlc.webfinger")


def is_enabled() -> bool:
    return os.getenv(ENABLED_ENV, "false").strip().lower() in ("1", "true", "yes")


def _fetch_webfinger_links(
    host: str, resource: str, rel: Optional[str] = OIDC_ISSUER_REL
) -> Optional[list]:
    """One RFC 7033 lookup against `host` for `resource` - returns the "links" array, or None
    on any failure. Never raises. `rel=None` omits the filter entirely (RFC 7033: omitting
    `rel` returns every link the server has for this resource) - used by CA-cert discovery
    below, which wants multiple rels back from a single request rather than one each.
    `discover_issuer`'s own call site is unchanged: it still passes OIDC_ISSUER_REL explicitly,
    so its request URL is byte-for-byte identical to before this was generalized."""
    url = f"https://{host}/.well-known/webfinger?resource={quote(resource)}"
    if rel is not None:
        url += f"&rel={quote(rel)}"
    try:
        response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
        if response.status_code != 200:
            return None
        return response.json().get("links", [])
    except (requests.RequestException, ValueError, AttributeError):
        return None


def allowed_hosts_from_env() -> list:
    return [h.strip() for h in os.getenv(ALLOWED_HOSTS_ENV, "").split(",") if h.strip()]


def host_allowed(host: Optional[str], domain: str, allowed_hosts=None) -> bool:
    """True when `host` is `domain` itself, a subdomain of it, or matches (or is under) an
    entry of `allowed_hosts`. Anything else is a foreign host and must be refused.
    The built-in ITlusions hosts (BUILTIN_ALLOWED_HOSTS) are always allowed. `allowed_hosts`
    adds to them; when the caller passes None, ITLC_WEBFINGER_ALLOWED_HOSTS is used."""
    host = (host or "").lower().rstrip(".")
    if not host:
        return False
    if allowed_hosts is None:
        allowed_hosts = allowed_hosts_from_env()
    for base in [domain, *BUILTIN_ALLOWED_HOSTS, *allowed_hosts]:
        base = (base or "").strip().lower().rstrip(".")
        if base and (host == base or host.endswith("." + base)):
            return True
    return False


def _https_host(href: Optional[str]) -> Optional[str]:
    """The hostname of an https URL, or None for anything else (plain http, no host)."""
    parsed = urlparse(href or "")
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    return parsed.hostname


def _issuer_from_links(links: list, domain: str, allowed_hosts=None) -> Optional[str]:
    for link in links or []:
        if link.get("rel") == OIDC_ISSUER_REL and link.get("href"):
            issuer = link["href"].rstrip("/")
            if host_allowed(_https_host(issuer), domain, allowed_hosts):
                return issuer
            log.warning("WebFinger: refusing issuer %s - host is not bound to %s", issuer, domain)
    return None


def _dnssec_validated_txt_host(domain: str) -> Optional[str]:
    """itlc-specific, non-RFC-7033 fallback: looks up a TXT record at
    "_webfinger.<domain>" naming an alternate host to retry the WebFinger lookup against -
    for a domain whose real discovery endpoint lives on a dedicated host rather than the
    apex domain. Only trusts the answer if a DNSSEC-validating resolver actually authenticated
    it (the response's own "AD" flag) - an unsigned or unvalidated TXT record is treated as if
    it didn't exist, since a plain DNS answer can otherwise be spoofed. Never raises."""
    try:
        response = requests.get(
            DOH_RESOLVER_URL,
            params={"name": f"{TXT_FALLBACK_LABEL}.{domain}", "type": "TXT", "do": "true"},
            headers={"accept": "application/dns-json"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if response.status_code != 200:
            return None
        data = response.json()
        if not data.get("AD"):
            # Either no DNSSEC on this zone, or the resolver couldn't validate the chain -
            # either way, this TXT answer is not trustworthy enough to redirect discovery to.
            return None
        for answer in data.get("Answer", []):
            if answer.get("type") != 16:  # TXT
                continue
            host = answer.get("data", "").strip().strip('"')
            if host:
                return host
    except (requests.RequestException, ValueError, AttributeError):
        return None
    return None


def _fallback_host_for(domain: str, allowed_hosts) -> Optional[str]:
    """The DNSSEC-validated TXT host, but only if it is bound to `domain` (or allow-listed).
    A foreign host named in the TXT record is refused, not followed."""
    fallback_host = _dnssec_validated_txt_host(domain)
    if not fallback_host:
        return None
    if not host_allowed(fallback_host, domain, allowed_hosts):
        log.warning(
            "WebFinger: refusing TXT fallback host %s - not bound to %s", fallback_host, domain
        )
        return None
    return fallback_host


def discover_issuer(identifier: str, allowed_hosts=None) -> Optional[str]:
    """Returns the discovered OIDC issuer URL for `identifier` (e.g. "user@example.com"), or
    None if WebFinger is disabled, the identifier doesn't look like an "acct" address, or the
    lookup fails or returns nothing usable. The issuer host and the TXT fallback host must be
    the identifier's domain, a subdomain of it, or listed in `allowed_hosts` (defaults to
    ITLC_WEBFINGER_ALLOWED_HOSTS); anything else is refused. Never raises."""
    if not is_enabled():
        return None
    if not identifier or "@" not in identifier:
        return None

    domain = identifier.rsplit("@", 1)[-1].strip()
    if not domain:
        return None

    resource = f"acct:{identifier}"

    links = _fetch_webfinger_links(domain, resource)
    issuer = _issuer_from_links(links, domain, allowed_hosts)
    if issuer:
        return issuer

    # Standard lookup on the domain itself didn't work - try the itlc-specific,
    # DNSSEC-validated TXT fallback before giving up to the caller's hardcoded defaults.
    fallback_host = _fallback_host_for(domain, allowed_hosts)
    if not fallback_host:
        return None

    log.warning(
        "WebFinger: %s had no usable .well-known/webfinger - using DNSSEC-validated "
        "_webfinger.%s TXT record, which points to %s (itlc-specific fallback, not RFC 7033)",
        domain, domain, fallback_host,
    )
    links = _fetch_webfinger_links(fallback_host, resource)
    return _issuer_from_links(links, domain, allowed_hosts)


def _ca_certs_from_links(links: list, domain: str, allowed_hosts=None) -> dict:
    """Maps whichever of CA_CERT_RELS' rels are present in `links` back to their human labels -
    e.g. {"current": "https://.../itl-root-ca.pem"}. Rels this org doesn't currently publish
    (or that the caller's `rel`-less request didn't include for some reason) are simply absent
    from the result, never an error - same fail-soft spirit as _issuer_from_links. An href that
    is not https, or whose host is not bound to `domain`, is dropped the same way."""
    by_rel = {link.get("rel"): link.get("href") for link in (links or [])}
    certs = {}
    for label, rel in CA_CERT_RELS.items():
        href = by_rel.get(rel)
        if not href:
            continue
        if host_allowed(_https_host(href), domain, allowed_hosts):
            certs[label] = href
        else:
            log.warning("WebFinger: dropping %s CA href %s - host is not bound to %s",
                        label, href, domain)
    return certs


def discover_ca_certs(identifier: str, allowed_hosts=None) -> Optional[dict]:
    """CA-certificate equivalent of discover_issuer() above - same identifier contract
    ("user@domain"), same ITLC_WEBFINGER_ENABLED gate, same DNSSEC-validated _webfinger.<domain>
    TXT fallback, same fail-safe guarantee (None on any failure, never raises). Returns a dict
    of whatever CA_CERT_RELS labels this org actually published (see _ca_certs_from_links) -
    never a partial exception, an empty/no-match result is just an empty-looking None like any
    other discovery failure. One HTTP request per attempt, not three: the lookup omits `rel`
    (rel=None) to get every link back at once, then filters client-side for the three known
    CA-cert rels - OIDC_ISSUER_REL is a separate concern and isn't looked up from here."""
    if not is_enabled():
        return None
    if not identifier or "@" not in identifier:
        return None

    domain = identifier.rsplit("@", 1)[-1].strip()
    if not domain:
        return None

    resource = f"acct:{identifier}"

    links = _fetch_webfinger_links(domain, resource, rel=None)
    certs = _ca_certs_from_links(links, domain, allowed_hosts)
    if certs:
        return certs

    fallback_host = _fallback_host_for(domain, allowed_hosts)
    if not fallback_host:
        return None

    log.warning(
        "WebFinger: %s had no usable .well-known/webfinger - using DNSSEC-validated "
        "_webfinger.%s TXT record, which points to %s (itlc-specific fallback, not RFC 7033)",
        domain, domain, fallback_host,
    )
    links = _fetch_webfinger_links(fallback_host, resource, rel=None)
    certs = _ca_certs_from_links(links, domain, allowed_hosts)
    return certs or None


def _is_windows_elevated() -> bool:
    """True only when actually running as Windows Administrator. False (never raises) on any
    platform/import error - callers must treat that as "assume not elevated", never "assume
    elevated", since ADDING a root CA to the machine-wide ROOT store without real admin rights
    just fails with an unhelpful access-denied error from certutil itself."""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 - best-effort elevation check only
        return False


def install_ca_cert(pem_path) -> tuple:
    """Installs the certificate at `pem_path` into the OS's machine-wide trust store - NOT
    something this module ever calls on its own; the CLI layer (itlc trust install-ca) is
    responsible for getting explicit, informed confirmation first, since this grants
    system-wide TLS trust to anything signed under this cert. Always shells out to the
    platform's own real trust-store tooling (update-ca-certificates / update-ca-trust /
    security / certutil) rather than writing trust-store internals directly - those tools are
    each platform's own supported way to do this and already handle format/indexing details
    this module shouldn't reimplement.

    Returns (success: bool, message: str) - never raises; a failure (missing tool, a
    subprocess error, no sudo, unsupported platform) comes back as (False, <what to do by
    hand>) rather than an exception, so the CLI can print it and exit non-zero cleanly."""
    pem_path = Path(pem_path)
    if not pem_path.is_file():
        return False, f"{pem_path} does not exist."

    system = platform.system()

    if system == "Linux":
        if shutil.which("update-ca-certificates"):
            dest = Path("/usr/local/share/ca-certificates") / (pem_path.stem + ".crt")
            cmds = [
                ["sudo", "cp", str(pem_path), str(dest)],
                ["sudo", "update-ca-certificates"],
            ]
        elif shutil.which("update-ca-trust"):
            dest = Path("/etc/pki/ca-trust/source/anchors") / (pem_path.stem + ".pem")
            cmds = [
                ["sudo", "cp", str(pem_path), str(dest)],
                ["sudo", "update-ca-trust"],
            ]
        else:
            return False, (
                "Neither update-ca-certificates (Debian/Ubuntu) nor update-ca-trust "
                "(RHEL/Fedora) found on PATH - install one of those packages, or trust this "
                f"cert manually for your distro's own CA tooling: {pem_path}"
            )
        for cmd in cmds:
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                return False, (
                    f"{' '.join(cmd)} failed: {result.stderr.strip() or result.stdout.strip()}"
                )
        return True, f"Installed via {cmds[-1][-1]} (idempotent - safe to re-run)."

    if system == "Darwin":
        cmd = [
            "sudo", "security", "add-trusted-cert", "-d", "-r", "trustRoot",
            "-k", "/Library/Keychains/System.keychain", str(pem_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            return False, (
                f"{' '.join(cmd)} failed: {result.stderr.strip() or result.stdout.strip()}"
            )
        return True, "Installed into the System keychain as a trusted root."

    if system == "Windows":
        if not _is_windows_elevated():
            return False, (
                "Adding to the machine-wide ROOT store needs an elevated (Administrator) "
                f"prompt - re-run this command from one, or install manually: "
                f'certutil -addstore -f "ROOT" "{pem_path}"'
            )
        cmd = ["certutil", "-addstore", "-f", "ROOT", str(pem_path)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            return False, (
                f"{' '.join(cmd)} failed: {result.stderr.strip() or result.stdout.strip()}"
            )
        return True, (
            "Installed into the machine ROOT certificate store "
            "(idempotent - safe to re-run)."
        )

    return False, (
        f"Unsupported platform {system!r} - no automated install path. Trust this cert "
        f"manually using your OS's own certificate tooling: {pem_path}"
    )


def discover_keycloak_url_and_realm(identifier: str, allowed_hosts=None) -> Optional[tuple]:
    """Splits a discovered issuer ("https://sts.example.com/realms/example") into
    (keycloak_url, realm) the same shape KeycloakClient already takes - Keycloak's own issuer
    URL always ends in "/realms/<realm>", so this does not guess at a different convention.
    None if discovery didn't produce something in that shape, or the issuer host is foreign."""
    issuer = discover_issuer(identifier, allowed_hosts)
    if not issuer or "/realms/" not in issuer:
        return None
    keycloak_url, _, realm = issuer.rpartition("/realms/")
    if not keycloak_url or not realm:
        return None
    return keycloak_url, realm
