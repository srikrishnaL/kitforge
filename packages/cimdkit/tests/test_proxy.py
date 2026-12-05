"""Fetching through an HTTP egress proxy (CONNECT), with the address checks intact."""

import socket
import threading

import pytest

from cimdkit import (BlockedAddress, ClientResolver, Proxy, TransientFetchError, fetch_document,
                     proxy_from_env)
from cimdkit.cli import main

from conftest import CID
from test_tls import HOST, cert, doc_for, server  # noqa: F401  (fixtures)


def test_proxy_url_parsing():
    p = Proxy.from_url("http://bob:s%40cret@egress.internal:3128")
    assert (p.host, p.port) == ("egress.internal", 3128)
    assert p.authorization == "Basic Ym9iOnNAY3JldA=="  # bob:s@cret
    assert Proxy.from_url("egress.internal").port == 80
    assert Proxy.from_url("http://egress.internal:8080").authorization is None
    for bad in ("https://egress.internal:3128", "socks5://egress:1080", "http://:3128",
                "http://egress:notaport"):
        with pytest.raises(ValueError):
            Proxy.from_url(bad)


def test_proxy_from_env(monkeypatch):
    for name in ("HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    assert proxy_from_env("app.example.com") is None
    monkeypatch.setenv("https_proxy", "http://egress.internal:3128")
    monkeypatch.setenv("no_proxy", "intranet.example.com")
    assert proxy_from_env("app.example.com") == Proxy("egress.internal", 3128)
    assert proxy_from_env("intranet.example.com") is None


def test_proxy_gets_the_checked_address(net):
    fetch_document(CID, proxy="http://egress.internal:3128", **net.opts())
    req = net.requests[0]
    assert req["proxy"] == Proxy("egress.internal", 3128)
    assert req["address"] == "93.184.215.14" and req["host"] == "app.example.com"


def test_no_proxy_argument_by_default(net):
    fetch_document(CID, **net.opts())
    assert "proxy" not in net.requests[0]  # custom transports without a proxy parameter keep working


def test_private_address_still_blocked_behind_a_proxy(net):
    net.addresses = ["10.0.0.7"]
    with pytest.raises(BlockedAddress):
        fetch_document(CID, proxy="http://egress.internal:3128", **net.opts())
    assert net.requests == []


def test_proxy_dns_sends_the_name(net):
    net.addresses = OSError("no DNS here")
    fetch_document(CID, proxy="http://egress.internal:3128", proxy_dns=True, **net.opts())
    assert net.requests[0]["address"] == "app.example.com"


def test_dns_failure_behind_proxy_hints_at_proxy_dns(net):
    net.addresses = OSError("no DNS here")
    with pytest.raises(TransientFetchError, match="proxy_dns=True"):
        fetch_document(CID, proxy="http://egress.internal:3128", **net.opts())


def test_proxy_dns_still_checks_ip_literals(net):
    with pytest.raises(BlockedAddress):
        fetch_document("https://10.1.2.3/client.json", proxy="http://egress.internal:3128",
                       proxy_dns=True, **net.opts())


def test_proxy_dns_needs_a_proxy(net):
    with pytest.raises(ValueError, match="needs a proxy"):
        fetch_document(CID, proxy_dns=True, **net.opts())


def test_resolver_rejects_a_bad_proxy_url_up_front():
    with pytest.raises(ValueError):
        ClientResolver(proxy="ftp://egress.internal")


@pytest.fixture
def connect_proxy():
    """A tiny CONNECT proxy on 127.0.0.1 that records what it was asked for."""
    seen = []
    state = {"refuse": False}
    lsock = socket.socket()
    lsock.bind(("127.0.0.1", 0))
    lsock.listen(8)

    def pipe(a, b):
        try:
            while True:
                data = a.recv(65536)
                if not data:
                    break
                b.sendall(data)
        except OSError:
            pass
        finally:
            for s in (a, b):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def handle(conn):
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = conn.recv(1)
            if not chunk:
                conn.close()
                return
            head += chunk
        lines = head.decode().split("\r\n")
        target = lines[0].split(" ")[1]
        auth = next((l.split(": ", 1)[1] for l in lines if l.startswith("Proxy-Authorization")),
                    None)
        seen.append({"line": lines[0], "auth": auth})
        if state["refuse"]:
            conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            conn.close()
            return
        host, _, port = target.rpartition(":")
        upstream = socket.create_connection((host.strip("[]"), int(port)))
        conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
        threading.Thread(target=pipe, args=(conn, upstream), daemon=True).start()
        threading.Thread(target=pipe, args=(upstream, conn), daemon=True).start()

    def serve():
        while True:
            try:
                conn, _ = lsock.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(conn,), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    yield {"url": f"http://u:p@127.0.0.1:{lsock.getsockname()[1]}", "seen": seen,
           "state": state}
    lsock.close()


def test_real_fetch_through_connect_proxy(server, connect_proxy):  # noqa: F811
    server["routes"]["/oauth/client.json"] = (
        200, {"Content-Type": "application/json"}, doc_for(server["cid"]))
    result = fetch_document(server["cid"], proxy=connect_proxy["url"], **server["opts"])
    assert result.document["client_name"] == "TLS test"
    # The proxy was asked for the checked IP, TLS still verified the real host name.
    assert connect_proxy["seen"] == [{"line": f"CONNECT 127.0.0.1:{server['port']} HTTP/1.1",
                                      "auth": "Basic dTpw"}]
    assert server["sni"] == [HOST]


def test_proxy_refusal_is_transient(server, connect_proxy):  # noqa: F811
    connect_proxy["state"]["refuse"] = True
    with pytest.raises(TransientFetchError, match="403"):
        fetch_document(server["cid"], proxy=connect_proxy["url"], **server["opts"])


def test_cli_proxy_flag_reaches_fetch(monkeypatch, capsys):
    calls = {}

    def fake_fetch(cid, **kw):
        calls.update(kw)
        raise TransientFetchError("stop here")

    monkeypatch.setattr("cimdkit.cli.fetch_document", fake_fetch)
    assert main(["check", CID, "--proxy", "env", "--proxy-dns"]) == 1
    assert calls["proxy"] == "env" and calls["proxy_dns"] is True
