"""Tests for the private ``agy`` config root — AG-21 and AG-R-18.

The module under test is ten short functions over path arithmetic, so
asserting that they join strings correctly would be a tautology. What is
worth testing is the three things the design actually turns on, each of
which was a position that changed under measurement:

**The root is the whole configuration.** ``agy`` reads hooks, MCP config,
the conversation store and the brain tree from ``$HOME`` and nothing else,
so every path this module produces has to hang off one directory. A
function that reached for ``Path.home()`` would work perfectly on a
developer's machine with one root and be wrong the moment there were two —
which is AG-R-18, and it is silent.

**The seed is symlinks, not a copy.** A bare root costs 17 MB because the
vendor re-extracts its helpers into every ``HOME``; symlinking two
directories brings it to 228 KB. The symlinks point at a copy this app
owns rather than at the user's tree, and that distinction is load-bearing
rather than fastidious: a vendor upgrade re-extracting through a symlink
would write into the exact directory the private root exists to stay out
of.

**The environment is an allowlist.** The root moves the vendor's files;
the allowlist decides what it can read out of this process. A spawn that
inherited the environment would hand another vendor's agent every
credential the developer has exported, and the root would have done
nothing about it.

Offline. Never reads or writes the real ``~/.gemini`` — see the autouse
fixture in ``tests/conftest.py`` for why that needs saying.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from aic_dc.agy import roots


@pytest.fixture
def vendor_install(tmp_path):
    """A tree shaped like a real ``agy`` install, to seed from."""
    home = tmp_path / "their-home"
    vendor = roots.vendor_dir(home)
    for name in roots.SEEDED:
        (vendor / name).mkdir(parents=True)
        (vendor / name / f"{name}-payload").write_text("x", encoding="utf-8")
    return home


class TestEveryPathHangsOffTheRoot:
    """AG-R-18 as arithmetic: no path here may consult the process.

    The constants these replaced were evaluated at import time from the
    server's own ``HOME``, which is the one root no session ever runs
    against once AG-21 exists.
    """

    @pytest.mark.parametrize(
        "accessor",
        [roots.vendor_dir, roots.brain_dir, roots.hooks_file, roots.mcp_schema_dir],
    )
    def test_it_is_under_the_root_it_was_given(self, tmp_path, accessor):
        assert accessor(tmp_path).is_relative_to(tmp_path)

    @pytest.mark.parametrize(
        "accessor",
        [roots.vendor_dir, roots.brain_dir, roots.hooks_file, roots.mcp_schema_dir],
    )
    def test_two_roots_give_two_answers(self, tmp_path, accessor):
        assert accessor(tmp_path / "a") != accessor(tmp_path / "b")

    def test_the_hooks_file_is_the_one_location_agy_reads(self, tmp_path):
        """Measured at v1.2.1: a ``hooks.json`` at the repo level, at
        ``<root>/.gemini/hooks.json``, under ``.agy/`` or under
        ``.antigravity/`` is not loaded. Only this path is."""
        assert roots.hooks_file(tmp_path) == (
            tmp_path / ".gemini" / "config" / "hooks.json"
        )

    def test_the_mcp_schemas_are_where_agy_files_them(self, tmp_path):
        """AG-24. ``agy`` writes one JSON file per MCP tool here and reads it
        back with ``view_file`` before every MCP call it makes, so this path
        is the consultant's reachability rather than a detail of layout."""
        assert roots.mcp_schema_dir(tmp_path) == (
            tmp_path / ".gemini" / "antigravity-cli" / "mcp"
        )

    def test_it_does_not_contain_the_bearer_token(self, tmp_path):
        """Why the admission names this directory and not the root.

        ``mcp_config.json`` holds the token the consultation listener
        honours. A gate that admitted the vendor directory wholesale to buy
        the schema reads would put that credential inside the same
        allowance.
        """
        assert not roots.mcp_config_file(tmp_path).is_relative_to(
            roots.mcp_schema_dir(tmp_path)
        )

    def test_the_two_roots_are_different_directories(self, tmp_path):
        """The master and a consultation want opposite contents in the
        same file, so sharing one root would have them fighting over it."""
        master = roots.master_root(tmp_path)
        with roots.ephemeral(tmp_path) as consultation:
            assert consultation != master
            assert roots.hooks_file(consultation) != roots.hooks_file(master)

    def test_both_live_under_the_apps_own_config_directory(self, tmp_path):
        """One thing to remove when a user clears state."""
        with roots.ephemeral(tmp_path) as consultation:
            for root in (roots.master_root(tmp_path), consultation):
                assert root.is_relative_to(roots.roots_dir(tmp_path))


