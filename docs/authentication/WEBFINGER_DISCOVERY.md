# WebFinger Issuer Discovery

(`sts.itlusions.com` or `--server <url>`). WebFinger discovery answers a different question:
given just an identifier (`user@partner-org.com`), which server/realm should itlc even talk to
in the first place? Only useful once more than one organization's Keycloak realm is in play.

## How it works

```bash
export ITLC_WEBFINGER_ENABLED=true
itlc login
```

That's the whole setup on a machine that already has git or a shell `EMAIL` configured -
`itlc login` auto-detects an identifier in this order, first non-empty one wins:

1. `--identifier` flag
2. `ITLC_IDENTIFIER` env var (itlc-specific, always takes priority over the rest below)
3. `git config user.email`
4. `EMAIL` env var (the long-standing Unix shell convention)
5. `GIT_AUTHOR_EMAIL` env var (git's own override, e.g. in CI/scripted contexts with no git
   config file to read)

and only even attempts discovery when none of `--realm`/`--keycloak-url` were given explicitly.
Nothing to type beyond the one env var for the common case.

`itlc.webfinger.discover_keycloak_url_and_realm("user@partner-org.com")` then does:

```
GET https://partner-org.com/.well-known/webfinger
    ?resource=acct:user@partner-org.com
    &rel=http://openid.net/specs/connect/1.0/issuer
```

- following the `rel` value OpenID Connect Discovery's own spec documents for WebFinger-based
  issuer lookup, not an ITlusions-invented convention.
- parses the response's `links` array for that `rel`'s `href` (the issuer URL, e.g.
  `https://sts.partner-org.com/realms/partner-org`)
- splits it into `(keycloak_url, realm)` the same shape `KeycloakClient(keycloak_url=, realm=)`
  already takes

## Fails safe, always

Every failure mode - the flag unset, no `@` in the identifier, the domain unreachable, a
non-200 response, a response with no matching `rel` link, malformed JSON - returns `None` from
`itlc.webfinger`, never raises. `KeycloakClient` falls through to exactly the same hardcoded
defaults (`https://sts.itlusions.com`, realm `itlusions`, or `KEYCLOAK_URL`/`KEYCLOAK_REALM` env
vars) it already had before this existed. Turning the flag off, or simply never passing an
identifier, reproduces today's behavior precisely.

## Why off by default

A single-realm setup (ITlusions' own, today) has nothing to discover - the hardcoded default
already points at the right place. This exists for the scenario [1.6 Offline root's "Scaling to
more than one cluster, and more than one kind of trust"](https://github.com/ITlusions/ITL.CertManager.CA/blob/main/docs/1-overview/1.6-offline-root.md)
describes: once `itlc` needs to talk to more than one organization's own realm (a cluster trust-
type, a provider, a partner), discovering which one from an identifier beats hardcoding a
growing list of server URLs.

## CA-certificate trust discovery

Same mechanism, answering a different question: not "which issuer", but "which CA cert(s)
should I trust for this org". Useful for establishing mTLS trust with a partner without an
emailed/Slacked PEM file, and for picking up a rotation automatically.

```bash
export ITLC_WEBFINGER_ENABLED=true
itlc trust fetch-ca --identifier user@itlusions.nl
```

Saves whatever's discovered to `~/.itl/trust/<label>.pem` (or `--out-dir`). Up to three labels
can come back, matching the rels itl.website's own `/.well-known/webfinger` currently
publishes:

| Label | Rel | Meaning |
|---|---|---|
| `current` | `https://itlusions.nl/rel/ca-cert` | Today's actual trust anchor - use this one unless told otherwise. |
| `offline-root` | `https://itlusions.nl/rel/ca-cert-offline-root` | A new offline root, published ahead of an upcoming rotation (see 1.6-offline-root.md's "Rotation" section) - not yet active. |
| `offline-subroot-chain` | `https://itlusions.nl/rel/ca-cert-offline-subroot-chain` | That offline root's matching sub-root chain. |

`itlc.webfinger.discover_ca_certs("user@partner-org.com")` is the programmatic entry point -
same identifier contract, same `ITLC_WEBFINGER_ENABLED` gate, same DNSSEC-validated
`_webfinger.<domain>` TXT fallback, and the same fail-safe guarantee (`None` on any failure,
never raises) as `discover_issuer()` above. An org that only publishes some of the three labels
just omits the rest from the result - never a partial failure.

### Installing a fetched cert into this machine's trust store

**This grants SYSTEM-WIDE TLS trust** - every application on the machine, not just `itlc`, will
trust anything signed under the installed certificate afterward. Only do this for a root you've
actually verified (e.g. against [itlusions.nl/trust-certificates](https://itlusions.nl/trust-certificates)
or an independently-confirmed fingerprint) - never solely because a WebFinger lookup claims it,
since WebFinger itself is just an unauthenticated HTTP response.

`fetch-ca` and `install-ca` are deliberately separate commands - fetching never installs
anything on its own:

```bash
itlc trust fetch-ca                 # downloads to ~/.itl/trust/*.pem, nothing trusted yet
itlc trust install-ca               # installs ~/.itl/trust/current.pem, after a confirmation prompt
itlc trust install-ca --label offline-root --yes   # explicit opt-in per label, skips the prompt
```

Verification rules:

- `fetch-ca` only fetches over `https`. Each certificate's SHA256 fingerprint is printed, and the certificate is saved as verified only if one of these holds: its fingerprint matches an expected value you pass with `--expect-sha256 LABEL=FINGERPRINT` (repeatable, for example `--expect-sha256 current=AB:CD:...`), or you confirm the fingerprint at the prompt (or pass `--yes` to accept without the prompt). A certificate whose fingerprint does not match `--expect-sha256` is never saved.
- `install-ca` installs only a certificate that has a verified record from `fetch-ca`. An unverified or missing record is refused.

Pinning the fingerprint you got from a separate, trusted channel is the safer option:

```bash
itlc trust fetch-ca --expect-sha256 current=AB:CD:EF:...   # saved as verified because it matches
itlc trust install-ca
```

Only `--label current` (today's actual active trust anchor) is the default - installing
`offline-root`/`offline-subroot-chain` ahead of their real cutover is a legitimate but separate,
deliberate choice, never something `install-ca` does automatically alongside `current`. Without
`--yes`, the command describes exactly what it's about to do and which store it affects, then
asks for confirmation (`click.confirm`, same pattern as this CLI's other consequential commands
like `tenant delete`/`resourcegroup delete`) before touching anything.

Platform handling (`itlc.webfinger.install_ca_cert`), always via the OS's own supported trust
tooling, never by writing trust-store internals directly:

| Platform | Mechanism |
|---|---|
| Linux (Debian/Ubuntu) | `sudo cp` into `/usr/local/share/ca-certificates/`, then `sudo update-ca-certificates` (idempotent) |
| Linux (RHEL/Fedora) | Used when `update-ca-certificates` isn't on `PATH`: `sudo cp` into `/etc/pki/ca-trust/source/anchors/`, then `sudo update-ca-trust` |
| macOS | `sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain` |
| Windows | `certutil -addstore -f "ROOT"` - requires an elevated (Administrator) prompt; a non-elevated invocation fails clearly with the exact manual command instead of a confusing access-denied error |
| Anything else | Fails clearly with the exact manual command to run instead of guessing |

A `sudo`/`certutil` failure (wrong password, no sudo rights, not elevated) surfaces the real
stderr and exits non-zero - never swallowed.
