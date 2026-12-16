"""Import an authenticated release SBOM inside the isolated API server's network namespace."""

import json
import secrets
import sys
import time
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.parse import urlencode
from uuid import UUID


class UnexpectedStatus(RuntimeError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def request(path, headers=None, method="GET", body=None, *, management=False):
    connection = HTTPConnection("127.0.0.1", 9000 if management else 8080, timeout=15)
    try:
        connection.request(method, path if management else "/api/" + path, body=body, headers=headers or {})
        response = connection.getresponse()
        if response.status not in (200, 201, 204):
            resource = path.removeprefix("v1/").partition("/")[0]
            raise UnexpectedStatus(response.status, f"{method} {resource} failed with HTTP {response.status}")
        return response.read()
    finally:
        connection.close()


def bootstrap():
    # /health/ready excludes startup checks. The public API binds separately after migration.
    deadline = time.monotonic() + 180
    while True:
        probe = "9000/health"
        try:
            request("/health", management=True)
            probe = "8080/api/version"
            request("version")
            break
        except UnexpectedStatus as error:
            reason = f"HTTP {error.status}"
        except (OSError, HTTPException) as error:
            reason = type(error).__name__
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Dependency-Track startup timed out at {probe} {reason}")
        time.sleep(2)

    # The disposable server starts with the built-in username as its initial password.
    account = "admin"
    replacement = secrets.token_urlsafe(32)
    form = {"Content-Type": "application/x-www-form-urlencoded"}
    request(
        "v1/user/forceChangePassword",
        form,
        "POST",
        urlencode(
            {
                "username": account,
                "password": account,
                "newPassword": replacement,
                "confirmPassword": replacement,
            }
        ),
    )
    token = request(
        "v1/user/login",
        form,
        "POST",
        urlencode({"username": account, "password": replacement}),
    )
    bearer = {
        "Authorization": "Bearer " + token.decode().strip(),
        "Content-Type": "application/json",
    }
    teams = json.loads(request("v1/team", bearer))
    team = UUID(next(t["uuid"] for t in teams if t["name"] == "Automation"))
    request(f"v1/permission/PROJECT_CREATION_UPLOAD/team/{team}", bearer, "POST")
    key = json.loads(request(f"v1/team/{team}/key", bearer, "PUT"))["key"]
    return {"X-Api-Key": key}


def upload(headers, project, content):
    boundary = secrets.token_hex(16)
    parts = []
    for key, value in {"autoCreate": "true", **project}.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="bom"; filename="chart.cdx.json"\r\n'
        "Content-Type: application/json\r\n\r\n"
    )
    body = "".join(parts).encode() + content + f"\r\n--{boundary}--\r\n".encode()
    mime = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    return UUID(json.loads(request("v1/bom", headers | mime, "POST", body))["token"])


def completed(event):
    if event.get("status") == "FAILED":
        raise RuntimeError("Dependency-Track SBOM processing failed")
    # Unknown event IDs also return processing=false.
    return event.get("status") == "COMPLETED" and event["processing"] is False


def main(tag):
    content = Path("/chart.cdx.json").read_bytes()
    sbom = json.loads(content)
    expected = {(c["name"], c["version"]) for c in sbom["components"]}
    if (
        not expected
        or sbom["bomFormat"] != "CycloneDX"
        or sbom["metadata"]["component"]["version"] != tag[1:]
    ):
        raise RuntimeError("Unexpected chart SBOM or release version")
    headers = bootstrap()
    name = "openbao-config-operator-chart"
    event = upload(headers, {"projectName": name, "projectVersion": tag}, content)
    print("Dependency-Track accepted the authenticated release SBOM", flush=True)
    query = urlencode({"name": name, "version": tag})
    for _ in range(90):
        time.sleep(2)
        if not completed(json.loads(request(f"v1/event/token/{event}", headers))):
            continue
        project = json.loads(request("v1/project/lookup?" + query, headers))
        if (project["name"], project["version"]) != (name, tag):
            raise RuntimeError("Dependency-Track returned a different project")
        uuid = UUID(project["uuid"])
        components = json.loads(request(f"v1/component/project/{uuid}", headers))
        if {(c["name"], c["version"]) for c in components} == expected:
            print(f"Verified {len(expected)} imported chart components for {tag}")
            return
    raise RuntimeError(
        "Dependency-Track did not return the expected component inventory"
    )


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except RuntimeError as error:
        sys.exit(str(error))
    except Exception as error:
        sys.exit(f"Dependency-Track regression failed ({type(error).__name__})")
