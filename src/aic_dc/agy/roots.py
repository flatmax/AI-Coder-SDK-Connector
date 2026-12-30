"""Where ``agy`` keeps its configuration, and who owns that directory.

[AG-21](../../../specs5/plan-ag/decisions.md#ag-21) in one module. ``agy``
reads its **entire** configuration tree — hooks, MCP config, conversation
store, brain directory — from ``$HOME``, measured, and honours nothing
else: ``XDG_CONFIG_HOME`` loses to it, a repo-level ``.gemini/`` is not
read, and neither are three other spellings a hostile workspace might
plant. So the private config root this app has wanted since
[AG-18](../../../specs5/plan-ag/decisions.md#ag-18) costs one environment
variable, with no package, no privilege and nothing on the command line.

Two roots, and the reason is the hooks file
===========================================
The two ways this app runs ``agy`` want *opposite* contents in the same
``hooks.json``: the **master** engine needs tool calls allowed and routed
to the permission dialog, and the **consultant** needs them all denied.
One file cannot hold both, and a consultation running during a master turn
would have them fighting over it. So:

- :func:`master_root` — **stable**, under this app's own config directory,
  so resume keeps working across restarts while still being isolated from
  the user's ``~/.gemini``.
- :func:`ephemeral` — **one per consultation**, seeded and removed in a
  ``finally``. Concurrency becomes free and a consultation cannot litter
  the master's history or read it.

A third directory exists and is **not** a root: :func:`seed_cache`, which
holds a copy of the vendor's extracted helper binaries so that an ephemeral
root does not pay for them.

What the seed is, and what it is not
====================================
A bare root costs **17 MB and ~1 s** on first use, because ``agy``
re-extracts ``bin/`` and ``builtin/`` into every ``HOME`` it meets.
Symlinking those two directories brings the same root to **228 KB**,
measured 2026-09-11 — and that is the whole mechanism. The first version
of this design also shared ``XDG_CACHE_HOME``; isolating the two showed
``agy`` does not read it, creating ``$HOME/.cache/ms-playwright-go`` (an
empty marker directory) regardless. It is not in :data:`PASSTHROUGH` for
that reason, and the reason is written down because a compound
configuration credited to all of its parts is how the number was wrong the
first time.

**The symlinks point at a copy this app owns.** Linking straight into
``~/.gemini/antigravity-cli/bin`` was measured and did not write back. It
is still refused: "did not write this time" is not "cannot write", and a
vendor upgrade re-extracting its helpers would do so *through* the
symlink, into the exact tree the private root exists to stay out of.

What this is not
================
**It is not containment.** A hook is a callback inside the untrusted
binary; this module moves a directory. Policy holds while ``agy`` routes
every tool through ``PreToolUse`` and honours the verdict — measured
universal at v1.2.1, subagents included — and any code that *does* execute
can still reach ``/home/<user>`` by absolute path. ``bwrap`` remains the
optional hardening tier
([AG-20](../../../specs5/plan-ag/decisions.md#ag-20)), never a
prerequisite.

**It does not migrate anything.** Moving the master root leaves the
existing conversations under the user's own tree, unresumable by the
vendor and unreadable by the subagent scanner, but fully readable in the
UI because this app mirrors its own transcripts. That is
[AG-R-21](../../../specs5/plan-ag/risks.md#ag-r-21), and it is a decision
to accept rather than work to do. Hardlinking them across is **unsafe** —
every conversation database is ``journal_mode=wal`` and SQLite writes
through the inode, so a hardlink would reconnect the two roots this module
exists to separate.

Governing spec: ``specs5/plan-ag/`` — AG-21, AG-18; ``risks.md`` AG-R-18,
AG-R-21.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - not POSIX
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

#: The vendor's directory inside a config root. ``agy`` shares it with the
#: Gemini CLI, which is why it is not named after Antigravity.
VENDOR_DIR = ".gemini"

#: The product's directory inside that. Everything stateful lives here —
#: ``conversations/``, ``brain/``, ``bin/``, ``builtin/``.
PRODUCT_DIR = "antigravity-cli"

#: Our directory inside the app's config directory, holding every root we
#: own. One level of nesting so that ``uninstall`` and a user clearing
#: state have a single thing to remove.
ROOTS_DIR = "agy-roots"

#: The vendor directories worth seeding: extracted helper binaries and the
#: built-in skills. Both are **content-addressed by the vendor's own
#: version**, immutable for the life of an install, and together they are
#: the whole 17 MB.
SEEDED = ("bin", "builtin")

#: An empty file in :data:`VENDOR_DIR` that tells ``agy`` the login in the OS
#: keyring is the one to use. Without it, a build from 1.6.4 on does not look
#: in the keyring at all and exits before its ``init`` frame. See
#: :func:`mark_signed_in`.
SIGN_IN_MARKER = "antigravity-unified-session"

#: The environment ``agy`` is spawned with — this list and nothing else,
#: plus ``HOME``. An allowlist rather than a blocklist because the set of
#: credentials that must not leak into another vendor's agent is open
#: (``ANTHROPIC_API_KEY``, ``AWS_*``, whatever the user exports next) and
#: the set it needs is closed and short.
#:
#: ``DBUS_SESSION_BUS_ADDRESS`` and ``XDG_RUNTIME_DIR`` are **load-bearing,
#: not hygiene**: credentials live in the login keyring over the session
#: bus, so dropping them does not degrade auth, it removes it. Both were
#: measured to survive ``systemd-run --user --scope``, which is how the
#: cgroup identity in AG-18 coexists with this.
#:
#: The proxy and CA entries are here because a corporate network without
#: them looks exactly like an outage, and the display entries because a
#: locked keyring prompts.
PASSTHROUGH = (
    "PATH",
    "TMPDIR",
    "LANG",
    "LANGUAGE",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TERM",
    "USER",
    "LOGNAME",
    # Auth. See above — these are not optional.
    "DBUS_SESSION_BUS_ADDRESS",
    "XDG_RUNTIME_DIR",
    "DISPLAY",
    "WAYLAND_DISPLAY",
    # Networks that are not the developer's.
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    # The vendor's own credentials, for the API-key path this app does not
    # use but the user's shell may be configured for. Nobody else's key is
    # on this list, which is the point of it.
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
)


def user_root() -> Path:
    """The config root ``agy`` would use with no help from us.

    The user's real home, holding the tree their own interactive ``agy``
    writes to. Read for seeding and **never written** once a private root
    exists.
    """
    return Path.home()


def vendor_dir(root: Path | str) -> Path:
    """``<root>/.gemini/antigravity-cli`` — everything stateful."""
    return Path(root) / VENDOR_DIR / PRODUCT_DIR


def brain_dir(root: Path | str) -> Path:
    """Where ``agy`` writes generated images and subagent transcripts.

    The answer to [AG-R-18](../../../specs5/plan-ag/risks.md#ag-r-18): a
    function of the root in use, rather than a module constant frozen at
    import time from the *server's* ``HOME``. With two roots there is no
    single correct value for such a constant, and the failure it produced
    was silent — image collection and every subagent transcript looking
    under a directory the agent had never written to.
    """
    return vendor_dir(root) / "brain"


def announced_brain_dir(conversation_id: str, *paths: object) -> Path | None:
    """:func:`brain_dir` read backwards, out of paths ``agy`` itself sent.

    Every hook payload carries ``transcriptPath`` and
    ``artifactDirectoryPath`` — measured 2026-09-11 on all three events this
    app wired then, and documented as common fields. Both name the
    conversation's own directory, ``<brain_dir>/<conversation_id>``, so the
    directory *above* the component matching ``conversation_id`` is the
    brain directory as the running vendor process understands it. ``None``
    when no path does, which is the ordinary answer for a payload that
    carried neither and for a conversation whose id is empty.

    **Why read it rather than keep deriving it.** :data:`PRODUCT_DIR` is a
    constant, and ``hooks.md`` names two other values for it —
    ``antigravity/`` for Antigravity 2.0 and ``antigravity-ide/`` for the
    IDE. A build of ``agy`` that used either would leave every derived path
    in this package pointing at a directory nothing writes to, and the
    symptom is not an error: subagent tabs would report, accurately and
    uselessly, that the subagent did nothing. That is
    [AG-R-18](../../../specs5/plan-ag/risks.md#ag-r-18)'s failure shape
    arriving from a direction a required argument cannot fix, because the
    caller would be passing the wrong value confidently.

    Matched on the id rather than by counting path components, so it holds
    whatever the vendor nests the logs under: the two payload fields differ
    in depth by three levels
    (``<dir>`` against ``<dir>/.system_generated/logs/transcript_full.jsonl``)
    and one rule reads both.
    """
    if not conversation_id:
        return None
    for raw in paths:
        if not isinstance(raw, str) or not raw:
            continue
        candidate = Path(raw)
        # Deepest first, so a match nearest the file wins. The vendor's own
        # `brain` directory could in principle sit inside a tree that
        # repeats the id; the conversation's directory is the one adjacent
        # to the transcript.
        for step in (candidate, *candidate.parents):
            if step.name == conversation_id and step.parent != step:
                return step.parent
    return None


def mcp_schema_dir(root: Path | str) -> Path:
    """``<root>/.gemini/antigravity-cli/mcp`` — where ``agy`` files tool schemas.

    Not configuration this app writes. ``agy`` writes one JSON file per MCP
    tool here, ``<server>/<tool>.json``, and **reads it back with
    ``view_file`` immediately before every MCP call it makes** — measured
    across every consultation run through the master engine. So a call to
    ``second_opinion`` is always two tool calls at the gate: a read of this
    directory, then the call itself.

    That is [AG-24](../../../specs5/plan-ag/decisions.md#ag-24) § *``agy``
    does not name MCP tools*, and naming the directory here is what makes
    the read an admission rather than an accident: ``tools.py`` classifies
    ``view_file`` as ``read`` with no path scoping, so it works today
    because nothing scopes reads. The day something does, the consultant
    stops being reachable and the symptom is *the model didn't call the
    tool* — no denial to find, nothing in the log, and a feature that
    silently is not there.

    **The subdirectory, never the root**, and that is the security half of
    it: :func:`mcp_config_file` sits under ``<root>/.gemini/config`` and
    holds the consultation listener's bearer token. Admitting the vendor
    directory wholesale to buy the schema reads would put that token inside
    the same admission.
    """
    return vendor_dir(root) / "mcp"


def hooks_file(root: Path | str) -> Path:
    """Where ``agy`` reads hooks inside ``root``.

    Measured as the only location loaded headlessly: a ``hooks.json`` at
    the repo level, at ``<root>/.gemini/hooks.json``, under ``.agy/`` or
    under ``.antigravity/`` is not read at v1.2.1.
    """
    return Path(root) / VENDOR_DIR / "config" / "hooks.json"


def mcp_config_file(root: Path | str) -> Path:
    """Where ``agy`` reads its MCP servers inside ``root``.

    The sibling of :func:`hooks_file`, and measured in the same place:
    ``$HOME/.gemini/config/mcp_config.json``. Since the root is this app's
    own, nothing else writes this file and it can be rewritten from
    scratch at every spawn.
    """
    return Path(root) / VENDOR_DIR / "config" / "mcp_config.json"


def write_mcp_config(root: Path | str, config: Mapping[str, object]) -> Path:
    """Write ``config`` as the root's MCP configuration. Returns the path.

    **This file holds a bearer token**, so three things are deliberate.

    It is written *atomically* — a temporary file in the same directory,
    then :func:`os.replace` — because ``agy`` reads it during startup and a
    truncated read is a session that silently has no consultant. Writing in
    place would put a window of a few bytes between two spawns.

    It is ``0600`` inside a ``0700`` directory, both set explicitly rather
    than left to whatever ``umask`` the app was launched under. A umask of
    ``0022`` is the common default and would make a credential
    world-readable.

    And it is written **unconditionally at every start**, overwriting
    whatever a previous run left. The alternative — blanking the file on
    exit — is a promise a crash does not keep, and a stale entry names a
    port this process no longer listens on with a token it no longer
    honours, which is a confusing failure rather than a safe one.
    """
    target = mcp_config_file(root)
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        parent.chmod(0o700)
    handle, temporary = tempfile.mkstemp(dir=parent, prefix=".mcp_config-")
    try:
        os.fchmod(handle, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            json.dump(config, fh, indent=2)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    return target


def clear_mcp_config(root: Path | str) -> bool:
    """Remove the root's MCP configuration. Returns whether there was one.

    The other half of "written unconditionally": a spawn that offers no
    consultant must leave no file behind claiming one, or ``agy`` spends
    its startup dialling a port that answers nothing and the user reads an
    MCP error for a feature that was never switched on.
    """
    try:
        mcp_config_file(root).unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning("Could not remove the MCP config in %s: %s", root, exc)
        return False
    return True


def roots_dir(config_dir: Path | str) -> Path:
    """Every root this app owns, under its own config directory."""
    return Path(config_dir) / ROOTS_DIR


def master_root(config_dir: Path | str) -> Path:
    """The stable root for ``agy``-as-engine.

    Stable because the master resumes: ``--conversation <id>`` finds its
    database under the ``HOME`` it is given, so a root that changed between
    runs would make every previous conversation unreachable — which is
    precisely the one-time cost recorded as AG-R-21 for the *existing*
    conversations, and there is no reason to pay it repeatedly.
    """
    return roots_dir(config_dir) / "master"


def seed_cache(config_dir: Path | str) -> Path:
    """This app's copy of the vendor's extracted helpers.

    Not a config root — nothing is ever spawned against it. It holds only
    :data:`SEEDED`, so that :func:`seed` has something of ours to point at.
    """
    return roots_dir(config_dir) / "seed"


def ensure_seed(config_dir: Path | str, *, source: Path | str | None = None) -> Path | None:
    """Populate the seed cache from an existing install, once.

    Returns the cache when it holds something usable, and ``None`` when
    there is nothing to copy — a first run on a machine where ``agy`` has
    never been used. ``None`` is not an error: the caller simply skips
    seeding and the root pays the 17 MB it was always going to pay,
    once, and can be seeded from next time.

    Copied rather than linked, because the copy is what makes the
    ephemeral roots' symlinks safe to write through.
    """
    cache = seed_cache(config_dir)
    origin = vendor_dir(source if source is not None else user_root())
    present = [name for name in SEEDED if (cache / name).is_dir()]
    if len(present) == len(SEEDED):
        return cache
    for name in SEEDED:
        target = cache / name
        if target.is_dir():
            continue
        available = origin / name
        if not available.is_dir():
            continue
        try:
            cache.mkdir(parents=True, exist_ok=True)
            # Into a sibling and renamed, so an interrupted copy never
            # leaves a half-populated directory that later runs would
            # treat as complete and symlink into every root.
            staging = Path(tempfile.mkdtemp(prefix=f".{name}-", dir=cache))
            shutil.copytree(available, staging / name, symlinks=True)
            os.replace(staging / name, target)
            staging.rmdir()
        except OSError as exc:
            logger.warning("Could not seed %s from %s: %s", target, available, exc)
    return cache if any((cache / name).is_dir() for name in SEEDED) else None


def seed(
    root: Path | str, config_dir: Path | str, *, source: Path | str | None = None
) -> list[str]:
    """Link the seeded directories into ``root``. Returns what was linked.

    Silent and partial by design: a seed that cannot be made is a slower
    first run, not a failure, and raising here would turn a 17 MB tax into
    a consultation that does not happen.

    ``source`` is where the vendor's extracted helpers are copied from the
    first time, defaulting to the user's own install. It is threaded rather
    than assumed so that a caller can say *which* tree it means — which
    matters most to the test suite, where an unstated default would read
    the developer's real ``~/.gemini`` and copy 17 MB per test.
    """
    cache = ensure_seed(config_dir, source=source)
    if cache is None:
        return []
    destination = vendor_dir(root)
    linked: list[str] = []
    for name in SEEDED:
        available = cache / name
        target = destination / name
        if not available.is_dir() or target.exists() or target.is_symlink():
            continue
        try:
            destination.mkdir(parents=True, exist_ok=True)
            target.symlink_to(available, target_is_directory=True)
            linked.append(name)
        except OSError as exc:
            logger.warning("Could not link %s into %s: %s", name, destination, exc)
    return linked


def mark_signed_in(root: Path | str, *, source: Path | str | None = None) -> bool:
    """Carry the user's :data:`SIGN_IN_MARKER` into ``root``, if they have one.

    Returns whether ``root`` has it. The login itself is in the OS keyring,
    which :data:`PASSTHROUGH` already lets ``agy`` reach; this file is what
    makes it look there. Measured on 1.6.4 and 1.6.6, with roots that differed
    only by this file: without it, *"silent auth failed"* and exit 1, with it,
    *"authenticated via keyring"* and an ``init`` frame
    ([AG-R-40](../../../specs5/plan-ag/risks.md#ag-r-40)).

    **Its presence is copied, never its content, and never invented.** The
    file is empty today; anything a later build puts in it is the user's, and
    a failed consultation's root is kept on disk. A machine without the file
    either never signed in or runs an ``agy`` that does not know it.

    A failure is logged and not raised: ``agy`` then says that it could not
    sign in, which :meth:`~aic_dc.agy.session.AgySession.start` reports.
    """
    target = Path(root) / VENDOR_DIR / SIGN_IN_MARKER
    origin = Path(source) if source is not None else user_root()
    if target.exists():
        return True
    if not (origin / VENDOR_DIR / SIGN_IN_MARKER).exists():
        return False
    try:
        target.touch(mode=0o600)
    except OSError as exc:
        logger.warning("Could not mark %s as signed in: %s", root, exc)
        return False
    return True


def prepare(
    root: Path | str, config_dir: Path | str, *, source: Path | str | None = None
) -> Path:
    """Make ``root`` exist, seeded, signed in and ready to be spawned against."""
    root = Path(root)
    vendor_dir(root).mkdir(parents=True, exist_ok=True)
    hooks_file(root).parent.mkdir(parents=True, exist_ok=True)
    seed(root, config_dir, source=source)
    mark_signed_in(root, source=source)
    return root


#: Whether :func:`sweep_consultations` has already run in this process.
#: A set rather than a module-level ``bool`` so the write is an attribute
#: mutation and not a rebinding, which keeps it correct without a
#: ``global`` statement and visible to anything that imported the module.
_SWEPT: set[bool] = set()

#: The file inside a consultation root that its owner holds an exclusive
#: ``flock`` on for as long as the root is in use. A dotfile in what ``agy``
#: sees as ``HOME``, which the vendor never looks at.
LOCK_NAME = ".aic-dc.lock"

#: How old a root with no lock file has to be before the sweep treats it as
#: litter. Two kinds of root have no lock file: one that a process is
#: creating at that moment (between ``mkdtemp`` and the lock, so seconds
#: old), and one made by a version of this app from before the lock existed,
#: which may still be running a consultation in another process. A day is far
#: longer than either can live, and still collects the old litter in the end.
UNLOCKED_GRACE_SECONDS = 24 * 60 * 60


def _hold(root: Path) -> int | None:
    """Take ``root``'s lock and return the descriptor that holds it.

    ``None`` when it cannot be taken. The root is then only protected by
    :data:`UNLOCKED_GRACE_SECONDS`, the same way a root from an older version
    is, which is a narrower safety margin rather than a broken consultation.
    """
    if fcntl is None:
        return None
    try:
        fd = os.open(root / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        logger.warning("Could not create the lock for %s: %s", root, exc)
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        logger.warning("Could not lock %s: %s", root, exc)
        return None
    return fd


def _abandoned(root: Path, now: float) -> tuple[bool, int | None]:
    """Whether nobody owns ``root`` any more, and the lock proving it.

    Owned means some process holds the lock: the kernel releases an
    ``flock`` when its holder dies, ``SIGKILL`` included, so a lock that can
    be taken belongs to nobody. The descriptor comes back still holding the
    lock, so a second sweeper cannot pass the same test while this one is
    still deleting.
    """
    try:
        fd = os.open(root / LOCK_NAME, os.O_RDWR) if fcntl is not None else None
    except FileNotFoundError:
        fd = None
    except OSError:
        return False, None
    if fd is None:
        try:
            return now - root.stat().st_mtime > UNLOCKED_GRACE_SECONDS, None
        except OSError:
            return False, None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False, None
    return True, fd


@contextmanager
def ephemeral(
    config_dir: Path | str,
    *,
    prefix: str = "c-",
    source: Path | str | None = None,
    keep_on_error: bool = False,
) -> Iterator[Path]:
    """A private root for the length of one consultation.

    ``keep_on_error`` leaves the root in place when the block raises, so a
    failed image collection can be inspected rather than reported against
    a directory that no longer exists. Not leaked: the next process's
    :func:`sweep_consultations` takes it out like any other leftover.

    Removed in a ``finally``, which is safe rather than hopeful: measured
    2026-09-11, no process survives ``agy``'s exit holding the private
    ``HOME`` — checked through ``/proc/*/environ`` — and ``rmtree`` on the
    root immediately afterwards raises nothing.

    **The caller must have stopped the session before this block exits**,
    and every caller does: :meth:`AgyConsultant._run` closes the session in
    its own ``finally``, which closes the process *and* the gate, and the
    gate stops the ``systemd`` scope the children were placed in. That
    ordering is the reason the measurement above holds — it is not a
    property of ``agy`` exiting politely, it is a property of the scope
    being torn down first. Reversing the two would leave `rmtree` deleting
    a tree a live process still has open, which on Linux succeeds silently
    and leaves the vendor writing into unlinked inodes.

    Removal failures are logged and swallowed. A consultation that
    succeeded and then could not tidy up has still succeeded, and the
    directory is 228 KB inside a directory this app already owns.

    **Locked for as long as it is in use** (AG-R-38). The block holds an
    exclusive ``flock`` on :data:`LOCK_NAME` inside the root, and
    :func:`sweep_consultations` leaves alone any root whose lock it cannot
    take. Without the lock, another app process starting up deleted this
    root mid-consultation, and the vendor did not stop. It recreated the
    directories and carried on, with no hooks file, so with no gate. A kept
    root drops its lock when the block exits, so it is collected like any
    other leftover.
    """
    parent = roots_dir(config_dir) / "consultations"
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    lock = _hold(root)
    kept = False
    try:
        yield prepare(root, config_dir, source=source)
    except Exception:
        if keep_on_error:
            kept = True
            logger.warning(
                "Keeping the consultation root %s for inspection; it is "
                "removed at the next startup",
                root,
            )
        raise
    finally:
        try:
            if not kept:
                try:
                    shutil.rmtree(root)
                except OSError as exc:
                    logger.warning(
                        "Could not remove the consultation root %s: %s", root, exc
                    )
        finally:
            if lock is not None:
                os.close(lock)


def sweep_consultations(config_dir: Path | str) -> int:
    """Remove consultation roots a previous process left behind.

    Returns how many went. :func:`ephemeral` removes its own in a
    ``finally``, so the only way one survives is a process that did not get
    to run it — ``SIGKILL``, a power cut, an ``os._exit``. Nothing collects
    those otherwise, and each is a small pile of symlinks and a hooks file
    naming a socket that no longer exists.

    **Only roots nobody holds.** This once assumed that before this process
    had opened a root, everything present was somebody else's litter. That
    is wrong whenever two app processes share a config directory: the second
    one to start deleted the first one's live root (AG-R-38, measured
    2026-12-11). The vendor kept running with no hooks file, so with no
    gate. So a root goes only when its owner is provably gone: its
    :data:`LOCK_NAME` lock can be taken, which the kernel guarantees once
    the holder has died. A root with no lock file is only taken after
    :data:`UNLOCKED_GRACE_SECONDS` — see there for which roots those are.

    Still once per process. The lock makes a later sweep safe, but nothing
    a later sweep could collect would be worth the directory walk.
    """
    if _SWEPT:
        return 0
    _SWEPT.add(True)
    parent = roots_dir(config_dir) / "consultations"
    if not parent.is_dir():
        return 0
    now = time.time()
    swept = 0
    for child in sorted(parent.iterdir()):
        if not child.is_dir():
            continue
        abandoned, lock = _abandoned(child, now)
        if not abandoned:
            logger.debug("Leaving the consultation root %s: it may be in use", child)
            continue
        try:
            shutil.rmtree(child)
        except OSError as exc:
            logger.warning("Could not remove the stale consultation root %s: %s", child, exc)
            continue
        finally:
            if lock is not None:
                os.close(lock)
        swept += 1
    if swept:
        logger.info("Removed %d consultation root(s) left by a previous run", swept)
    return swept


def environment(
    root: Path | str, *, base: Mapping[str, str] | None = None
) -> dict[str, str]:
    """The environment to spawn ``agy`` with, and nothing more.

    ``HOME`` is the private root; everything else is whatever
    :data:`PASSTHROUGH` finds in ``base``. Absent names are omitted rather
    than set empty, because an empty ``HTTPS_PROXY`` is not the same
    statement as an unset one.

    **This is the containment, such as it is.** The root moves the vendor's
    files; the allowlist decides what it can read out of this process. A
    spawn that inherited the parent's environment would hand another
    vendor's agent every credential the developer has exported, and the
    root would have done nothing about it.
    """
    source = os.environ if base is None else base
    env = {name: source[name] for name in PASSTHROUGH if source.get(name)}
    env["HOME"] = str(Path(root))
    return env
