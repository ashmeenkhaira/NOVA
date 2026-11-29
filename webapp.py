"""The web server: a small HTTP API beside the bot.

Two jobs share one port and one process:

  1. / and /api/demo/* - the landing page and the chat box on it. Anyone can
                         use it, no sign-up. The conversation logic lives in
                         demo.py; this file is only the HTTP around it.
  2. /connected        - the page Google sends people back to after they
                         approve access:

       1. /connect in Telegram  -> links.create() makes a random state
       2. the user taps the link -> Google's consent screen
       3. they press Allow       -> Google redirects their browser here, carrying
                                    "code" (one-time) and "state" (ours)
       4. this file              -> checks the state, swaps the code for a token,
                                    saves it against the right chat, shows a page

Only /connected needs Google set up; the page and the chat run either way.

Where it listens is config.WEB_HOST: 127.0.0.1 with a reverse proxy terminating
https in front, or 0.0.0.0 to serve the public directly over plain http. Google
will not redirect to a plain-http address other than localhost, so /connect
needs the proxy; the page and the chat do not.

Run it on its own:  python webapp.py
"""
import html
import json
import mimetypes
import signal
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import config
import demo
import google_auth
import links
import tokens

STATIC_DIR = Path(__file__).parent / "static"

# Longest JSON body accepted, so a bad request cannot be used to fill memory.
MAX_BODY_BYTES = 4096

# Sent with every response. The page's own styles and scripts are inline, and
# the only third party it talks to is Google Fonts, so everything else is denied.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "script-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