class TestTheDirectoryAgyAnnounces:
    """``announced_brain_dir`` — AG-32, AG-R-32.

    :func:`roots.brain_dir` read backwards out of a path the vendor sent,
    so a build whose :data:`roots.PRODUCT_DIR` is not ``antigravity-cli``
    is read rather than mis-derived. Everything here is arithmetic on
    strings: no tree is created, because the payload's paths are the
    subject and they name directories on the *vendor's* disk.
    """

    CONVERSATION = "cd4edb7f-6de3-468f-9815-e76b310a920a"

    def _paths(self, brain: Path) -> tuple[str, str]:
        """The two fields, in the geometry measured on 2026-09-11."""
        directory = brain / self.CONVERSATION
        return (
            str(directory),
            str(directory / ".system_generated" / "logs" / "transcript_full.jsonl"),
        )

    def test_it_recovers_the_directory_our_own_derivation_produces(self, tmp_path):
        """The agreeing case, which is every machine measured so far.

        If this did not hold, the function would be reporting a
        disagreement on every payload and the warning it feeds would be
        noise rather than a tripwire.
        """
        brain = roots.brain_dir(roots.master_root(tmp_path))
        artifact, transcript = self._paths(brain)
        assert roots.announced_brain_dir(self.CONVERSATION, artifact) == brain
        assert roots.announced_brain_dir(self.CONVERSATION, transcript) == brain

    def test_one_rule_reads_both_fields_despite_three_levels_between_them(
        self, tmp_path
    ):
        artifact, transcript = self._paths(tmp_path / "brain")
        assert roots.announced_brain_dir(self.CONVERSATION, artifact, transcript) == (
            roots.announced_brain_dir(self.CONVERSATION, transcript, artifact)
        )

    def test_a_product_directory_we_do_not_derive_is_still_read(self, tmp_path):
        """The whole point. ``hooks.md`` names two other values for
        :data:`roots.PRODUCT_DIR`, and a build using either would leave
        every derived path in this package pointing at a directory nothing
        writes to — with an empty listing, not an error, as the symptom."""
        theirs = tmp_path / ".gemini" / "antigravity-ide" / "brain"
        _artifact, transcript = self._paths(theirs)
        assert roots.announced_brain_dir(self.CONVERSATION, transcript) == theirs
        assert theirs != roots.brain_dir(tmp_path)

    def test_it_holds_whatever_the_vendor_nests_the_logs_under(self, tmp_path):
        """Matched on the id, not by counting components, so a release that
        moved the transcript one directory deeper would not silently return
        the conversation's own directory as the brain."""
        brain = tmp_path / "brain"
        deeper = brain / self.CONVERSATION / "a" / "b" / "c" / "transcript.jsonl"
        assert roots.announced_brain_dir(self.CONVERSATION, str(deeper)) == brain

    def test_the_nearest_match_wins(self):
        """A tree that repeats the id above the conversation's directory.

        The conversation's directory is the one adjacent to the transcript,
        so the search runs deepest-first — otherwise a repeated component
        higher up would name a brain directory that does not exist.
        """
        cid = self.CONVERSATION
        path = f"/data/{cid}/brain/{cid}/.system_generated/logs/transcript.jsonl"
        assert roots.announced_brain_dir(cid, path) == Path(f"/data/{cid}/brain")

    @pytest.mark.parametrize(
        "paths",
        [
            (),
            (None,),
            ("",),
            (7,),
            ([],),
            ({"transcriptPath": "/x"},),
            ("/not/this/conversation/at/all",),
            (None, "", 7),
        ],
    )
    def test_anything_it_cannot_read_is_no_answer(self, paths):
        """``None`` means "keep deriving", which is what this app did
        before it read these fields — so an unreadable payload costs
        nothing rather than producing a confident wrong directory."""
        assert roots.announced_brain_dir(self.CONVERSATION, *paths) is None

    def test_a_conversation_with_no_id_is_no_answer(self, tmp_path):
        """Otherwise a path component matching ``""`` would match the root."""
        _artifact, transcript = self._paths(tmp_path / "brain")
        assert roots.announced_brain_dir("", transcript) is None

    def test_the_first_readable_path_answers(self, tmp_path):
        """Positional, so the caller decides which field it trusts more."""
        first = tmp_path / "one"
        second = tmp_path / "two"
        assert roots.announced_brain_dir(
            self.CONVERSATION,
            str(first / self.CONVERSATION),
            str(second / self.CONVERSATION),
        ) == first


