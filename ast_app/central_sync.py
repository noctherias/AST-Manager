"""Connection check for the standalone Infomaniak sync service."""
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class CentralSyncError(ValueError):
    pass


class CentralSyncConflict(CentralSyncError):
    pass


class CentralSyncSessionExpired(CentralSyncError):
    pass


class CentralSyncLoginRejected(CentralSyncError):
    pass


class CentralSyncUnavailable(CentralSyncError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class CentralSyncClient:
    def __init__(self, address):
        url = urlsplit(address.strip())
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment):
            raise CentralSyncError("Bitte eine HTTPS-Serveradresse ohne Zugangsdaten angeben.")
        self.endpoint = url.geturl().rstrip("/") + "/sync.php?action="
        self.opener = build_opener(NoRedirect())

    def request(self, action, *, login=None, token=None, post=False, max_bytes=8192):
        headers = {"Accept": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        body = None
        if login is not None:
            body = json.dumps(login, ensure_ascii=False, separators=(",", ":")).encode()
            headers["Content-Type"] = "application/json"
        req = Request(self.endpoint + action, body, headers, method="POST" if post else "GET")
        try:
            with self.opener.open(req, timeout=7) as response:
                raw = response.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise CentralSyncError("Die Serverantwort ist zu gross.")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise CentralSyncError("Ungültige Serverantwort.")
            return result
        except HTTPError as error:
            if error.code == 409:
                raise CentralSyncConflict("Dieser Tag wurde inzwischen geändert.") from error
            if error.code == 401:
                raise CentralSyncSessionExpired("Anmeldung fehlgeschlagen oder Sitzung abgelaufen.") from error
            if error.code == 403 and action == "login":
                raise CentralSyncLoginRejected("Anmeldung abgelehnt. Bitte Geräteschlüssel und HTTPS-Adresse prüfen.") from error
            messages = {403: "Dieser Zugang ist für die Funktion nicht freigeschaltet.",
                        413: "Der gemeinsame Datenstand ist zu gross.",
                        429: "Zu viele Anmeldeversuche. Bitte später erneut versuchen."}
            if error.code == 429 or 500 <= error.code < 600:
                raise CentralSyncUnavailable(messages.get(error.code, f"Serverantwort HTTP {error.code}.")) from error
            raise CentralSyncError(messages.get(error.code, f"Serverantwort HTTP {error.code}.")) from error
        except (URLError, OSError) as error:
            raise CentralSyncUnavailable("Server nicht erreichbar.") from error
        except (UnicodeError, json.JSONDecodeError) as error:
            raise CentralSyncError("Ungültige Serverantwort.") from error

    def check_connection(self, email, password):
        token = self.login(email, password)
        try:
            status = self.request("status", token=token)
            if (status.get("protocol") != 1 or status.get("schema") != 1
                    or not isinstance(status.get("initialized"), bool)):
                raise CentralSyncError("Dieser Server verwendet eine inkompatible Schnittstelle.")
            return status
        finally:
            try:
                self.request("logout", token=token, post=True)
            except CentralSyncError:
                pass  # A session expires on the server even if logout is interrupted.

    def login(self, email, password, *, device_key=""):
        login = {"email": email, "password": password}
        if device_key:
            login["device_key"] = device_key
        session = self.request("login", login=login, post=True)
        token = session.get("token")
        if not isinstance(token, str) or len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
            raise CentralSyncError("Ungültige Serveranmeldung.")
        return token

    def trial_changes(self, token, cursor):
        return self.request(f"trial-changes&after={int(cursor)}", token=token, max_bytes=32768)

    def trial_save(self, token, command):
        return self.request("trial-save", login=command, token=token, post=True)


    @staticmethod
    def _dataset_response(result):
        revision = result.get("revision")
        if (type(revision) is not int or revision < 0
                or not isinstance(result.get("workspace"), str)
                or not re.fullmatch(r"[0-9a-f]{32}", result["workspace"])
                or not isinstance(result.get("digest"), str)
                or (revision and not re.fullmatch(r"[0-9a-f]{64}", result["digest"]))
                or (revision == 0 and result["digest"] != "")):
            raise CentralSyncError("Der Server meldet einen ungültigen Datenstand.")
        return result

    def data_head(self, token):
        return self._dataset_response(self.request("data-head", token=token))

    def data_read(self, token):
        from .shared_data import MAX_DATA_BYTES
        return self._dataset_response(
            self.request("data-read", token=token, max_bytes=MAX_DATA_BYTES * 2)
        )

    def data_write(self, token, revision, data, digest):
        from .shared_data import MAX_DATA_BYTES
        command = {"expected_revision": revision, "data": data, "digest": digest}
        if len(json.dumps(command, ensure_ascii=False, separators=(",", ":")).encode()) > MAX_DATA_BYTES:
            raise CentralSyncError("Der gemeinsame Datenstand ist zu gross.")
        return self._dataset_response(
            self.request("data-write", token=token, login=command, post=True)
        )
