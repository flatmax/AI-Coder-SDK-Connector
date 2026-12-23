"""RPC transport layer.

Thin wrapper around the :mod:`jrpc_oo` library. Provides:

- Port discovery (:func:`find_available_port`)
- Event-loop reference capture (:class:`EventLoopHandle`) — the
  "capture-at-entry" contract from specs4/3-llm/streaming.md that
  worker threads must use a captured loop reference rather than
  re-acquiring one inside the worker.
- Service registration facade (:class:`RpcServer`) — composition
  over inheritance around :class:`jrpc_oo.JRPCServer`.

Governing specs: ``specs4/1-foundation/rpc-transport.md`` and
``specs4/1-foundation/jrpc-oo.md``.
"""

from __future__ import annotations

import asyncio
import http
import logging
import re
import socket
from typing import TYPE_CHECKING, Any, Coroutine

import websockets
from jrpc_oo import JRPCServer

from aic_dc.broadcast import Broadcaster

if TYPE_CHECKING:
    import concurrent.futures

    from aic_dc.allowlist import AllowList

logger = logging.getLogger(__name__)


# Default starting port for the RPC WebSocket server. Matches the CLI
# default in :mod:`aic_dc.cli` so the two stay in lockstep. Kept as a
# module constant so tests can import the canonical value without
# constructing an ArgumentParser.
DEFAULT_SERVER_PORT = 18080

# How many ports to try when scanning for a free one. Enough that a
# busy developer laptop can still find a free port; not so many that
# a pathological "every port in this range is taken" case hangs the
# user for minutes.
_PORT_SCAN_RANGE = 50

# Default remote-call timeout for jrpc-oo, in seconds. Matches the
# 120s figure in specs4/1-foundation/rpc-transport.md — long enough
# for slow operations (large symbol-index rebuilds, multi-MB diffs)
# but short enough that a truly wedged remote doesn't stall forever.
DEFAULT_REMOTE_TIMEOUT = 120.0

# Maximum WebSocket message size in bytes. The underlying
# ``websockets`` library defaults to 1 MiB, which is too small for
# AIC-DC: users routinely paste screenshots as data URIs inside
# chat_streaming args, and a single 2-megapixel PNG base64-encoded
# easily exceeds 1 MiB. When a frame exceeds the limit the server
# closes with code 1009 and the browser silently reconnects,
# dropping the user's message. 64 MiB is generous enough to cover
# a handful of high-resolution screenshots per message while still
# providing back-pressure against pathological payloads.
DEFAULT_MAX_MESSAGE_SIZE = 64 * 1024 * 1024

# Ceilings for the argument summary in a failed-call log line. A
# string argument is clipped *before* it is repr'd rather than after,
# because a pasted screenshot arrives as a multi-megabyte data URI and
# building its repr only to throw the tail away would cost the same
# memory twice for a log line nobody wants that wide.
_MAX_ARG_CHARS = 120
_MAX_ARGS_CHARS = 400


# ---------------------------------------------------------------------------
# Port discovery
# ---------------------------------------------------------------------------


def find_available_port(
    start: int = DEFAULT_SERVER_PORT,
    max_tries: int = _PORT_SCAN_RANGE,
    host: str = "127.0.0.1",
) -> int:
    """Find the first free port at or after ``start``.

    Binds each candidate port in turn and returns the first one that
    accepts the bind. Probes ``max_tries`` consecutive ports; if none
    are free, raises :class:`OSError`.

    Parameters
    ----------
    start:
        First port to try. Defaults to :data:`DEFAULT_SERVER_PORT`.
    max_tries:
        Number of consecutive ports to probe, inclusive of ``start``.
        Defaults to 50 — enough headroom for a busy developer laptop.
    host:
        Host interface to probe on. Defaults to loopback. Collab mode
        (Layer 4) probes ``"0.0.0.0"`` instead.

    Returns
    -------
    int
        A port number that was free at probe time. There is an
        inherent race — the port might be taken before the caller
        binds — but TOCTOU here just means the caller's
        ``server.start()`` fails with a clean OS error, which is
        better than retrying forever.

    Raises
    ------
    OSError
        When no port in ``[start, start + max_tries)`` is free. The
        message names the probed range so operators can diagnose
        port-exhaustion scenarios.
    """
    last_error: OSError | None = None
    for offset in range(max_tries):
        port = start + offset
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                # SO_REUSEADDR lets us bind right after a previous
                # server on this port has closed but before its
                # TIME_WAIT expires. Important for rapid test cycles
                # and server restarts.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((host, port))
                return port
        except OSError as exc:
            last_error = exc
            continue
    raise OSError(
        f"No available port in range {start}-{start + max_tries - 1} "
        f"on {host}: {last_error}"
    )


