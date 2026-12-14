"""Exit codes for itlc. Scripts can branch on these, so they are part of the CLI contract.

Keep in step with the table printed by 'itlc --help' (see EXIT_CODE_HELP).
"""

EXIT_OK = 0
EXIT_FAILURE = 1  # unexpected or unclassified failure, or a refused operation
EXIT_USAGE = 2  # bad arguments or options, or a required setting is missing (click's own code)
EXIT_NOT_FOUND = 3  # the requested resource, file or certificate does not exist
EXIT_AUTH = 4  # not logged in, or the token was rejected
EXIT_NETWORK = 5  # the API, Keycloak or a discovery endpoint could not be reached

EXIT_CODE_HELP = """\b
Exit codes:
    0  success
    1  failure (unexpected error, or an operation was refused)
    2  usage error (bad arguments, or a required setting is missing)
    3  not found (resource, file or certificate does not exist)
    4  auth error (not logged in, or the token was rejected)
    5  network error (API, Keycloak or discovery endpoint unreachable)"""
