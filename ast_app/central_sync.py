"""Connection check for the standalone Infomaniak sync service."""
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class CentralSyncError(ValueError):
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

    def request(self, action, *, login=None, token=None, post=False):
        headers = {"Accept": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        body = None
        if login is not None:
            body = json.dumps(login).encode()
            headers["Content-Type"] = "application/json"
        req = Request(self.endpoint + action, body, headers, method="POST" if post else "GET")
        try:
            with self.opener.open(req, timeout=7) as response:
                raw = response.read(8193)
            if len(raw) > 8192:
                raise CentralSyncError("Die Serverantwort ist zu gross.")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise CentralSyncError("Ungültige Serverantwort.")
            return result
        except HTTPError as error:
            messages = {401: "Anmeldung fehlgeschlagen oder Sitzung abgelaufen.",
                        429: "Zu viele Anmeldeversuche. Bitte später erneut versuchen."}
            raise CentralSyncError(messages.get(error.code, f"Serverantwort HTTP {error.code}.")) from error
        except (URLError, OSError, UnicodeError, json.JSONDecodeError) as error:
            raise CentralSyncError("Server nicht erreichbar oder ungültige Antwort.") from error

    def check_connection(self, email, password):
        session = self.request("login", login={"email": email, "password": password}, post=True)
        token = session.get("token")
        if not isinstance(token, str) or len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
            raise CentralSyncError("Ungültige Serveranmeldung.")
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