# ---------------------------------------------------------------------------
# Event-loop capture
# ---------------------------------------------------------------------------


class EventLoopHandle:
    """Handle to an asyncio event loop captured on the loop's own thread.

    Used by worker threads (LLM streaming, heavy index builds) to
    schedule callbacks back onto the main event loop via
    :meth:`schedule`. The contract from specs4/3-llm/streaming.md:
    callers MUST capture this on the event-loop thread, and MUST
    NOT re-acquire the loop inside a worker thread.

    The handle is a type-safe wrapper around
    :func:`asyncio.run_coroutine_threadsafe` that makes the capture
    point explicit: anywhere ``EventLoopHandle.capture()`` appears
    in code, the surrounding context is the loop's thread; anywhere
    ``.schedule(...)`` appears, the caller is potentially off-thread.
    """

    __slots__ = ("_loop",)

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @classmethod
    def capture(cls) -> EventLoopHandle:
        """Capture the currently-running event loop.

        Must be called from inside a coroutine or a callback scheduled
        on the event loop. Calling from a thread that has no running
        loop raises :class:`RuntimeError` (propagated verbatim from
        :func:`asyncio.get_running_loop` — the diagnostic is already
        clear enough that we don't wrap it).
        """
        return cls(asyncio.get_running_loop())

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        """The captured loop. Exposed for advanced callers; prefer
        :meth:`schedule` for the common case."""
        return self._loop

    def schedule(
        self, coro: Coroutine[Any, Any, Any]
    ) -> concurrent.futures.Future[Any]:
        """Schedule ``coro`` on the captured loop from any thread.

        Thin wrapper around :func:`asyncio.run_coroutine_threadsafe`.
        Returns a :class:`concurrent.futures.Future` — worker threads
        can call ``.result(timeout=...)`` on it to wait for the
        coroutine's result, or fire-and-forget by discarding the
        future.

        Parameters
        ----------
        coro:
            A coroutine object. Typically produced by calling an
            ``async def`` and not awaiting it.
        """
        return asyncio.run_coroutine_threadsafe(coro, self._loop)


# ---------------------------------------------------------------------------
# Failed-call context
# ---------------------------------------------------------------------------
#
# jrpc-oo catches every exception a service method raises and prints one
# line — ``Failed: {e}`` or ``Async method failed: {e}`` — with no method
# name, no arguments and no timestamp (``ExposeClass.expose_all_fns``).
# A real failure therefore reaches the operator as a bare sentence like
# ``Failed: Absolute paths not accepted: /home/you/repo/a.py``, which
# names neither the call that made it nor the caller that will now render
# nothing. That is one half of ``specs5/next.md`` § C2; the browser half
# is the diff viewer treating a failed fetch as empty content.
#
# jrpc-oo is a dependency rather than vendored code, so the print stays.
# What we can do is put a properly-attributed record beside it, and the
# seam is the callback: ``add_class`` leaves a ``{name: wrapper}`` dict on
# the inner server, each wrapper takes ``(params, next_cb)``, and it
# signals failure by calling ``next_cb(error, None)``. Replacing the
# callback sees every error jrpc-oo swallows without touching the method
# itself — which matters, because service methods have Python callers too
# and wrapping *those* would log a handled ``RepoError`` as if it were a
# fault.
#
# What that costs: the exception object is gone by the time the callback
# runs, so this records the message and never a traceback. Recovering the
# traceback means intercepting where the method is called, which is the
# thing above that we are declining to do.


def _summarise_arg(value: Any) -> str:
    """One argument, rendered short and without building a long string.

    Containers are described by shape rather than contents. A log line
    exists to say *which call* failed; the payload that failed with it is
    the browser's to report, and a dict of base64 image data rendered in
    full would bury the method name it sits beside.
    """
    if isinstance(value, str):
        if len(value) > _MAX_ARG_CHARS:
            clipped = value[:_MAX_ARG_CHARS]
            return f"{clipped!r}…(+{len(value) - _MAX_ARG_CHARS} chars)"
        return repr(value)
    if isinstance(value, (bool, int, float, type(None))):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return f"{type(value).__name__}[{len(value)}]"
    if isinstance(value, dict):
        keys = ", ".join(sorted(str(k) for k in value)[:6])
        return "{" + keys + "}"
    return f"<{type(value).__name__}>"


