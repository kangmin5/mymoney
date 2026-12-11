"""Mac-only iPhone execution boundary; no screenshots or entered secrets are logged."""

import json
import platform
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def run_export(driver, email, password):
    requested = False
    try:
        for target in ("settings", "export_menu"):
            if not driver.tap(target):
                return {"status": "needs_action", "step": target}
        if not driver.fill("email", email):
            return {"status": "needs_action", "step": "email"}
        if not driver.tap("consent"):
            return {"status": "needs_action", "step": "consent"}
        # Mark before clicking: a network error may occur after the phone accepted it.
        requested = True
        if not driver.tap("export") or not driver.fill("pin", password):
            return {"status": "uncertain", "step": "export_or_pin"}
        driver.tap("confirm")
        return {"status": "submitted" if driver.success() else "uncertain", "step": "confirmation"}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError):
        return {"status": "uncertain" if requested else "needs_action", "step": "device_connection"}


class AppiumDriver:
    def __init__(self, config):
        self.config = config
        url = config.get("appium_url", "http://127.0.0.1:4723")
        if urlsplit(url).hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Appium은 Mac loopback에서 실행해야 합니다.")
        self.client = httpx.Client(base_url=url, timeout=120)
        response = self.client.post(
            "/session", json={"capabilities": {"alwaysMatch": config["capabilities"]}}
        )
        if response.status_code != 200:
            self.client.close()
            raise ValueError("Appium 세션을 만들 수 없습니다. 기기 신뢰·서명을 확인해 주세요.")
        self.session = response.json()["value"]["sessionId"]

    def elements(self, target):
        locator = self.config["selectors"].get(target)
        if not locator:
            return []
        for _ in range(8):
            r = self.client.post(f"/session/{self.session}/elements", json=locator)
            if r.status_code != 200:
                raise ValueError("기기 화면 요소를 읽을 수 없습니다.")
            elements = r.json().get("value", [])
            if elements:
                return [e["element-6066-11e4-a52e-4f735466cecf"] for e in elements]
            time.sleep(0.5)
        return []

    def tap(self, target):
        elements = self.elements(target)
        if len(elements) != 1:
            return False
        element = elements[0]
        if target == "consent":
            r = self.client.get(f"/session/{self.session}/element/{element}/attribute/value")
            if r.status_code == 200 and str(r.json().get("value")).lower() in {"1", "true"}:
                return True
        return (
            self.client.post(f"/session/{self.session}/element/{element}/click", json={}).status_code == 200
        )

    def fill(self, target, value):
        elements = self.elements(target)
        if len(elements) == 1:
            element = elements[0]
            r = self.client.post(f"/session/{self.session}/element/{element}/clear", json={})
            if r.status_code != 200:
                return False
            return (
                self.client.post(
                    f"/session/{self.session}/element/{element}/value", json={"text": value}
                ).status_code
                == 200
            )
        if target == "pin" and len(elements) == len(value) == 4:
            return all(
                self.client.post(f"/session/{self.session}/element/{e}/value", json={"text": c}).status_code
                == 200
                for e, c in zip(elements, value)
            )
        return False

    def success(self):
        return bool(self.elements("success"))

    def close(self):
        try:
            self.client.delete(f"/session/{self.session}")
        finally:
            self.client.close()


def device_doctor(config_path=None):
    config = json.loads(Path(config_path).read_text()) if config_path and Path(config_path).exists() else {}
    checks = {
        "macos": platform.system() == "Darwin",
        "xcode": Path("/Applications/Xcode.app").exists(),
        "config_present": bool(config),
        "selectors_verified": config.get("verified", False),
    }
    if config:
        try:
            with httpx.Client(timeout=3) as client:
                url = config.get("appium_url", "http://127.0.0.1:4723")
                if urlsplit(url).hostname not in {"127.0.0.1", "localhost", "::1"}:
                    raise ValueError
                checks["appium"] = client.get(url + "/status").status_code == 200
        except (httpx.RequestError, ValueError):
            checks["appium"] = False
    return {"ready": bool(checks) and all(checks.values()), "checks": checks}


def run_worker(server_url, token_file, config_path, once=False):
    if urlsplit(server_url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("서버에는 SSH 로컬 터널로 연결해 주세요.")
    if not device_doctor(config_path)["ready"]:
        raise ValueError("Xcode·Appium·실기기 선택자 검증을 먼저 완료해 주세요.")
    config = json.loads(Path(config_path).read_text())
    with httpx.Client(
        base_url=server_url,
        timeout=30,
        headers={"Authorization": "Bearer " + Path(token_file).read_text().strip()},
    ) as api:
        while True:
            response = api.post("/api/device/claim", json={"worker": "mac-iphone"})
            if response.status_code != 200:
                raise ValueError("기기 실행기 인증 또는 ZIP 암호 설정을 확인해 주세요.")
            job = response.json()
            if job.get("status") == "idle":
                if once:
                    return {"status": "idle"}
                time.sleep(5)
                continue
            driver = None
            result = {"status": "needs_action"}
            try:
                driver = AppiumDriver(config)
                result = run_export(driver, job["email"], job["password"])
            except (httpx.HTTPError, ValueError, KeyError, TypeError, OSError):
                result = {"status": "needs_action", "step": "session_setup"}
            finally:
                job.pop("password", None)
                if driver:
                    try:
                        driver.close()
                    except httpx.HTTPError:
                        result["session_cleanup"] = "unconfirmed"
            response = api.post(
                "/api/device/finish",
                json={"id": job["id"], "lease": job["lease"], "status": result["status"]},
            )
            if response.status_code != 200:
                raise ValueError("결과 전달 실패: 내보내기를 반복하지 말고 서버 작업 상태를 확인해 주세요.")
            if once:
                return result
