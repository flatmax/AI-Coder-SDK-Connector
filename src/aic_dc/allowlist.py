"""Which other machines may operate this backend — ``--allow HOST``.

Without the flag both listeners bind to loopback and there is nothing to
decide. With it they bind to every interface, and :class:`AllowList` is what
keeps everyone who was not named out: the static server and the RPC server
both ask it about each connection.

A listed machine is not a collaborator. It gets what a browser on this
machine gets, permission prompts included, so being on the list means being
able to run commands here. Governing decision: CC-24 in
``specs5/plan/decisions.md``.

An address identifies a machine only as well as the network does. Nothing
here authenticates, and the pages and the WebSocket are plain HTTP.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
import threading
import time
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

#: How long one lookup of a name is believed, found or not. Short, because
#: the reason to use a name is that its address changes; not zero, because
#: loading the page is a dozen connections and an mDNS name that is offline
#: takes seconds to fail.
LOOKUP_TTL_SECONDS = 10.0

_LABEL = r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?"
_HOSTNAME = re.compile(rf"{_LABEL}(\.{_LABEL})*")

_LOOPBACK_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})

#: A name not looked up yet: infinitely stale, with no addresses.
_UNSEEN: tuple[float, frozenset[str]] = (float("-inf"), frozenset())


def parse_host(text: str) -> str:
    """Normalise one ``--allow`` value, or raise :class:`ValueError`.

    Everything that could never match is refused here, at startup, rather
    than accepted and then quietly turning the machine away.
    """
    host = text.strip().lower().rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if address.version != 4:
            raise ValueError(
                f"{text!r} is an IPv6 address, and the servers listen on "
                "IPv4 only. Use the machine's IPv4 address or its name"
            )
        if address.is_unspecified or address.is_multicast:
            raise ValueError(f"{text!r} does not name one machine")
        return str(address)
    # A numeric last label is a mistyped address, never a name.
    if (
        len(host) > 253
        or not _HOSTNAME.fullmatch(host)
        or host.rsplit(".", 1)[-1].isdigit()
    ):
        raise ValueError(
            f"{text!r} is not an IP address or a hostname. Give one machine, "
            "without a scheme, port or netmask: 192.168.1.20 or tablet.local"
        )
    return host


def _resolve(name: str) -> frozenset[str]:
    """The IPv4 addresses ``name`` has now. Blocks; raises ``OSError``.

    The system resolver, so ``.local`` works wherever the machine itself can
    resolve it: natively on macOS and Windows, through nss-mdns on Linux.
    """
    infos = socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_STREAM)
    return frozenset(str(info[4][0]) for info in infos)


def is_this_machine(peer_ip: str, local_ip: str) -> bool:
    """Whether a connection came from this machine.

    ``local_ip`` is the address the connection arrived *at*. A browser here
    that opens the LAN address connects from that same address, so equality
    covers it without listing interfaces — which ``gethostbyname`` cannot do
    on Debian, where the hostname maps to ``127.0.1.1``.
    """
    if peer_ip == local_ip:
        return True
    try:
        return ipaddress.ip_address(peer_ip).is_loopback
    except ValueError:
        return False


def machine_names() -> frozenset[str]:
    """The hostnames a page served by this machine can be addressed by."""
    full = socket.gethostname().lower().rstrip(".")
    short = full.split(".", 1)[0]
    # A machine called "localhost" must not lend that name to a remote page.
    return frozenset({full, short, f"{short}.local"}) - _LOOPBACK_NAMES


class AllowList:
    """The machines named with ``--allow``, asked once per connection.

    Safe to call from any thread: the static server handles each request on
    its own. :meth:`permits` can block on a name lookup, so call it off the
    event loop.
    """

    def __init__(
        self,
        hosts: Iterable[str],
        *,
        resolve: Callable[[str], frozenset[str]] = _resolve,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        #: As given, normalised, without duplicates.
        self.hosts: tuple[str, ...] = tuple(
            dict.fromkeys(parse_host(host) for host in hosts)
        )
        self._addresses = frozenset(h for h in self.hosts if _is_ip(h))
        self._names = tuple(h for h in self.hosts if not _is_ip(h))
        self._resolve = resolve
        self._clock = clock
        # One each, so that waiting for a machine that is switched off holds
        # up only the connections asking about that machine.
        self._locks = {name: threading.Lock() for name in self._names}
        # name -> (when it was looked up, what it was)
        self._seen: dict[str, tuple[float, frozenset[str]]] = {}

    def permits(self, peer_ip: str, local_ip: str) -> bool:
        """Whether a connection from ``peer_ip`` to ``local_ip`` may proceed."""
        if is_this_machine(peer_ip, local_ip) or peer_ip in self._addresses:
            return True
        # The name that last had this address first. An mDNS name that is
        # switched off takes five seconds to fail, and a listed machine
        # should not wait for the others on the list.
        names = sorted(
            self._names,
            key=lambda name: peer_ip not in self._seen.get(name, _UNSEEN)[1],
        )
        return any(peer_ip in self._lookup(name) for name in names)

    def look_up_names(self) -> None:
        """Look up every name, so a typo is reported at startup."""
        for name in self._names:
            self._lookup(name)

    def _lookup(self, name: str) -> frozenset[str]:
        with self._locks[name]:
            when, previous = self._seen.get(name, _UNSEEN)
            if self._clock() - when < LOOKUP_TTL_SECONDS:
                return previous
            try:
                addresses = self._resolve(name)
            except (OSError, UnicodeError) as exc:
                # Not the last known address: another machine may have it now.
                addresses = frozenset()
                error = str(exc)
            else:
                error = "no IPv4 address"
            self._seen[name] = (self._clock(), addresses)
        if addresses != previous or when == _UNSEEN[0]:
            if addresses:
                logger.info(
                    "Allowed machine %s is at %s",
                    name, ", ".join(sorted(addresses)),
                )
            else:
                logger.warning(
                    "Allowed machine %s cannot be found (%s). It is looked "
                    "up again when something connects.",
                    name, error,
                )
        return addresses

    @staticmethod
    def permits_origin(
        origin: str | None, peer_ip: str, local_ip: str
    ) -> bool:
        """Whether a WebSocket from a page at ``origin`` may proceed.

        :meth:`permits` says which machine is connecting; this says whose
        page asked it to. A browser on a listed machine will open a WebSocket
        here for any site it has open, because the same-origin policy does
        not cover WebSockets, so the page has to be one this machine served.

        Compared with this machine's own addresses and names, never with the
        ``Host`` header: under DNS rebinding both name the attacker. Any
        port, as in :data:`aic_dc.rpc.LOOPBACK_ORIGINS`. No ``Origin`` at all
        is not a browser.
        """
        if origin is None:
            return True
        try:
            parts = urlsplit(origin)
            host = parts.hostname
        except ValueError:
            return False
        if parts.scheme not in ("http", "https") or not host:
            return False
        if host == local_ip or host in machine_names():
            return True
        # `localhost` names whichever machine the browser is on, so from any
        # other machine it is that machine's page and not ours.
        return host in _LOOPBACK_NAMES and is_this_machine(peer_ip, local_ip)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def lan_address() -> str | None:
    """The address other machines most likely reach this one at.

    Connecting a UDP socket sends nothing; it only makes the kernel pick the
    source address it would route from.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))
            address = str(sock.getsockname()[0])
    except OSError:
        return None
    return None if address.startswith("127.") else address


def urls_for_others(webapp_port: int, server_port: int) -> list[str]:
    """The URLs a listed machine can open, most convenient first."""
    short = socket.gethostname().lower().split(".", 1)[0]
    hosts = [f"{short}.local"]
    address = lan_address()
    if address is not None:
        hosts.append(address)
    return [f"http://{host}:{webapp_port}/?port={server_port}" for host in hosts]