def summarise_rpc_params(params: Any) -> str:
    """The argument list of an RPC call, as a bounded one-line string.

    jrpc-oo delivers browser arguments as ``{"args": [...]}`` and a
    direct call as the bare value; both are flattened here so the log
    line reads like the call the browser made.
    """
    if isinstance(params, dict) and "args" in params:
        args = params["args"]
        if not isinstance(args, list):
            args = [args]
    elif params is None:
        args = []
    else:
        args = [params]
    joined = ", ".join(_summarise_arg(a) for a in args)
    if len(joined) > _MAX_ARGS_CHARS:
        return joined[:_MAX_ARGS_CHARS] + "…"
    return joined


def _with_failure_context(fn_name: str, wrapper: Any) -> Any:
    """Wrap a jrpc-oo method wrapper so failures are logged with context.

    Delegates to ``wrapper`` unchanged and only substitutes the callback,
    so the error the browser receives is byte-identical to the one it
    received before.
    """

    def contextual(params: Any, next_cb: Any) -> Any:
        def logging_cb(error: Any, result: Any = None) -> Any:
            if error is not None:
                logger.error(
                    "RPC %s(%s) failed: %s",
                    fn_name,
                    summarise_rpc_params(params),
                    error,
                )
            return next_cb(error, result)

        return wrapper(params, logging_cb)

    return contextual


# ---------------------------------------------------------------------------
# Service registration facade
# ---------------------------------------------------------------------------


