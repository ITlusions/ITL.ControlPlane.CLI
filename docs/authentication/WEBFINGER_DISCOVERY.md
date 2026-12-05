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