class TestTheSeed:
    """228 KB instead of 17 MB, and where the links point."""

    def test_a_prepared_root_links_rather_than_copies(
        self, tmp_path, vendor_install
    ):
        root = roots.prepare(
            tmp_path / "root", tmp_path / "cfg", source=vendor_install
        )
        for name in roots.SEEDED:
            linked = roots.vendor_dir(root) / name
            assert linked.is_symlink()
            assert (linked / f"{name}-payload").read_text() == "x"

    def test_the_links_point_at_our_copy_and_not_at_the_users_tree(
        self, tmp_path, vendor_install
    ):
        """The refutation that survived being measured *wrong*.

        Linking straight into ``~/.gemini/antigravity-cli/bin`` was tried
        and nothing wrote back through it. It is still refused, because
        "did not write this time" is not "cannot write": a vendor upgrade
        re-extracting its helpers would do so *through* the symlink, into
        the one tree the private root exists to stay out of.
        """
        cfg = tmp_path / "cfg"
        root = roots.prepare(tmp_path / "root", cfg, source=vendor_install)
        for name in roots.SEEDED:
            destination = (roots.vendor_dir(root) / name).resolve()
            assert destination.is_relative_to(roots.seed_cache(cfg))
            assert not destination.is_relative_to(vendor_install)

    def test_the_cache_is_populated_once_and_reused(
        self, tmp_path, vendor_install
    ):
        cfg = tmp_path / "cfg"
        roots.ensure_seed(cfg, source=vendor_install)
        marker = roots.seed_cache(cfg) / "bin" / "bin-payload"
        marker.write_text("touched by us", encoding="utf-8")

        roots.prepare(tmp_path / "second", cfg, source=vendor_install)

        assert marker.read_text() == "touched by us", "it re-copied"

    def test_a_machine_with_no_agy_install_still_gets_a_root(self, tmp_path):
        """``None`` from the seed is an answer, not a failure.

        A first run on a machine where ``agy`` has never been used has
        nothing to copy. The root is still usable; it simply pays the 17 MB
        extraction once, and seeds from itself next time.
        """
        cfg = tmp_path / "cfg"
        assert roots.ensure_seed(cfg, source=tmp_path / "nothing-here") is None
        root = roots.prepare(
            tmp_path / "root", cfg, source=tmp_path / "nothing-here"
        )
        assert roots.hooks_file(root).parent.is_dir()
        assert roots.vendor_dir(root).is_dir()

    def test_a_half_copied_cache_is_never_left_behind(
        self, tmp_path, vendor_install, monkeypatch
    ):
        """Staged and renamed, because the failure mode is silent.

        An interrupted ``copytree`` writing straight into the cache would
        leave a directory that looks complete to every later run — which
        would then symlink a partial toolchain into every root and produce
        a vendor that fails in a way nothing here explains.
        """
        import shutil as real_shutil

        def die(*_a, **_k):
            raise OSError("interrupted")

        monkeypatch.setattr(real_shutil, "copytree", die)
        cfg = tmp_path / "cfg"
        assert roots.ensure_seed(cfg, source=vendor_install) is None
        cache = roots.seed_cache(cfg)
        assert not any((cache / name).exists() for name in roots.SEEDED)