ROBOTS = "User-agent: *\nAllow: /\n"

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>NOVA</title><style>
body{{font-family:system-ui,sans-serif;margin:0;display:grid;place-items:center;
min-height:100vh;background:#f5f7fa;color:#1a2230;padding:16px}}
.card{{background:#fff;padding:32px;border-radius:12px;max-width:420px;
box-shadow:0 2px 16px rgba(0,0,0,.08);text-align:center}}
h1{{margin:0 0 12px;font-size:1.4rem}} p{{margin:0;line-height:1.5;color:#55607a}}
</style></head>
<body><div class="card"><h1>{title}</h1><p>{message}</p></div></body></html>"""


def handle_callback(query):
    """Decide what one callback means. Returns (title, message).

    Separated from the HTTP plumbing so every outcome can be tested without a
    browser.
    """
    def first(name):
        return (query.get(name) or [""])[0]

    # The user pressed Cancel, or Google refused.
    if first("error"):
        return "Not connected", f"Google reported: {first('error')}. You can close this tab."

    # claim() removes the state, so this URL cannot be used twice.
    request = links.claim(first("state"))
    if request is None:
        return ("Link expired",
                "That link has already been used or has timed out. Start again to get a new one.")

    return _finish_link(request["chat_id"], first("state"), first("code"))


def _finish_link(chat_id, state, code):
    """Save a Google token against the chat that asked for it."""
    try:
        creds = google_auth.exchange_code(state, code)
    except Exception as error:
        print(f"[error] token exchange failed: {error!r}")
        return ("Something went wrong",
                "Could not finish linking. Send /connect in Telegram to try again.")

    tokens.save_token(chat_id, creds.to_json())
    print(f"[debug] linked a Google account for chat {chat_id}")
    return ("Connected",
            "NOVA can now use your Google account. You can close this tab and go back to Telegram.")


def static_file(path):
    """The file under static/ this URL asks for, or None if it is not there.

    resolve() and the is_relative_to check together mean a URL like
    /static/../.env cannot escape the static folder.
    """
    candidate = (STATIC_DIR / path.removeprefix("/static/")).resolve()
    if not candidate.is_relative_to(STATIC_DIR.resolve()) or not candidate.is_file():
        return None
    return candidate


def health():
    """What /healthz reports: enough to tell a watchdog the process is really working."""
    numbers = demo.stats()
    return {
        "status": "ok",
        "uptime_hours": numbers["uptime_hours"],
        "messages_served": numbers["messages_served"],
        "google_linking": google_auth.web_linking_available(),
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


class Handler(BaseHTTPRequestHandler):
    # Announce HTTP/1.1 so keep-alive works and a proxy in front is happy.
    protocol_version = "HTTP/1.1"
    server_version = "nova"
    sys_version = ""

    # --- small helpers ------------------------------------------------------

    def send_bytes(self, body, content_type, status=200, cache=None):
        """Send one response. head_only skips the body, for HEAD requests."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if cache:
            self.send_header("Cache-Control", cache)
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, payload, status=200):
        self.send_bytes(json.dumps(payload).encode(), "application/json; charset=utf-8",
                        status, cache="no-store")

    def fail(self, status, message):
        """An error as JSON or text, never as a stack trace."""
        self.send_bytes(f"{status} {message}\n".encode(), "text/plain; charset=utf-8", status)

    def read_json(self):
        """The request body as a dictionary, or None if it is missing or malformed."""
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY_BYTES:
            return None
        try:
            return json.loads(self.rfile.read(length))
        except (ValueError, UnicodeDecodeError):
            return None

    def redirect(self, location):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()

    def client_ip(self):
        """The visitor's address, used only for the demo's per-visitor limit.

        Behind a proxy every connection appears to come from the proxy, and the
        real address is in X-Forwarded-For. On an open socket that header is
        written by whoever is calling, so a forged one would hand each attacker
        a fresh quota - which is why it is read only when config says a proxy
        is actually in front.
        """
        if config.TRUST_PROXY:
            forwarded = self.headers.get("X-Forwarded-For")
            if forwarded:
                return forwarded.split(",")[0].strip()
        return self.client_address[0]

    # --- routes -------------------------------------------------------------

    def do_HEAD(self):
        # send_bytes skips the body for HEAD, so one implementation serves both.
        self.do_GET()

    def do_GET(self):
        path = urlparse(self.path).path

        if path == google_auth.CALLBACK_PATH:
            title, message = handle_callback(parse_qs(urlparse(self.path).query))

            # escape() because anything from the query string is outside our
            # control and must never be dropped into HTML as-is.
            body = PAGE.format(title=html.escape(title), message=html.escape(message)).encode()
            self.send_bytes(body, "text/html; charset=utf-8", cache="no-store")
            return

        if path in ("/", "/index.html"):
            index = STATIC_DIR / "index.html"
            if not index.is_file():
                self.fail(404, "Not Found")
                return
            self.send_bytes(index.read_bytes(), "text/html; charset=utf-8", cache="no-cache")
            return

        if path.startswith("/static/"):
            found = static_file(path)
            if found is None:
                self.fail(404, "Not Found")
                return
            guessed = mimetypes.guess_type(found.name)[0] or "application/octet-stream"
            self.send_bytes(found.read_bytes(), guessed, cache="public, max-age=3600")
            return

        if path == "/healthz":
            self.send_json(health())
            return

        if path == "/api/demo/stats":
            self.send_json(demo.stats())
            return

        self.fail(404, "Not Found")

    def do_POST(self):
        path = urlparse(self.path).path

        if path == "/api/demo/start":
            session_id, error = demo.start_session()
            self.send_json({"error": error} if error else {"session": session_id})
            return

        if path == "/api/demo/ask":
            body = self.read_json()
            if body is None:
                self.send_json({"error": "Bad request."}, 400)
                return

            answer, error = demo.ask(body.get("session"), body.get("message"),
                                     self.client_ip())
            if error:
                # expired tells the page to ask for a fresh session next time.
                self.send_json({"error": error, "expired": "expired" in error})
                return
            self.send_json(answer)
            return

        self.fail(404, "Not Found")

    def handle_one_request(self):
        """One bad request must never take the server down with it."""
        try:
            super().handle_one_request()
        except (ConnectionResetError, BrokenPipeError):
            # A visitor closing the tab mid-response is normal, not an error.
            self.close_connection = True
        except Exception as error:
            print(f"[error] request failed: {error!r}")
            self.close_connection = True

    def log_message(self, fmt, *args):
        """Quieter than the default, and never prints the query string."""
        print(f"[debug] webapp: {self.command} {urlparse(self.path).path}")


def build_server():
    """Create the server, bound but not yet serving."""
    return ThreadingHTTPServer((config.WEB_HOST, config.OAUTH_PORT), Handler)


def announce(server):
    where = f"{config.WEB_HOST}:{config.OAUTH_PORT}"
    public = "the public internet" if config.WEB_HOST == "0.0.0.0" else "this machine only"
    print(f"[debug] webapp listening on {where} ({public})")
    if google_auth.web_linking_available():
        print(f"[debug] OAuth callback: {config.PUBLIC_BASE_URL}{google_auth.CALLBACK_PATH}")
    else:
        print("[debug] no credentials_web.json - /connected is off, the page and demo still run")
    if config.WEB_HOST == "0.0.0.0" and not config.TRUST_PROXY:
        print("[debug] TRUST_PROXY is off, so the demo limits by the connecting address")


def start_in_background():
    """Run the web server in a thread beside the bot. Returns the server."""
    server = build_server()
    # daemon=True so Ctrl+C on the bot does not leave this thread running.
    threading.Thread(target=server.serve_forever, daemon=True).start()
    announce(server)
    return server


if __name__ == "__main__":
    server = build_server()
    announce(server)

    # systemd stops a service with SIGTERM. Without this the process is killed
    # mid-response and the port can linger; shutdown() finishes what is in flight.
    def stop(signum, frame):
        print("\nStopping.")
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    print("Serving. Press Ctrl+C to stop.")
    server.serve_forever()
    server.server_close()
