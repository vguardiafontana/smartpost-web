"""Cliente Desktop para el historial del equipo. El PIN queda en el almacén del usuario."""
from http.client import HTTPSConnection
from http.cookies import SimpleCookie
import json

import keyring

from .model import IncidentError

HOST = "smartpost-web.onrender.com"
VAULT = "SmartPost.Estadisticas"


def saved_pin():
    try:
        return keyring.get_password(VAULT, HOST)
    except Exception:
        return None


class Team:
    def __init__(self, pin=None):
        self.pin = pin or saved_pin()
        self.cookie = ""
        if not self.pin:
            raise IncidentError("Tocá Vincular equipo e ingresá el PIN de SmartPost Web en esta PC.")

    def request(self, endpoint, body):
        conn = HTTPSConnection(HOST, timeout=45)
        try:
            headers = {"Content-Type":"application/json"}
            if self.cookie:
                headers["Cookie"] = self.cookie
            conn.request("POST", "/api/" + endpoint, json.dumps(body).encode(), headers)
            response = conn.getresponse()
            if response.status in (401, 429):
                raise IncidentError("Revisá el PIN de SmartPost Web en Vincular equipo. Si falló varias veces, esperá 5 minutos.")
            if response.status == 409:
                raise IncidentError("La guía ya se tomó en otro equipo o cambió. Actualizá antes de continuar.")
            if response.status != 200:
                raise OSError
            if endpoint == "auth/login":
                cookies = SimpleCookie(response.getheader("Set-Cookie", ""))
                self.cookie = "smartpost_session=" + cookies["smartpost_session"].value
            return json.load(response)
        except IncidentError:
            raise
        except Exception:
            raise IncidentError("No pude sincronizar con SmartPost Web. Los avisos locales se conservan. Actualizá antes de enviar.") from None
        finally:
            conn.close()

    def sync(self, db, module, start, end, reserve=None):
        if not self.cookie:
            self.request("auth/login", {"pin":self.pin})
        changes = db.outgoing(module)
        for offset in range(0, max(1, len(changes)), 300):
            body = dict(module=module, start=start.isoformat(), end=end.isoformat(),
                        records=changes[offset:offset+300])
            if reserve and offset+300 >= len(changes):
                body["reserve"] = reserve
            result = self.request("incidents/sync", body)
            if not reserve:
                db.receive(result["records"])

    def remember(self):
        try:
            keyring.set_password(VAULT, HOST, self.pin)
        except Exception:
            raise IncidentError("Windows no pudo guardar el PIN del equipo.") from None