class TestTheSignInMarker:
    """AG-R-40: ``agy`` ignores the keyring login in a root without it.

    Measured on 1.6.4 and again on 1.6.6 with two roots that differed only
    by this empty file: without it ``agy`` exits 1 before ``init``, with it
    the session starts.
    """

    @staticmethod
    def _marker(root):
        return root / ".gemini" / "antigravity-unified-session"

    def test_a_signed_in_user_gets_a_signed_in_root(self, tmp_path, vendor_install):
        self._marker(vendor_install).touch()
        root = roots.prepare(
            tmp_path / "root", tmp_path / "cfg", source=vendor_install
        )
        assert self._marker(root).read_bytes() == b""
        assert self._marker(root).stat().st_mode & 0o777 == 0o600

    def test_a_consultations_root_gets_it_too(self, tmp_path, vendor_install):
        self._marker(vendor_install).touch()
        with roots.ephemeral(tmp_path / "cfg", source=vendor_install) as root:
            assert self._marker(root).is_file()

    def test_a_user_without_one_does_not_get_one(self, tmp_path, vendor_install):
        """Its presence is copied, not assumed. An older ``agy`` never made
        the file, and a machine that never signed in must not claim it did."""
        root = roots.prepare(
            tmp_path / "root", tmp_path / "cfg", source=vendor_install
        )
        assert not self._marker(root).exists()

    def test_only_its_presence_is_copied(self, tmp_path, vendor_install):
        """The file is empty today. If the vendor ever puts something in it,
        that is the user's and does not belong in a kept root."""
        self._marker(vendor_install).write_text("a secret", encoding="utf-8")
        root = roots.prepare(
            tmp_path / "root", tmp_path / "cfg", source=vendor_install
        )
        assert self._marker(root).read_bytes() == b""

    def test_the_stable_root_picks_it_up_at_the_next_start(
        self, tmp_path, vendor_install
    ):
        """The master root outlives an upgrade, so it is checked every time."""
        cfg = tmp_path / "cfg"
        root = roots.prepare(tmp_path / "root", cfg, source=vendor_install)
        self._marker(vendor_install).touch()
        roots.prepare(root, cfg, source=vendor_install)
        assert self._marker(root).is_file()


