"""Obtiene el refresh token de Google Calendar (se ejecuta una sola vez).

Requisitos previos (Google Cloud Console):
  1. Crear un proyecto y habilitar «Google Calendar API».
  2. Pantalla de consentimiento OAuth: tipo «Externo», agregar la cuenta de la
     clínica como usuario de prueba.
  3. Credenciales → Crear ID de cliente OAuth → «Aplicación de escritorio».
  4. Poner GOOGLE_CLIENT_ID y GOOGLE_CLIENT_SECRET en el archivo .env.

Uso:
    python -m app.gcal_autorizar

Abre el navegador, se inicia sesión con la cuenta cuyo calendario usará la
clínica y se imprime la línea GOOGLE_REFRESH_TOKEN=… para pegar en el .env.
"""
from __future__ import annotations

import http.server
import secrets
import socketserver
import urllib.parse
import webbrowser

from .config import settings
from .gcal import SCOPES, TOKEN_URL, _http

PUERTO = 8765


def main() -> None:
    if not (settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET):
        raise SystemExit("✖ Defina GOOGLE_CLIENT_ID y GOOGLE_CLIENT_SECRET en el archivo .env primero.")

    redirect = f"http://127.0.0.1:{PUERTO}/"
    estado = secrets.token_urlsafe(16)
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID, "redirect_uri": redirect,
        "response_type": "code", "scope": " ".join(SCOPES),
        "access_type": "offline", "prompt": "consent", "state": estado,
    })
    recibido: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            recibido.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h2>Listo. Puede cerrar esta pestaña y volver a la terminal.</h2>".encode())

        def log_message(self, *a):
            pass

    print("→ Abriendo el navegador para autorizar MediQA en Google Calendar…")
    print(f"  Si no se abre solo, copie esta dirección:\n\n  {url}\n")
    webbrowser.open(url)
    with socketserver.TCPServer(("127.0.0.1", PUERTO), H) as srv:
        while "code" not in recibido and "error" not in recibido:
            srv.handle_request()

    if "error" in recibido or recibido.get("state") != estado:
        raise SystemExit(f"✖ Autorización cancelada o inválida: {recibido.get('error', 'state no coincide')}")

    r = _http("POST", TOKEN_URL, form={
        "code": recibido["code"], "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET, "redirect_uri": redirect,
        "grant_type": "authorization_code",
    })
    if "refresh_token" not in r:
        raise SystemExit("✖ Google no devolvió refresh token. Revoque el acceso en "
                         "myaccount.google.com/permissions y vuelva a intentar.")
    print("✔ Autorizado. Agregue esta línea a su archivo .env y reinicie la aplicación:\n")
    print(f"GOOGLE_REFRESH_TOKEN={r['refresh_token']}\n")


if __name__ == "__main__":
    main()
