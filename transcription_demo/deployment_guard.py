"""Fail closed unless an existing App Service has private ingress and authentication."""

import os
import re
from urllib.parse import quote

import httpx
from azure.identity import DefaultAzureCredential


def validate_site(site: dict, auth: dict, config: dict, plan: dict) -> None:
    properties = site.get("properties") or {}
    if properties.get("publicNetworkAccess") != "Disabled" or properties.get("httpsOnly") is not True:
        raise ValueError("The App Service must disable public network access and require HTTPS.")
    site_config = config.get("properties") or {}
    runtime = re.fullmatch(r"PYTHON\|(\d+)\.(\d+)", (site_config.get("linuxFxVersion") or "").upper())
    if (
        "linux" not in (site.get("kind") or "").lower()
        or runtime is None
        or tuple(map(int, runtime.groups())) < (3, 11)
    ):
        raise ValueError("The App Service must use Linux Python 3.11 or later.")
    if site_config.get("appCommandLine") != (
        "python -m uvicorn transcription_demo.app:app --host 0.0.0.0 --port 8000 "
        "--workers 1 --ws-max-size 4096 --ws-max-queue 16"
    ):
        raise ValueError("The App Service must use the documented startup command.")
    if (site_config.get("webSocketsEnabled") is not True
            or site_config.get("numberOfWorkers") != 1
            or (plan.get("sku") or {}).get("capacity") != 1
            or (plan.get("properties") or {}).get("elasticScaleEnabled") is True):
        raise ValueError("Live audio requires WebSockets and exactly one non-elastic App Service instance.")
    auth_properties = auth.get("properties") or {}
    platform = auth_properties.get("platform") or {}
    validation = auth_properties.get("globalValidation") or {}
    providers = auth_properties.get("identityProviders") or {}
    if (
        platform.get("enabled") is not True
        or platform.get("configFilePath")
        or validation.get("requireAuthentication") is not True
        or validation.get("unauthenticatedClientAction") not in ("RedirectToLoginPage", "Return401", "Return403")
        or validation.get("excludedPaths")
        or not any(isinstance(provider, dict) and provider.get("enabled") is True for provider in providers.values())
    ):
        raise ValueError("App Service authentication must be enabled and required for all application paths.")


def main() -> None:
    names = ("AZURE_SUBSCRIPTION_ID", "AZURE_APP_SERVICE_RESOURCE_GROUP", "AZURE_APP_SERVICE_NAME")
    missing = [name for name in names if not os.environ.get(name)]
    if missing:
        raise ValueError(f"Missing deployment settings: {', '.join(missing)}")
    subscription, group, name = (quote(os.environ[key], safe="") for key in names)
    site_url = (
        f"https://management.azure.com/subscriptions/{subscription}/resourceGroups/{group}"
        f"/providers/Microsoft.Web/sites/{name}"
    )
    credential = DefaultAzureCredential()
    try:
        token = credential.get_token("https://management.azure.com/.default").token
        with httpx.Client(timeout=15, headers={"Authorization": f"Bearer {token}"}) as client:
            site = client.get(site_url, params={"api-version": "2023-12-01"})
            site.raise_for_status()
            auth = client.get(f"{site_url}/config/authsettingsV2", params={"api-version": "2023-12-01"})
            auth.raise_for_status()
            config = client.get(f"{site_url}/config/web", params={"api-version": "2023-12-01"})
            config.raise_for_status()
            site_data = site.json()
            plan_id = (site_data.get("properties") or {}).get("serverFarmId", "")
            if not re.fullmatch(r"/subscriptions/[^/]+/resourceGroups/[^/]+/providers/Microsoft\.Web/serverfarms/[^/]+",
                                plan_id, re.IGNORECASE):
                raise ValueError("The App Service plan resource ID is missing or invalid.")
            plan = client.get(f"https://management.azure.com{plan_id}", params={"api-version": "2023-12-01"})
            plan.raise_for_status()
            validate_site(site_data, auth.json(), config.json(), plan.json())
    finally:
        credential.close()


if __name__ == "__main__":
    main()