class TestAConsultationsRoot:
    """One per consultation, removed in a ``finally``."""

    def test_it_is_gone_afterwards(self, tmp_path):
        with roots.ephemeral(tmp_path) as root:
            assert root.is_dir()
        assert not root.exists()

    def test_it_is_gone_even_when_the_consultation_raised(self, tmp_path):
        with pytest.raises(ValueError):
            with roots.ephemeral(tmp_path) as root:
                raise ValueError("the model said something unhelpful")
        assert not root.exists()

    def test_two_consultations_do_not_share_a_hooks_file(self, tmp_path):
        """The reason there are two roots at all, in one assertion."""
        with roots.ephemeral(tmp_path) as first:
            with roots.ephemeral(tmp_path) as second:
                assert first != second
                roots.hooks_file(first).write_text("{}", encoding="utf-8")
                assert not roots.hooks_file(second).exists()

    def test_a_root_a_dead_process_left_behind_is_swept(self, tmp_path):
        """Its lock file is there and nobody holds it."""
        stale = roots.roots_dir(tmp_path) / "consultations" / "c-abandoned"
        stale.mkdir(parents=True)
        (stale / roots.LOCK_NAME).write_text("", encoding="utf-8")
        (stale / "litter").write_text("x", encoding="utf-8")

        assert roots.sweep_consultations(tmp_path) == 1
        assert not stale.exists()

    def test_a_live_root_is_never_swept(self, tmp_path):
        """AG-R-38: the sweep deleted another process's live consultation.

        Measured 2026-12-11. A second process's sweep removed a root while
        the vendor was using it. The vendor recreated the directories and
        carried on with no hooks file, which means no gate: the child's
        ``send_message`` went through without the gate ever seeing it.
        ``flock`` locks belong to the open file description, so a second
        open in this same process is refused exactly as another process's
        would be.
        """
        with roots.ephemeral(tmp_path) as live:
            roots._SWEPT.clear()
            assert roots.sweep_consultations(tmp_path) == 0
            assert roots.hooks_file(live).parent.is_dir()

    def test_a_root_whose_owner_was_killed_is_swept(self, tmp_path):
        """The kernel gives the lock back on ``SIGKILL``, not only on exit."""
        import signal
        import subprocess
        import sys

        root = roots.roots_dir(tmp_path) / "consultations" / "c-killed"
        root.mkdir(parents=True)
        holder = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import fcntl, os, sys, time\n"
                "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)\n"
                "fcntl.flock(fd, fcntl.LOCK_EX)\n"
                "print('held', flush=True)\n"
                "time.sleep(60)\n",
                str(root / roots.LOCK_NAME),
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert holder.stdout.readline().strip() == "held"
            assert roots.sweep_consultations(tmp_path) == 0
            assert root.is_dir()
        finally:
            holder.send_signal(signal.SIGKILL)
            holder.wait()
            holder.stdout.close()

        roots._SWEPT.clear()
        assert roots.sweep_consultations(tmp_path) == 1
        assert not root.exists()

    def test_a_kept_root_is_swept_by_the_next_process(self, tmp_path):
        """Kept for inspection is not the same as still in use."""
        with pytest.raises(ValueError):
            with roots.ephemeral(tmp_path, keep_on_error=True) as kept:
                raise ValueError("no image file")
        assert kept.is_dir()

        assert roots.sweep_consultations(tmp_path) == 1
        assert not kept.exists()

    def test_a_young_root_without_a_lock_is_left_alone(self, tmp_path):
        """Being created right now, or owned by an app from before the lock."""
        young = roots.roots_dir(tmp_path) / "consultations" / "c-unlocked"
        young.mkdir(parents=True)

        assert roots.sweep_consultations(tmp_path) == 0
        assert young.is_dir()

    def test_an_old_root_without_a_lock_is_swept(self, tmp_path):
        old = roots.roots_dir(tmp_path) / "consultations" / "c-from-before"
        old.mkdir(parents=True)
        then = old.stat().st_mtime - roots.UNLOCKED_GRACE_SECONDS - 60
        os.utime(old, (then, then))

        assert roots.sweep_consultations(tmp_path) == 1
        assert not old.exists()

    def test_it_sweeps_once_and_then_never_again(self, tmp_path, monkeypatch):
        """Once per process: the lock makes a later sweep safe, not useful."""
        monkeypatch.setattr(roots, "_SWEPT", set())
        roots.sweep_consultations(tmp_path)

        stale = roots.roots_dir(tmp_path) / "consultations" / "c-stale"
        stale.mkdir(parents=True)
        (stale / roots.LOCK_NAME).write_text("", encoding="utf-8")
        assert roots.sweep_consultations(tmp_path) == 0
        assert stale.is_dir()

    def test_the_suite_cannot_reach_the_real_roots(self):
        """``tests/conftest.py`` redirects the real default config dir.

        Without it, a full run swept the developer's real
        ``~/.config/aic-dc/agy-roots/consultations`` before every test that
        builds ``AgyConsultant(repo)`` with no ``config_dir``.
        """
        real = Path.home() / ".config" / "aic-dc"
        assert real not in roots.roots_dir(real).parents

    def test_sweeping_a_machine_that_has_never_consulted_is_fine(self, tmp_path):
        assert roots.sweep_consultations(tmp_path) == 0


