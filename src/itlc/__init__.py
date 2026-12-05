"""
ITL Control Plane CLI
Unified management tool for the ITL Control Plane platform.
"""

__version__ = "2.0.0"
__author__ = "ITlusions"
__description__ = "ITL Control Plane Unified CLI"

from .keycloak_client import KeycloakClient
from .kubectl_oidc_setup import KubectlOIDCSetup
from .oidc_auth import get_oidc_token, output_credential
from .server_onboarding import ServerOnboardingClient

__all__ = [
    "KeycloakClient",
    "ControlPlaneClient",
    "ServerOnboardingClient",
    "KubectlOIDCSetup",
    "get_oidc_token",
    "output_credential",
]

