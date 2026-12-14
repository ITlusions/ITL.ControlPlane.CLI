"""
ITL Control Plane API Client

Communicates EXCLUSIVELY with the ITL ControlPlane API Gateway.
The Gateway handles provider discovery, routing, and load balancing.

Uses ARM-style resource URLs as defined by Azure Resource Manager patterns.
Never connect directly to resource providers.

Errors are raised as typed exceptions (see errors.py); nothing is printed or swallowed here.
"""
import os
from typing import Any, Dict
from urllib.parse import urlparse

import requests

from .errors import NetworkError, check_response

# Well-known tenant GUID for the default "ITL" system tenant
# This is used for global/tenant-scoped resources (tenants, locations, management groups,
# subscriptions)
SYSTEM_TENANT_GUID = "00000000-0000-0000-0000-000000000001"

# HTTPS is required. Plain http is accepted only for a loopback host, and only when the user
# passes --insecure-local (which sets INSECURE_LOCAL_ENV for this process).
DEFAULT_API_URL = "https://localhost:8081"
INSECURE_LOCAL_ENV = "ITLC_ALLOW_INSECURE_LOCAL"
_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
REQUEST_TIMEOUT = 30


def validate_api_url(url: str) -> str:
    """Return the API URL without a trailing slash, or raise ValueError if it is not https."""
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.hostname:
        return url.rstrip("/")
    local_ok = os.getenv(INSECURE_LOCAL_ENV, "").strip().lower() in ("1", "true", "yes")
    if parsed.scheme == "http" and parsed.hostname in _LOOPBACK_HOSTS and local_ok:
        return url.rstrip("/")
    raise ValueError(
        f"API URL must use https:// (got {url!r}). For local development, pass "
        "--insecure-local with an http:// URL on localhost."
    )