class RpcServer:
    """Composition wrapper around :class:`jrpc_oo.JRPCServer`.

    Exposes only the surface AIC-DC needs — ``start``, ``stop``,
    ``add_service`` — and insulates callers from jrpc-oo's internal
    hooks that aren't part of our contract.

    Layer 4's collab admission flow will extend this by overriding
    :meth:`_create_inner_server`, so the subclass can plug in a
    connection-screening subclass of :class:`JRPCServer` without
    touching the rest of :class:`RpcServer`'s API.

    Host binding — ``host`` is the interface the socket listens on,
    and loopback unless the caller says otherwise. jrpc-oo's own
    ``start`` hardcodes ``"0.0.0.0"``, so :class:`MaxSizeJRPCServer`
    replaces it rather than relying on it. Solo mode has no admission
    flow: this bind is the only thing keeping the LAN off the RPC
    surface, unless ``allowlist`` is given, which then does it per
    connection.
    """

    def __init__(
        self,
        port: int = DEFAULT_SERVER_PORT,
        *,
        host: str = "127.0.0.1",
        remote_timeout: float = DEFAULT_REMOTE_TIMEOUT,
        max_message_size: int = DEFAULT_MAX_MESSAGE_SIZE,
        allowlist: AllowList | None = None,
    ) -> None:
        self._port = port
        self._host = host
        self._allowlist = allowlist
        self._remote_timeout = remote_timeout
        self._max_message_size = max_message_size
        self._inner: JRPCServer | None = None
        self._started = False
        # Constructed here rather than by the inner server, so
        # ``server.broadcaster`` is valid before ``start()`` and stays the
        # same object across one server's life.
        self._broadcaster = Broadcaster()

    @property
    def port(self) -> int:
        """The configured port. Stable for the server's lifetime."""
        return self._port

    @property
    def host(self) -> str:
        """The interface the socket listens on."""
        return self._host

    @property
    def started(self) -> bool:
        """True after :meth:`start` has been awaited successfully."""
        return self._started

    @property
    def broadcaster(self) -> Broadcaster:
        """The per-client server-push senders (AG-R-19).

        Named on the facade as well as on the inner server because it is
        part of the contract now: ``main`` reaches for it to wire the event
        callback, and a collab server exposes the same attribute.
        """
        return self._broadcaster

    def _create_inner_server(self) -> JRPCServer:
        """Construct the inner :class:`JRPCServer`.

        Factory hook — Layer 4's collab subclass overrides this to
        plug in a connection-screening subclass of JRPCServer. The
        base implementation returns a :class:`MaxSizeJRPCServer`
        that raises the ``websockets`` frame-size limit from the
        1 MiB default to :data:`DEFAULT_MAX_MESSAGE_SIZE` —
        necessary for data-URI image payloads in chat_streaming args.
        """
        return MaxSizeJRPCServer(
            port=self._port,
            host=self._host,
            remote_timeout=self._remote_timeout,
            max_size=self._max_message_size,
            broadcaster=self._broadcaster,
            allowlist=self._allowlist,
        )

    async def start(self) -> None:
        """Start listening for WebSocket connections.

        Idempotent — calling on an already-started server logs a
        warning and returns. Callers that want to restart a stopped
        server should construct a new :class:`RpcServer`.

        Raises
        ------
        OSError
            If the port is unavailable. Callers should use
            :func:`find_available_port` first.
        """
        if self._started:
            logger.warning(
                "RpcServer.start() on already-started server (port %d); "
                "ignoring.",
                self._port,
            )
            return
        if self._inner is None:
            self._inner = self._create_inner_server()
        await self._inner.start()
        self._started = True
        logger.info("RPC server started on %s:%d", self._host, self._port)

    async def stop(self) -> None:
        """Close the server and any open connections.

        Idempotent — safe to call on a never-started or already-
        stopped server.
        """
        if self._inner is None or not self._started:
            return
        self._broadcaster.shutdown()
        await self._inner.stop()
        self._started = False
        logger.info("RPC server stopped on %s:%d", self._host, self._port)

    def add_service(self, instance: Any, name: str | None = None) -> None:
        """Register a service instance with jrpc-oo.

        Public methods on ``instance`` become callable over RPC as
        ``<Name>.<method>``. By default the namespace is the Python
        class name of ``instance``. Pass ``name`` to override.

        Must be called before :meth:`start` — jrpc-oo sends the
        method list during the handshake, so registrations after
        connection aren't advertised to the remote.

        Parameters
        ----------
        instance:
            Object whose public methods should be exposed. Methods
            starting with ``_`` are filtered out by jrpc-oo's
            :class:`ExposeClass`.
        name:
            Optional namespace. Defaults to
            ``type(instance).__name__``.

        Raises
        ------
        RuntimeError
            If the server has already been started — jrpc-oo's
            method registration isn't safe to mutate mid-session.
        """
        if self._started:
            raise RuntimeError(
                "Cannot add services after RpcServer has started; "
                "register all services before calling start()."
            )
        if self._inner is None:
            self._inner = self._create_inner_server()
        # jrpc-oo's add_class signature is (instance, obj_name=None).
        # Forward ``name`` verbatim so the caller's override wins.
        self._inner.add_class(instance, name)
        self._install_failure_logging()

    def _install_failure_logging(self) -> None:
        """Give the just-registered service's methods failed-call logging.

        ``add_class`` appends one ``{qualified_name: wrapper}`` dict per
        service to the inner server's ``classes`` list, and
        ``setup_remote`` copies that dict into each remote as it connects.
        Mutating the dict in place — rather than rebuilding it — is what
        makes the substitution reach connections that do not exist yet,
        and registration is required to precede :meth:`start`, so none do.

        Silently does nothing if jrpc-oo stops exposing ``classes``. This
        adds a log line; it is not worth failing a startup over, and the
        test that pins the behaviour is where a version bump reports it.
        """
        classes = getattr(self._inner, "classes", None)
        if not classes:
            return
        exposed = classes[-1]
        if not isinstance(exposed, dict):
            return
        for fn_name, wrapper in list(exposed.items()):
            exposed[fn_name] = _with_failure_context(fn_name, wrapper)


# ---------------------------------------------------------------------------
# Frame-size-aware JRPCServer subclass
# ---------------------------------------------------------------------------


#: What a solo server accepts in a handshake's ``Origin`` header. Binding
#: to loopback keeps other machines out, but not a page on some other site:
#: a browser on this machine will open a WebSocket to ``127.0.0.1`` for any
#: page that asks, because the same-origin policy does not cover WebSockets.
#: Any port, so an SSH tunnel and the Vite server keep working; ``None`` is
#: a client with no ``Origin`` at all, which is not a browser. The pattern
#: is applied with ``fullmatch``, and a sandboxed page's ``null`` fails it.
LOOPBACK_ORIGINS: tuple[re.Pattern[str] | None, ...] = (
    re.compile(r"https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?"),
    None,
)


