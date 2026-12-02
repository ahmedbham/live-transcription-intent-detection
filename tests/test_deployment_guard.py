import copy
import unittest

from transcription_demo.deployment_guard import validate_site


class DeploymentGuardTests(unittest.TestCase):
    def setUp(self):
        self.site = {"kind": "app,linux", "properties": {"publicNetworkAccess": "Disabled", "httpsOnly": True}}
        self.auth = {"properties": {"platform": {"enabled": True},
                                    "globalValidation": {"requireAuthentication": True,
                                                         "unauthenticatedClientAction": "Return401"},
                                    "identityProviders": {"azureActiveDirectory": {"enabled": True}}}}
        self.config = {"properties": {
            "linuxFxVersion": "PYTHON|3.12",
            "appCommandLine": ("python -m uvicorn transcription_demo.app:app --host 0.0.0.0 --port 8000 "
                               "--workers 1 --ws-max-size 4096 --ws-max-queue 16"),
            "webSocketsEnabled": True, "numberOfWorkers": 1,
        }}
        self.plan = {"sku": {"capacity": 1}, "properties": {"elasticScaleEnabled": False}}

    def test_accepts_private_authenticated_linux_app(self):
        validate_site(self.site, self.auth, self.config, self.plan)

    def test_rejects_multiple_instances_and_disabled_websockets(self):
        for field, value in (("webSocketsEnabled", False), ("numberOfWorkers", 2)):
            config = copy.deepcopy(self.config)
            config["properties"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_site(self.site, self.auth, config, self.plan)
        for key, value in (("capacity", 2), ("capacity", None)):
            plan = copy.deepcopy(self.plan)
            plan["sku"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                validate_site(self.site, self.auth, self.config, plan)
        plan = copy.deepcopy(self.plan)
        plan["properties"]["elasticScaleEnabled"] = True
        with self.assertRaises(ValueError):
            validate_site(self.site, self.auth, self.config, plan)
        config = copy.deepcopy(self.config)
        config["properties"]["appCommandLine"] = config["properties"]["appCommandLine"].replace("--workers 1", "--workers 2")
        with self.assertRaises(ValueError):
            validate_site(self.site, self.auth, config, self.plan)

    def test_rejects_public_or_insecure_site(self):
        for key, value in (("publicNetworkAccess", "Enabled"), ("httpsOnly", False)):
            site = copy.deepcopy(self.site)
            site["properties"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_site(site, self.auth, self.config, self.plan)

    def test_rejects_anonymous_and_excluded_paths(self):
        for key, value in (("requireAuthentication", False), ("excludedPaths", ["/run"])):
            auth = copy.deepcopy(self.auth)
            auth["properties"]["globalValidation"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_site(self.site, auth, self.config, self.plan)

    def test_rejects_disabled_or_missing_authentication_provider(self):
        auth = copy.deepcopy(self.auth)
        auth["properties"]["identityProviders"]["azureActiveDirectory"]["enabled"] = False
        with self.assertRaises(ValueError):
            validate_site(self.site, auth, self.config, self.plan)

    def test_rejects_external_auth_config_or_unexpected_runtime(self):
        auth = copy.deepcopy(self.auth)
        auth["properties"]["platform"]["configFilePath"] = "/custom-auth.json"
        with self.assertRaises(ValueError):
            validate_site(self.site, auth, self.config, self.plan)
        config = copy.deepcopy(self.config)
        config["properties"]["linuxFxVersion"] = "DOCKER|image"
        with self.assertRaises(ValueError):
            validate_site(self.site, self.auth, config, self.plan)
        config["properties"]["linuxFxVersion"] = "PYTHON|3.10"
        with self.assertRaises(ValueError):
            validate_site(self.site, self.auth, config, self.plan)
