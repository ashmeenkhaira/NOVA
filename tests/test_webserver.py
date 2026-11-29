"""webapp.py as a server: routes, headers, and whose address the demo counts.

A real server is started on a spare port and real requests are made to it. That
is still offline - nothing leaves this machine - and it is the only way to test
the parts that are HTTP rather than Python: HEAD, headers, and the forwarded
address.
"""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import config
import demo
import webapp


@pytest.fixture
def server():
    """A running server on a port the operating system picks. Stopped afterwards."""
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), webapp.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def get(url, method="GET", headers=None, body=None):
    """Make a request and return (status, headers, text), without raising on 4xx."""
    request = urllib.request.Request(url, method=method, data=body, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read().decode()


# --- serving -----------------------------------------------------------------

def test_head_works_for_an_uptime_check(server):
    status, headers, text = get(server + "/healthz", method="HEAD")

    assert status == 200
    assert text == ""
    assert int(headers["Content-Length"]) > 0


def test_every_response_carries_the_security_headers(server):
    _, headers, _ = get(server + "/healthz")

    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["Referrer-Policy"] == "no-referrer"


def test_an_unknown_path_is_a_plain_404_not_a_stack_trace(server):
    status, _, text = get(server + "/nope")

    assert status == 404
    assert "Traceback" not in text


# --- things a deployment needs ----------------------------------------------

def test_healthz_reports_the_process_is_working(server):
    status, _, text = get(server + "/healthz")
    body = json.loads(text)

    assert status == 200
    assert body["status"] == "ok"
    assert "uptime_hours" in body


# --- whose address the demo counts ------------------------------------------

def ask_with_forwarded_for(server, monkeypatch, forwarded):
    """POST one demo message and return the address demo.ask was given."""
    seen = []

    def fake_ask(session_id, text, ip):
        seen.append(ip)
        return {"reply": "ok", "trace": []}, None

    monkeypatch.setattr(demo, "ask", fake_ask)
    get(server + "/api/demo/ask", method="POST",
        headers={"Content-Type": "application/json", "X-Forwarded-For": forwarded},
        body=json.dumps({"session": "s", "message": "hi"}).encode())
    return seen[0]


def test_a_forwarded_address_is_ignored_on_an_open_socket(server, monkeypatch):
    # No proxy in front, so the header is written by whoever is calling. Believing
    # it would hand every forged value its own fresh quota.
    monkeypatch.setattr(config, "TRUST_PROXY", False)

    assert ask_with_forwarded_for(server, monkeypatch, "203.0.113.9") == "127.0.0.1"


def test_a_forwarded_address_is_used_when_a_proxy_is_in_front(server, monkeypatch):
    monkeypatch.setattr(config, "TRUST_PROXY", True)

    assert ask_with_forwarded_for(server, monkeypatch, "203.0.113.9") == "203.0.113.9"


def test_only_the_first_hop_of_the_forwarded_chain_is_used(server, monkeypatch):
    # A proxy appends, so the list is "real client, proxy, proxy". The client
    # could have put anything before it, but the leftmost is the one to count.
    monkeypatch.setattr(config, "TRUST_PROXY", True)

    assert ask_with_forwarded_for(server, monkeypatch, "203.0.113.9, 10.0.0.1") == "203.0.113.9"


# --- the landing page -------------------------------------------------------

def test_the_landing_page_is_served_at_the_root(server):
    status, _, text = get(server + "/")

    assert status == 200
    assert "NOVA" in text


def test_a_url_cannot_climb_out_of_the_static_folder(server):
    assert get(server + "/static/../.env")[0] == 404
    assert get(server + "/static/nothing-here.css")[0] == 404