class MaxSizeJRPCServer(JRPCServer):
    """JRPCServer that raises the ``websockets`` frame-size limit.

    Upstream :meth:`jrpc_oo.JRPCServer.start` hardcodes the
    :func:`websockets.serve` call with no kwarg forwarding, so
    subclassing is the only way to raise the frame-size limit
    without patching jrpc-oo. See :data:`DEFAULT_MAX_MESSAGE_SIZE`
    for the rationale behind the default.
    """

    #: Handed to :func:`websockets.serve`; ``None`` there means no check.
    allowed_origins: tuple[re.Pattern[str] | None, ...] | None = (
        LOOPBACK_ORIGINS
    )

    def __init__(
        self,
        port: int = DEFAULT_SERVER_PORT,
        remote_timeout: int = 60,
        ssl_context: Any = None,
        max_size: int = DEFAULT_MAX_MESSAGE_SIZE,
        broadcaster: Broadcaster | None = None,
        host: str = "127.0.0.1",
        allowlist: AllowList | None = None,
    ) -> None:
        super().__init__(
            port=port,
            remote_timeout=remote_timeout,
            ssl_context=ssl_context,
        )
        self._max_size = max_size
        self.host = host
        self.allowlist = allowlist
        self.broadcaster = (
            broadcaster if broadcaster is not None else Broadcaster()
        )

    # ------------------------------------------------------------------
    # Server-push senders — AG-R-19
    # ------------------------------------------------------------------

    def create_remote(self, ws: Any) -> Any:
        """Create the JRPC remote, and give it a sender.

        This is the seam rather than ``handle_connection`` because both
        connection paths pass through it — the base class's, and
        :meth:`collab.CollabServer._run_admitted_connection` — so one
        override covers a collab server and a solo one alike.

        The websocket is captured here because it is the last place it is
        available: a remote keeps only the transmitter closure over its
        socket, never the socket, and eviction needs to close it.
        """
        remote = super().create_remote(ws)
        try:
            self.broadcaster.attach(remote, ws)
        except Exception:
            # A connection that cannot get a sender still gets to be a
            # connection. It will take no server-push events, which the
            # broadcaster's own warning reports.
            logger.exception("Could not attach a sender for a new client")
        return remote

    def rm_remote(self, event: Any, uuid: str) -> None:
        """Drop the sender before jrpc-oo drops the remote."""
        try:
            self.broadcaster.detach(uuid)
        except Exception:
            logger.exception("Could not detach the sender for %s", uuid)
        super().rm_remote(event, uuid)

    async def _screen(self, connection: Any, request: Any) -> Any:
        """Refuse a handshake ``--allow`` does not cover, with a 403.

        In the handshake rather than in ``handle_connection``, so a refused
        client never has a remote created for it.
        """
        assert self.allowlist is not None
        peer_ip = connection.remote_address[0]
        local_ip = connection.local_address[0]
        # In a thread: a name may have to be looked up.
        if not await asyncio.to_thread(
            self.allowlist.permits, peer_ip, local_ip
        ):
            logger.warning("Refused %s: not on the --allow list", peer_ip)
            return connection.respond(
                http.HTTPStatus.FORBIDDEN, "This machine is not allowed.\n"
            )
        origin = request.headers.get("Origin")
        if not self.allowlist.permits_origin(origin, peer_ip, local_ip):
            logger.warning(
                "Refused a page at %s, open on %s: that is not an address "
                "of this machine. If it is, open the page by IP address or "
                "as <hostname>.local instead", origin, peer_ip,
            )
            return connection.respond(
                http.HTTPStatus.FORBIDDEN, "This page is not allowed.\n"
            )
        return None

    async def start(self) -> None:
        # The allowlist has an origin rule of its own: a listed machine's
        # page comes from this machine's LAN address, not from loopback.
        screened = self.allowlist is not None
        self.ws_server = await websockets.serve(
            self.handle_connection,
            self.host,
            self.port,
            ssl=self.ssl_context,
            max_size=self._max_size,
            origins=None if screened else self.allowed_origins,
            process_request=self._screen if screened else None,
        )
        protocol = "WSS" if self.ssl_context else "WS"
        logger.info(
            "JRPC Server started on %s:%d with %s protocol "
            "(max_size=%d bytes)",
            self.host,
            self.port,
            protocol,
            self._max_size,
        )