class TestTheEnvironment:
    """An allowlist, and the two entries that are not hygiene."""

    def test_home_is_the_root_and_overrides_the_callers(self, tmp_path):
        env = roots.environment(tmp_path, base={"HOME": "/home/somebody"})
        assert env["HOME"] == str(tmp_path)

    def test_nothing_outside_the_allowlist_survives(self, tmp_path):
        env = roots.environment(
            tmp_path,
            base={
                "PATH": "/usr/bin",
                "ANTHROPIC_API_KEY": "sk-ant-secret",
                "AWS_SECRET_ACCESS_KEY": "also-secret",
                "OPENAI_API_KEY": "third-secret",
            },
        )
        assert env == {"PATH": "/usr/bin", "HOME": str(tmp_path)}

    def test_the_bus_address_is_carried_because_auth_is_on_it(self, tmp_path):
        """Load-bearing, not hygiene.

        Credentials live in the login keyring over the session bus, so
        dropping ``DBUS_SESSION_BUS_ADDRESS`` does not degrade auth — it
        removes it, and the failure arrives as a model that will not answer
        rather than as anything naming an environment variable.
        """
        env = roots.environment(
            tmp_path,
            base={
                "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
                "XDG_RUNTIME_DIR": "/run/user/1000",
            },
        )
        assert env["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"
        assert env["XDG_RUNTIME_DIR"] == "/run/user/1000"

    def test_an_absent_name_is_omitted_rather_than_set_empty(self, tmp_path):
        """``HTTPS_PROXY=`` is not the same statement as an unset one, and
        some clients read the empty string as a proxy at the empty host."""
        env = roots.environment(tmp_path, base={"PATH": "/usr/bin"})
        assert "HTTPS_PROXY" not in env

    def test_an_empty_value_is_treated_as_absent(self, tmp_path):
        env = roots.environment(
            tmp_path, base={"PATH": "/usr/bin", "NO_PROXY": ""}
        )
        assert "NO_PROXY" not in env

    def test_it_reads_the_process_environment_by_default(self, tmp_path, monkeypatch):
        monkeypatch.setenv("TZ", "Australia/Sydney")
        assert roots.environment(tmp_path)["TZ"] == "Australia/Sydney"

    def test_no_credential_of_another_vendors_is_on_the_list(self):
        """The allowlist's whole reason, asserted rather than described.

        ``GEMINI_API_KEY`` and ``GOOGLE_API_KEY`` are there because they are
        *this* vendor's. Anything matching a key-shaped name from somebody
        else would be a credential handed to an agent that has no business
        with it.
        """
        allowed = set(roots.PASSTHROUGH)
        for name in (
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "GITHUB_TOKEN",
            "CLAUDE_CODE_OAUTH_TOKEN",
        ):
            assert name not in allowed

    def test_the_allowlist_has_no_duplicates(self):
        assert len(roots.PASSTHROUGH) == len(set(roots.PASSTHROUGH))

    def test_os_environ_is_not_mutated(self, tmp_path):
        before = dict(os.environ)
        roots.environment(tmp_path)
        assert dict(os.environ) == before


class TestItNeverWritesToTheUsersTree:
    """The property the whole decision exists for."""

    def test_preparing_a_root_touches_nothing_in_the_source(
        self, tmp_path, vendor_install
    ):
        def snapshot():
            return sorted(
                (str(p.relative_to(vendor_install)), p.stat().st_mtime_ns)
                for p in vendor_install.rglob("*")
            )

        before = snapshot()
        roots.prepare(tmp_path / "root", tmp_path / "cfg", source=vendor_install)
        with roots.ephemeral(tmp_path / "cfg", source=vendor_install):
            pass
        assert snapshot() == before

    def test_the_user_root_is_the_only_thing_that_names_the_real_home(self):
        """One function reads ``Path.home()``, and it is read-only.

        Anything else doing so would be AG-R-18 again: a value fixed to the
        server's own configuration, used for a process that was spawned
        against a different one.
        """
        source = Path(roots.__file__).read_text(encoding="utf-8")
        assert source.count("Path.home()") == 1
        # In the one place it is allowed to be. Read from the file rather
        # than called, because ``tests/conftest.py`` redirects the live
        # function precisely so that this suite never reads the real tree.
        assert "return Path.home()" in source


class TestTheMcpConfig:
    """AG-22's credential on disk.

    ``mcp_config.json`` carries a bearer token that buys consultations on
    the user's Claude subscription. The three properties asserted here are
    the ones that were chosen deliberately rather than inherited from
    whatever ``open()`` does by default.
    """

    def entry(self, port=45678, token="tok"):
        return {
            "mcpServers": {
                "aic-dc-claude": {
                    "serverUrl": f"http://127.0.0.1:{port}/mcp",
                    "headers": {"Authorization": f"Bearer {token}"},
                }
            }
        }

    def test_it_lands_where_agy_reads_it(self, tmp_path):
        """Beside ``hooks.json``, which is measured as the only loaded path."""
        root = tmp_path / "root"
        written = roots.write_mcp_config(root, self.entry())
        assert written == root / ".gemini" / "config" / "mcp_config.json"
        assert written.parent == roots.hooks_file(root).parent
        import json

        assert json.loads(written.read_text(encoding="utf-8")) == self.entry()

    def test_the_credential_is_not_world_readable(self, tmp_path):
        """``0600`` in a ``0700`` directory, both set rather than inherited.

        A umask of ``0022`` is the common default, and under it every user
        on a shared machine could read a token that spends this one's
        subscription.
        """
        root = tmp_path / "root"
        written = roots.write_mcp_config(root, self.entry())
        assert oct(written.stat().st_mode & 0o777) == "0o600"
        assert oct(written.parent.stat().st_mode & 0o777) == "0o700"

    def test_a_second_write_replaces_the_first_and_leaves_no_litter(self, tmp_path):
        """Unconditional at every spawn, because blanking on exit is a
        promise a crash does not keep — and a stale entry names a port
        nothing listens on with a token nothing honours."""
        import json

        root = tmp_path / "root"
        roots.write_mcp_config(root, self.entry(port=1, token="old"))
        written = roots.write_mcp_config(root, self.entry(port=2, token="new"))
        body = json.loads(written.read_text(encoding="utf-8"))
        assert "new" in body["mcpServers"]["aic-dc-claude"]["headers"]["Authorization"]
        assert "old" not in written.read_text(encoding="utf-8")
        # The temporary file the atomic write goes through is gone.
        assert sorted(p.name for p in written.parent.iterdir()) == ["mcp_config.json"]

    def test_no_half_written_file_is_ever_visible(self, tmp_path, monkeypatch):
        """`agy` reads this during startup, so a truncated read is a
        session that silently has no consultant."""
        root = tmp_path / "root"
        roots.write_mcp_config(root, self.entry(token="good"))
        target = roots.mcp_config_file(root)

        def explode(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(roots.os, "replace", explode)
        with pytest.raises(OSError):
            roots.write_mcp_config(root, self.entry(token="bad"))
        assert "good" in target.read_text(encoding="utf-8")
        assert sorted(p.name for p in target.parent.iterdir()) == ["mcp_config.json"]

    def test_clearing_removes_it_and_is_idempotent(self, tmp_path):
        root = tmp_path / "root"
        roots.write_mcp_config(root, self.entry())
        assert roots.clear_mcp_config(root) is True
        assert not roots.mcp_config_file(root).exists()
        assert roots.clear_mcp_config(root) is False
