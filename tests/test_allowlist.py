"""Tests for ``--allow HOST`` — which other machines may operate this one.

Governing decision: CC-24 in ``specs5/plan/decisions.md``. Being let in
means being able to run commands here, so most of these are about who is
*not*.

The two servers are tested on real sockets. A test cannot connect from
another machine, so there a stand-in list decides about 127.0.0.1; what the
real list decides about other addresses is tested on the list itself.
"""

from __future__ import annotations

import logging
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import websockets

from aic_dc import allowlist, main
from aic_dc.allowlist import AllowList, parse_host
from aic_dc.rpc import RpcServer, find_available_port

HERE = "192.168.1.10"
TABLET = "192.168.1.20"
STRANGER = "192.168.1.66"


class _Names:
    """A resolver whose answers the test sets, and a clock it moves."""

    def __init__(self, **addresses: str) -> None:
        self.addresses = {
            f"{name}.local": ip for name, ip in addresses.items()
        }
        self.asked: list[str] = []
        self.now = 0.0

    def __call__(self, name: str) -> frozenset[str]:
        self.asked.append(name)
        if name not in self.addresses:
            raise socket.gaierror(-2, "Name or service not known")
        return frozenset({self.addresses[name]})

    def allow(self, *hosts: str) -> AllowList:
        return AllowList(hosts, resolve=self, clock=lambda: self.now)


class TestParseHost:
    @pytest.mark.parametrize(
        ("text", "host"),
        [
            ("192.168.1.20", "192.168.1.20"),
            ("tablet.local", "tablet.local"),
            (" Tablet.LOCAL. ", "tablet.local"),
            ("matts-ipad.local", "matts-ipad.local"),
            ("tablet", "tablet"),
        ],
    )
    def test_one_machine(self, text: str, host: str) -> None:
        assert parse_host(text) == host

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "  ",
            ".",
            # Everyone, or many.
            "*",
            "*.local",
            "0.0.0.0",
            "224.0.0.251",
            "192.168.1.0/24",
            "192.168.1.20,192.168.1.21",
            # A mistyped address, which would otherwise pass as a hostname.
            "192.168.1.300",
            "192.168.1",
            # More than a host.
            "http://tablet.local",
            "tablet.local:18999",
            "user@tablet.local",
            "tab let.local",
            "-tablet.local",
            "tablet..local",
        ],
    )
    def test_anything_else_is_refused(self, text: str) -> None:
        with pytest.raises(ValueError):
            parse_host(text)

    @pytest.mark.parametrize("text", ["fe80::1", "::1", "::"])
    def test_ipv6_is_refused_with_the_reason(self, text: str) -> None:
        """The servers listen on IPv4 only, so it could never match."""
        with pytest.raises(ValueError, match="IPv4 only"):
            parse_host(text)