class ControlPlaneClient:
    """
    Client for ITL ControlPlane API Gateway.

    The CLI communicates exclusively through the API Gateway.
    ARM-style URLs are used:
        /subscriptions/{sub}/resourceGroups/{rg}/providers/{namespace}/{type}/{name}

    For global resources (tenants, locations, subscriptions), the system tenant GUID is used.
    All subscription_ids must be valid UUIDs (GUIDs), not placeholder strings.
    Responses include both the GUID and human-readable names for resources.

    Failed calls raise ItlcError subclasses: AuthError (401/403), NotFoundError (404),
    NetworkError (unreachable), ApiError (anything else).
    """

    def __init__(self, base_url: str = None, access_token: str = None):
        """
        Initialize ControlPlaneClient.

        Args:
            base_url: API Gateway URL, https only (default: https://localhost:8081)
            access_token: Bearer token for authentication (from OIDC)
        """
        # ALWAYS use Gateway - no direct provider communication
        self.base_url = validate_api_url(
            base_url or os.getenv('CONTROLPLANE_API_URL', DEFAULT_API_URL)
        )
        # The token is never read from the environment; callers pass the keyring session token
        # (see credential_input.resolve_controlplane_token).
        self.access_token = access_token

        self.headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }

        if self.access_token:
            self.headers['Authorization'] = f'Bearer {self.access_token}'

        # Use system tenant GUID for global resources (not placeholder strings)
        # All subscriptions must be real UUIDs for Azure compliance
        self.default_subscription = SYSTEM_TENANT_GUID
        self.default_resource_group = 'default'

    def set_token(self, access_token: str):
        """Update the authorization token"""
        self.access_token = access_token
        if access_token:
            self.headers['Authorization'] = f'Bearer {self.access_token}'

    # ==================== HTTP HELPERS ====================

    def _send(self, method: str, url: str, **kwargs) -> requests.Response:
        """Send a request. Connection failures and timeouts become NetworkError."""
        kwargs.setdefault('headers', self.headers)
        kwargs.setdefault('timeout', REQUEST_TIMEOUT)
        try:
            return requests.request(method, url, **kwargs)
        except requests.exceptions.RequestException as exc:
            raise NetworkError(f"Cannot reach the API at {self.base_url}: {exc}") from exc

    def _collection_url(self, *parts: str) -> str:
        """Build an ARM-style URL under the system subscription and default resource group."""
        base = (f"{self.base_url}/subscriptions/{self.default_subscription}/"
                f"resourceGroups/{self.default_resource_group}/providers/ITL.Core")
        return "/".join([base, *parts])

    # ==================== HEALTH & INFO ====================

    def health(self) -> bool:
        """Check API health. A probe, so it returns False instead of raising."""
        try:
            response = requests.get(f"{self.base_url}/health", headers=self.headers, timeout=10)
            return response.status_code == 200
        except requests.exceptions.RequestException:
            return False

    def get_openapi_spec(self) -> Dict:
        """Get OpenAPI specification"""
        response = self._send('GET', f"{self.base_url}/openapi.json", timeout=10)
        return check_response(response, "fetch the OpenAPI spec").json()

    # ==================== TENANTS ====================

    def create_tenant(self,
                      name: str,
                      display_name: str = None,
                      domain: str = None,
                      location: str = 'global',
                      tags: Dict[str, str] = None,
                      properties: Dict[str, Any] = None) -> Dict:
        """
        Create a tenant via API Gateway (ARM-style endpoint).

        Tenants are global resources, so we use placeholder subscription/resourceGroup.

        Args:
            name: Tenant name (unique identifier)
            display_name: User-friendly display name
            domain: Tenant domain
            location: Location (defaults to 'global')
            tags: Optional tags dictionary
            properties: Optional additional properties

        Returns:
            Created tenant object. Raises ItlcError on failure.
        """
        # PUT /subscriptions/{sub}/resourceGroups/{rg}/providers/ITL.Core/tenants/{name}
        url = self._collection_url('tenants', name)

        payload = {
            'name': name,
            'location': location,
            'properties': {}
        }

        if display_name:
            payload['properties']['displayName'] = display_name
        if domain:
            payload['properties']['domain'] = domain
        if properties:
            payload['properties'].update(properties)
        if tags:
            payload['tags'] = tags

        response = self._send('PUT', url, json=payload)
        return check_response(response, f"create tenant '{name}'").json()

    def list_tenants(self) -> Dict:
        """List all tenants via API Gateway"""
        response = self._send('GET', self._collection_url('tenants'))
        return check_response(response, "list tenants").json()

    def get_tenant(self, tenant_id: str) -> Dict:
        """Get specific tenant via API Gateway"""
        response = self._send('GET', self._collection_url('tenants', tenant_id))
        return check_response(
            response, f"get tenant '{tenant_id}'",
            not_found=f"Tenant '{tenant_id}' not found",
        ).json()

    def delete_tenant(self, tenant_id: str) -> bool:
        """Delete tenant via API Gateway. Returns True on success."""
        response = self._send('DELETE', self._collection_url('tenants', tenant_id))
        check_response(response, f"delete tenant '{tenant_id}'",
                       not_found=f"Tenant '{tenant_id}' not found")
        return True

    # ==================== SUBSCRIPTIONS ====================

    def create_subscription(self,
                            name: str,
                            display_name: str = None,
                            tenant_id: str = None,
                            management_group_id: str = None,
                            state: str = 'Enabled',
                            location: str = 'westeurope',
                            tags: Dict[str, str] = None,
                            properties: Dict[str, Any] = None) -> Dict:
        """
        Create a subscription via API Gateway (ARM-style endpoint).

        Args:
            name: Subscription name (unique identifier)
            display_name: User-friendly display name
            tenant_id: Parent tenant ID (optional)
            management_group_id: Parent management group ID (optional)
            state: Subscription state (Enabled, Disabled, Deleted)
            location: Azure location
            tags: Optional tags dictionary
            properties: Optional additional properties

        Returns:
            Created subscription object. Raises ItlcError on failure.
        """
        # PUT /{...}/providers/ITL.Core/subscriptions/{name}
        url = self._collection_url('subscriptions', name)

        payload = {
            'name': name,
            'location': location,
            'properties': {}
        }

        if display_name:
            payload['properties']['displayName'] = display_name
        if tenant_id:
            payload['properties']['tenantId'] = tenant_id
        if management_group_id:
            payload['properties']['managementGroupId'] = management_group_id

        payload['properties']['state'] = state

        if properties:
            payload['properties'].update(properties)
        if tags:
            payload['tags'] = tags

        response = self._send('PUT', url, json=payload)
        return check_response(response, f"create subscription '{name}'").json()

    def list_subscriptions(self, tenant_id: str = None) -> Dict:
        """List all subscriptions, optionally filtered by tenant"""
        params = {}
        if tenant_id:
            params['tenantId'] = tenant_id
        response = self._send('GET', self._collection_url('subscriptions'), params=params)
        return check_response(response, "list subscriptions").json()

    def get_subscription(self, subscription_id: str) -> Dict:
        """Get specific subscription"""
        response = self._send('GET', self._collection_url('subscriptions', subscription_id))
        return check_response(
            response, f"get subscription '{subscription_id}'",
            not_found=f"Subscription '{subscription_id}' not found",
        ).json()

    def delete_subscription(self, subscription_id: str) -> bool:
        """Delete subscription. Returns True on success."""
        response = self._send('DELETE', self._collection_url('subscriptions', subscription_id))
        check_response(response, f"delete subscription '{subscription_id}'",
                       not_found=f"Subscription '{subscription_id}' not found")
        return True

    # ==================== LOCATIONS ====================

    def list_locations(self) -> Dict:
        """List available locations via API Gateway"""
        response = self._send('GET', self._collection_url('locations'))
        return check_response(response, "list locations").json()

    def get_location(self, location_name: str) -> Dict:
        """Get specific location details"""
        response = self._send('GET', self._collection_url('locations', location_name))
        return check_response(
            response, f"get location '{location_name}'",
            not_found=f"Location '{location_name}' not found",
        ).json()

    def create_location(self,
                        name: str,
                        display_name: str = None,
                        region: str = None,
                        location_type: str = 'Region',
                        latitude: str = None,
                        longitude: str = None,
                        properties: Dict[str, Any] = None) -> Dict:
        """
        Create a new location.

        Args:
            name: Location name (e.g., 'apeldoorn', 'kpn-dc01')
            display_name: User-friendly display name
            region: Region name (e.g., 'Netherlands')
            location_type: Type of location ('Region', 'EdgeZone', 'DataCenter')
            latitude: Geographic latitude
            longitude: Geographic longitude
            properties: Additional properties

        Returns:
            Created location object. Raises ItlcError on failure.
        """
        # POST to collection URL (without resource name in URL)
        url = self._collection_url('locations')

        # Build body properties
        body_props = properties.copy() if properties else {}
        if display_name:
            body_props['display_name'] = display_name
        if region:
            body_props['region'] = region
        if location_type:
            body_props['location_type'] = location_type
        if latitude:
            body_props['latitude'] = latitude
        if longitude:
            body_props['longitude'] = longitude

        # ResourceRequest requires these fields
        payload = {
            'subscription_id': self.default_subscription,
            'resource_group': self.default_resource_group,
            'resource_type': 'locations',
            'resource_name': name,
            'location': 'global',
            'body': body_props
        }

        response = self._send('POST', url, json=payload)
        return check_response(
            response, f"create location '{name}'",
            conflict=f"Location '{name}' already exists",
        ).json()

    def delete_location(self, location_name: str) -> bool:
        """Delete a location. Returns True on success."""
        response = self._send('DELETE', self._collection_url('locations', location_name))
        check_response(response, f"delete location '{location_name}'",
                       not_found=f"Location '{location_name}' not found")
        return True

    # ==================== MANAGEMENT GROUPS ====================

    def create_management_group(self,
                                name: str,
                                display_name: str = None,
                                parent_id: str = None,
                                tenant_id: str = None,
                                properties: Dict[str, Any] = None) -> Dict:
        """
        Create a management group.

        Args:
            name: Management group name
            display_name: User-friendly display name
            parent_id: Parent management group ID
            tenant_id: Associated tenant ID
            properties: Additional properties

        Returns:
            Created management group object. Raises ItlcError on failure.
        """
        # POST to collection URL (without resource name in URL)
        url = self._collection_url('managementgroups')

        # Build body properties
        body_props = properties.copy() if properties else {}
        if display_name:
            body_props['displayName'] = display_name
        if parent_id:
            body_props['parent_id'] = parent_id
        if tenant_id:
            body_props['tenant_id'] = tenant_id

        # ResourceRequest requires these fields
        payload = {
            'subscription_id': self.default_subscription,
            'resource_group': self.default_resource_group,
            'resource_type': 'managementgroups',
            'resource_name': name,
            'location': 'global',
            'body': body_props
        }

        response = self._send('POST', url, json=payload)
        return check_response(
            response, f"create management group '{name}'",
            conflict=f"Management group '{name}' already exists",
        ).json()

    def list_management_groups(self, tenant_id: str = None) -> Dict:
        """List management groups"""
        response = self._send('GET', self._collection_url('managementgroups'))
        return check_response(response, "list management groups").json()

    def get_management_group(self, name: str) -> Dict:
        """Get specific management group"""
        response = self._send('GET', self._collection_url('managementgroups', name))
        return check_response(
            response, f"get management group '{name}'",
            not_found=f"Management group '{name}' not found",
        ).json()

    def delete_management_group(self, name: str) -> bool:
        """Delete a management group. Returns True on success."""
        response = self._send('DELETE', self._collection_url('managementgroups', name))
        check_response(response, f"delete management group '{name}'",
                       not_found=f"Management group '{name}' not found")
        return True

    def list_extended_locations(self) -> Dict:
        """List extended locations (custom locations)"""
        response = self._send('GET', self._collection_url('extendedlocations'))
        return check_response(response, "list extended locations").json()

    # ==================== RESOURCE GROUPS ====================

    def create_resource_group(self,
                              name: str,
                              subscription_id: str,
                              location: str,
                              managed_by: str = None,
                              tenant_id: str = None,
                              tags: Dict[str, str] = None,
                              properties: Dict[str, Any] = None) -> Dict:
        """
        Create a resource group via ARM-style endpoint.

        Args:
            name: Resource group name (unique within subscription)
            subscription_id: Parent subscription ID
            location: Azure location
            managed_by: Managed by resource ID (optional)
            tenant_id: Direct tenant ID for tenant linking (optional)
            tags: Optional tags dictionary
            properties: Optional additional properties

        Returns:
            Created resource group object. Raises ItlcError on failure.
        """
        payload = {
            'name': name,
            'location': location,
            'properties': properties or {}
        }

        if managed_by:
            payload['properties']['managedBy'] = managed_by
        if tenant_id:
            payload['properties']['tenant_id'] = tenant_id
        if tags:
            payload['tags'] = tags

        # ARM-style endpoint: /subscriptions/{id}/resourceGroups/{name}
        response = self._send(
            'PUT', f"{self.base_url}/subscriptions/{subscription_id}/resourceGroups/{name}",
            json=payload,
        )
        return check_response(
            response, f"create resource group '{name}'",
            conflict=f"Resource group '{name}' already exists in subscription {subscription_id}",
        ).json()

    def get_resource_group(self, subscription_id: str, name: str) -> Dict:
        """Get a resource group from a subscription"""
        response = self._send(
            'GET', f"{self.base_url}/subscriptions/{subscription_id}/resourceGroups/{name}"
        )
        return check_response(
            response, f"get resource group '{name}'",
            not_found=f"Resource group '{name}' not found in subscription {subscription_id}",
        ).json()

    def list_resource_groups(self, subscription_id: str = None) -> Dict:
        """
        List resource groups, optionally filtered by subscription.

        Args:
            subscription_id: Optional subscription ID to filter by

        Returns:
            Dictionary with resource groups list
        """
        if subscription_id:
            url = f"{self.base_url}/subscriptions/{subscription_id}/resourceGroups"
        else:
            url = f"{self.base_url}/providers/ITL.Core/resourcegroups"
        response = self._send('GET', url)
        return check_response(response, "list resource groups").json()

    def delete_resource_group(self, subscription_id: str, name: str) -> bool:
        """
        Delete a resource group from a subscription. Returns True on success.

        Args:
            subscription_id: Subscription ID
            name: Resource group name
        """
        response = self._send(
            'DELETE', f"{self.base_url}/subscriptions/{subscription_id}/resourceGroups/{name}"
        )
        check_response(response, f"delete resource group '{name}'",
                       not_found=f"Resource group '{name}' not found in subscription "
                                 f"{subscription_id}")
        return True

    # ==================== DEPLOYMENTS ====================

    @staticmethod
    def _query(subscription_id: str = None, resource_group: str = None) -> str:
        params = []
        if subscription_id:
            params.append(f"subscription_id={subscription_id}")
        if resource_group:
            params.append(f"resource_group={resource_group}")
        return "?" + "&".join(params) if params else ""

    def list_deployments(
        self, subscription_id: str = None, resource_group: str = None
    ) -> Dict:
        """List deployments"""
        url = f"{self.base_url}/deployments{self._query(subscription_id, resource_group)}"
        response = self._send('GET', url)
        return check_response(response, "list deployments").json()

    def create_deployment(self,
                          subscription_id: str,
                          resource_group: str,
                          resource_name: str,
                          deployment_body: Dict[str, Any],
                          location: str = 'global') -> Dict:
        """Create a deployment"""
        payload = {
            'subscription_id': subscription_id,
            'resource_group': resource_group,
            'resource_name': resource_name,
            'resource_type': 'deployments',
            'location': location,
            'body': deployment_body
        }
        response = self._send('POST', f"{self.base_url}/deployments", json=payload)
        return check_response(response, "create deployment").json()

    def get_deployment(
        self, deployment_name: str, subscription_id: str = None, resource_group: str = None
    ) -> Dict:
        """Get specific deployment"""
        url = (f"{self.base_url}/deployments/{deployment_name}"
               f"{self._query(subscription_id, resource_group)}")
        response = self._send('GET', url)
        return check_response(
            response, f"get deployment '{deployment_name}'",
            not_found=f"Deployment '{deployment_name}' not found",
        ).json()

    def delete_deployment(
        self, deployment_name: str, subscription_id: str = None, resource_group: str = None
    ) -> bool:
        """Delete deployment. Returns True on success."""
        url = (f"{self.base_url}/deployments/{deployment_name}"
               f"{self._query(subscription_id, resource_group)}")
        response = self._send('DELETE', url)
        check_response(response, f"delete deployment '{deployment_name}'",
                       not_found=f"Deployment '{deployment_name}' not found")
        return True
