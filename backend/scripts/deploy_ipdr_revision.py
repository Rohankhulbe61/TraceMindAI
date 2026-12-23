"""Update only Container Apps secrets and the revision template via ARM."""
import json
import os
import subprocess
import time
import urllib.request
import urllib.error

PROVIDERS = {
    "ABUSEIPDB_API_KEY": "abuseipdb-api-key",
    "VIRUSTOTAL_API_KEY": "virustotal-api-key",
    "IPINFO_TOKEN": "ipinfo-token",
    "MAPTILER_API_KEY": "maptiler-api-key",
}


def main():
    for name in PROVIDERS:
        if not os.environ.get(name):
            raise RuntimeError("Missing GitHub secret " + name)
    token = json.loads(subprocess.check_output([
        "az", "account", "get-access-token", "--resource",
        "https://management.azure.com/", "-o", "json"
    ]))["accessToken"]
    root = ("https://management.azure.com/subscriptions/" + os.environ["AZURE_SUBSCRIPTION_ID"]
            + "/resourceGroups/" + os.environ["GROUP"]
            + "/providers/Microsoft.App/containerApps/" + os.environ["APP"])

    def request(method, path="", body=None):
        for _ in range(60):
            req = urllib.request.Request(
                root + path + "?api-version=2025-07-01",
                data=json.dumps(body).encode() if body is not None else None,
                headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                method=method)
            try:
                with urllib.request.urlopen(req, timeout=120) as response:
                    raw = response.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                try:
                    code = json.loads(exc.read()).get("error", {}).get("code", "")
                except ValueError:
                    code = ""
                if exc.code == 409 and code == "ContainerAppOperationInProgress":
                    time.sleep(10)
                    continue
                raise RuntimeError("Azure request failed: " + str(exc.code) + " " + code) from None
        raise TimeoutError("Azure operation in progress")

    app = request("GET")["properties"]
    containers = app["template"]["containers"]
    if len(containers) != 1 or not containers[0]["image"].startswith(
            "tracemindregistry.azurecr.io/tracemind-backend:"):
        raise RuntimeError("Unexpected target container")
    secrets = request("POST", "/listSecrets", {})["value"]
    replacements = set(PROVIDERS.values())
    secrets = [s for s in secrets if s["name"] not in replacements]
    secrets.extend({"name": secret, "value": os.environ[name]} for name, secret in PROVIDERS.items())
    request("PATCH", body={"properties": {"configuration": {"secrets": secrets}}})
    env_values = {v["name"]: v for v in containers[0].get("env", [])}
    for name, secret in PROVIDERS.items():
        env_values[name] = {"name": name, "secretRef": secret}
    for name in ("IMAGE_OCR_ENABLED", "IPDR_EXTERNAL_LOOKUPS_ENABLED"):
        env_values[name] = {"name": name, "value": "true"}
    containers[0]["env"] = list(env_values.values())
    containers[0]["image"] = os.environ["IMAGE"]
    suffix = os.environ["SUFFIX"]
    revision = os.environ["APP"] + "--" + suffix
    request("PATCH", body={"properties": {"template": {"revisionSuffix": suffix, "containers": containers}}})
    for _ in range(90):
        state = request("GET")["properties"]
        if state.get("latestReadyRevisionName") == state.get("latestRevisionName") == revision:
            current = state["template"]["containers"][0]
            assert current["image"] == os.environ["IMAGE"]
            actual = {v["name"]: v for v in current["env"]}
            assert all(actual[name].get("secretRef") == secret for name, secret in PROVIDERS.items())
            print("Verified ready revision", revision, flush=True)
            return
        time.sleep(10)
    raise TimeoutError("Azure revision readiness unconfirmed")


if __name__ == "__main__":
    main()