class TestPermits:
    def test_a_listed_address(self) -> None:
        assert _Names().allow(TABLET).permits(TABLET, HERE)

    def test_a_listed_name(self) -> None:
        names = _Names(tablet=TABLET)
        assert names.allow("tablet.local").permits(TABLET, HERE)

    def test_everyone_else_is_refused(self) -> None:
        names = _Names(tablet=TABLET)
        allow = names.allow("tablet.local", "192.168.1.21")
        assert not allow.permits(STRANGER, HERE)
        # Not a prefix match.
        assert not allow.permits("192.168.1.210", HERE)

    @pytest.mark.parametrize("peer", ["127.0.0.1", "127.0.1.1", HERE])
    def test_this_machine_needs_no_entry(self, peer: str) -> None:
        """Including through its own LAN address, which is also the source
        address of such a connection."""
        assert _Names().allow(TABLET).permits(peer, HERE)

    def test_a_name_that_cannot_be_found_lets_nobody_in(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        allow = _Names().allow("tablet.local")
        with caplog.at_level(logging.WARNING, logger="aic_dc.allowlist"):
            assert not allow.permits(TABLET, HERE)
        assert "tablet.local cannot be found" in caplog.text

    def test_a_name_is_followed_to_its_new_address(self) -> None:
        names = _Names(tablet=TABLET)
        allow = names.allow("tablet.local")
        assert allow.permits(TABLET, HERE)

        names.addresses["tablet.local"] = "192.168.1.30"
        names.now += allowlist.LOOKUP_TTL_SECONDS
        assert allow.permits("192.168.1.30", HERE)
        # Whoever is given the old address does not inherit the access.
        assert not allow.permits(TABLET, HERE)

    def test_a_lookup_that_starts_failing_withdraws_the_address(self) -> None:
        names = _Names(tablet=TABLET)
        allow = names.allow("tablet.local")
        assert allow.permits(TABLET, HERE)

        del names.addresses["tablet.local"]
        names.now += allowlist.LOOKUP_TTL_SECONDS
        assert not allow.permits(TABLET, HERE)

    def test_a_page_load_is_one_lookup(self) -> None:
        names = _Names(tablet=TABLET)
        allow = names.allow("tablet.local")
        for _ in range(12):
            assert allow.permits(TABLET, HERE)
            assert not allow.permits(STRANGER, HERE)
        assert names.asked == ["tablet.local"]

    def test_a_machine_that_is_off_does_not_delay_one_that_is_on(
        self,
    ) -> None:
        """An offline mDNS name takes five seconds to fail."""
        names = _Names(tablet=TABLET)
        allow = names.allow("offline.local", "tablet.local")
        allow.look_up_names()
        assert names.asked == ["offline.local", "tablet.local"]

        names.asked.clear()
        names.now += allowlist.LOOKUP_TTL_SECONDS
        assert allow.permits(TABLET, HERE)
        assert names.asked == ["tablet.local"]

    def test_a_lookup_in_progress_does_not_block_other_names(self) -> None:
        looking = threading.Event()
        finish = threading.Event()

        def resolve(name: str) -> frozenset[str]:
            if name == "tablet.local":
                return frozenset({TABLET})
            looking.set()
            finish.wait(10)
            return frozenset()

        now = 0.0
        allow = AllowList(
            ["tablet.local", "offline.local"],
            resolve=resolve,
            clock=lambda: now,
        )
        assert allow.permits(TABLET, HERE)
        now += allowlist.LOOKUP_TTL_SECONDS
        stranger = threading.Thread(
            target=allow.permits, args=(STRANGER, HERE)
        )
        stranger.start()
        try:
            assert looking.wait(5)
            answers: list[bool] = []
            tablet = threading.Thread(
                target=lambda: answers.append(allow.permits(TABLET, HERE))
            )
            tablet.start()
            tablet.join(5)
            assert answers == [True]
        finally:
            finish.set()
            stranger.join(5)


class TestPermitsOrigin:
    """Whose page is asking, once the machine is known to be allowed."""

    @pytest.fixture(autouse=True)
    def _hostname(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(socket, "gethostname", lambda: "Lappy.lan")

    @pytest.mark.parametrize(
        "origin",
        [
            f"http://{HERE}:18999",
            "http://lappy.local:18999",
            "http://lappy.lan:18999",
            "http://lappy:18999",
            "https://lappy.local",
            # Not a browser.
            None,
        ],
    )
    def test_our_own_page(self, origin: str | None) -> None:
        assert AllowList.permits_origin(origin, TABLET, HERE)

    @pytest.mark.parametrize(
        "origin",
        [
            "https://evil.example",
            # The allowed machine's own server is still not ours.
            f"http://{TABLET}:18999",
            "http://tablet.local:18999",
            # There, `localhost` is the tablet.
            "http://localhost:18999",
            "http://127.0.0.1:18999",
            "http://[::1]:18999",
            "null",
            "",
            # Lookalikes.
            "http://lappy.local.evil.example",
            "http://lappy.evil.example",
            f"http://{HERE}.evil.example",
            "http://lappy.local@evil.example",
            "http://evil.example/lappy.local",
            "ftp://lappy.local",
            "http://[broken",
        ],
    )
    def test_any_other_page(self, origin: str) -> None:
        assert not AllowList.permits_origin(origin, TABLET, HERE)

    @pytest.mark.parametrize("peer", ["127.0.0.1", HERE])
    def test_localhost_is_ours_on_this_machine(self, peer: str) -> None:
        assert AllowList.permits_origin("http://localhost:18999", peer, HERE)

    def test_a_machine_named_localhost(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(socket, "gethostname", lambda: "localhost")
        assert not AllowList.permits_origin(
            "http://localhost:18999", TABLET, HERE
        )


class _Refuses(AllowList):
    """Treats 127.0.0.1 as a machine that is not on the list."""

    def __init__(self) -> None:
        super().__init__([TABLET])

    def permits(self, peer_ip: str, local_ip: str) -> bool:
        return False


class TestRpcServer:
    @staticmethod
    async def _status(port: int, origin: str | None) -> int:
        try:
            async with websockets.connect(
                f"ws://127.0.0.1:{port}", origin=origin
            ):
                return 101
        except websockets.exceptions.InvalidStatus as exc:
            return exc.response.status_code

    @pytest.mark.parametrize(
        ("allow", "origin", "status"),
        [
            (AllowList([TABLET]), "http://localhost:18999", 101),
            (AllowList([TABLET]), None, 101),
            (AllowList([TABLET]), "https://evil.example", 403),
            (AllowList([TABLET]), "null", 403),
            (_Refuses(), "http://localhost:18999", 403),
            (_Refuses(), None, 403),
        ],
    )
    async def test_handshake(
        self, allow: AllowList, origin: str | None, status: int
    ) -> None:
        server = RpcServer(
            port=find_available_port(start=19140), allowlist=allow
        )
        await server.start()
        try:
            assert await self._status(server.port, origin) == status
        finally:
            await server.stop()

    async def test_a_refused_machine_gets_no_remote(self) -> None:
        server = RpcServer(
            port=find_available_port(start=19140), allowlist=_Refuses()
        )
        await server.start()
        try:
            await self._status(server.port, None)
            assert not server._inner.remotes
        finally:
            await server.stop()


class TestStaticServer:
    @staticmethod
    def _serve(root: Path, allow: AllowList | None) -> str:
        (root / "assets").mkdir()
        (root / "index.html").write_text("the webapp")
        (root / "assets" / "index-abc123.js").write_text("the webapp")
        port = find_available_port(start=19160)
        main._start_static_server(root, port, allowlist=allow)
        return f"http://127.0.0.1:{port}"

    def test_an_allowed_machine_is_served(self, tmp_path: Path) -> None:
        base = self._serve(tmp_path, AllowList([TABLET]))
        with urllib.request.urlopen(f"{base}/?port=18080", timeout=5) as resp:
            assert resp.read() == b"the webapp"

    @pytest.mark.parametrize("method", ["GET", "HEAD", "POST"])
    @pytest.mark.parametrize("path", ["/", "/assets/index-abc123.js"])
    def test_any_other_machine_is_not(
        self, tmp_path: Path, method: str, path: str
    ) -> None:
        base = self._serve(tmp_path, _Refuses())
        request = urllib.request.Request(f"{base}{path}", method=method)
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(request, timeout=5)
        assert refused.value.code == 403
        # Or the machine would still be refused after being added.
        assert "no-store" in refused.value.headers["Cache-Control"]
        body = refused.value.read()
        assert b"the webapp" not in body
        if method != "HEAD":
            assert b"--allow 127.0.0.1" in body


def test_urls_for_others(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "gethostname", lambda: "Lappy.lan")
    monkeypatch.setattr(allowlist, "lan_address", lambda: HERE)
    assert allowlist.urls_for_others(18999, 18080) == [
        "http://lappy.local:18999/?port=18080",
        f"http://{HERE}:18999/?port=18080",
    ]
