"""Tests for aic_dc.settings.Settings — Layer 1 (deferred) + 4.4.2.

Covers the RPC surface defined in
specs5/1-foundation/rpc-inventory.md#service-settings-browser--server
plus the collaboration restriction pattern from
specs5/1-foundation/rpc-transport.md.

Strategy mirrors ``test_collab_restrictions.py``:

- Real :class:`ConfigManager` against an isolated user config dir
  (via the ``AIC_DC_CONFIG_HOME`` env var — the documented test hook).
- Stub collab with a configurable ``is_caller_localhost`` return,
  reusing the same pattern from the repo restriction tests.
- Two scenarios per write method — localhost allowed, non-localhost
  rejected with the specific error shape.

Reads are unguarded — we test that they work regardless of collab
state (single-user path AND non-localhost path) because a participant
is explicitly allowed to "browse, search, view."

What the conversion changed here: the whitelist is three JSON files
instead of eight mixed prompt and provider files, ``reload_llm_config``
is gone with the provider it reloaded, ``engine.json`` has no reload RPC
at all, and ``get_config_info`` no longer reports model names — the
model in force is the engine's to report, live.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from aic_dc.agy import consultant as consultant_mod
from aic_dc.config import CONFIG_TYPES, ConfigManager
from aic_dc.settings import Settings


# ---------------------------------------------------------------------------
# Stub collab (same shape as test_collab_restrictions.py)
# ---------------------------------------------------------------------------


class _StubCollab:
    """Minimal collab with a configurable localhost flag."""

    def __init__(self, is_localhost: bool = True) -> None:
        self._is_localhost = is_localhost
        self.call_count = 0

    def is_caller_localhost(self) -> bool:
        self.call_count += 1
        return self._is_localhost


class _RaisingCollab:
    """Collab that raises — used to verify fail-closed behaviour."""

    def is_caller_localhost(self) -> bool:
        raise RuntimeError("collab check failed")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_config_dir(tmp_path, monkeypatch):
    """Redirect user config dir to tmp. Matches test_config.py's fixture."""
    home = tmp_path / "aic-dc-config"
    monkeypatch.setenv("AIC_DC_CONFIG_HOME", str(home))
    return home


@pytest.fixture
def config(isolated_config_dir):
    """A freshly-installed ConfigManager (triggers first-install flow)."""
    return ConfigManager()


@pytest.fixture
def settings(config):
    """A Settings service with no collab attached (single-user mode)."""
    return Settings(config)


# ---------------------------------------------------------------------------
# Shared assertion helper
# ---------------------------------------------------------------------------


def _assert_restricted(result: Any) -> None:
    """Assert ``result`` matches the restricted-error shape."""
    assert isinstance(result, dict)
    assert result.get("error") == "restricted"
    reason = result.get("reason")
    assert isinstance(reason, str) and reason


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------


class TestConstruction:
    def test_holds_config_reference(self, config):
        svc = Settings(config)
        assert svc._config is config

    def test_collab_starts_none(self, settings):
        assert settings._collab is None

    def test_construction_takes_only_the_config(self, config):
        """The ``llm_service`` parameter is gone, not merely unused.

        It existed so that saving ``app.json`` could ask the native
        engine to re-assemble its system prompt. There is no prompt to
        re-assemble, so accepting the argument would invite a caller to
        wire something that would never be consulted.
        """
        with pytest.raises(TypeError):
            Settings(config, llm_service=object())  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# Whitelist
# ---------------------------------------------------------------------------


class TestWhitelist:
    def test_all_whitelisted_types_resolve(self, settings):
        for type_key in CONFIG_TYPES.keys():
            assert settings._resolve_filename(type_key) is not None

    def test_unknown_type_returns_none(self, settings):
        assert settings._resolve_filename("bogus") is None

    def test_the_whitelist_is_the_two_live_files(self, settings):
        assert set(CONFIG_TYPES) == {"engine", "app"}

    def test_retired_types_no_longer_resolve(self, settings):
        """The five types that described the native engine are gone.

        A frontend still asking for one of these gets an error rather
        than an editor onto a file nothing reads. ``litellm`` is the
        important one: ``llm.json`` may still be sitting in a returning
        user's config dir, and offering to edit it would suggest the
        provider settings in it still matter.
        """
        for retired in (
            "litellm",
            "system",
            "system_extra",
            "system_doc",
            "compaction",
            "review",
        ):
            assert settings._resolve_filename(retired) is None, retired

    def test_internal_prompt_not_whitelisted(self, settings):
        # commit.md is loaded internally but not exposed for UI editing.
        assert settings._resolve_filename("commit") is None


# ---------------------------------------------------------------------------
# get_config_content — read, always allowed
# ---------------------------------------------------------------------------


class TestGetConfigContent:
    def test_reads_the_shipped_engine_file(self, settings):
        result = settings.get_config_content("engine")
        assert result["type"] == "engine"
        # Bundled engine.json is a valid JSON object — parse it to
        # confirm we got real content, not a truncated read.
        parsed = json.loads(result["content"])
        assert "cli_path" in parsed

    def test_reads_the_shipped_app_config(self, settings):
        result = settings.get_config_content("app")
        assert result["type"] == "app"
        assert json.loads(result["content"])["doc_index"]["keywords_enabled"]

    def test_unknown_type_returns_error(self, settings):
        result = settings.get_config_content("bogus")
        assert "error" in result
        assert "bogus" in result["error"]

    def test_commit_prompt_not_readable_via_rpc(self, settings):
        # commit.md is intentionally not in the whitelist — even
        # though the file exists, the RPC can't reach it.
        result = settings.get_config_content("commit")
        assert "error" in result

    def test_missing_user_file_returns_empty_content(
        self, settings, isolated_config_dir, config
    ):
        # Delete the file from the user dir AND suppress the
        # upgrade re-copy by seeding the version marker.
        (isolated_config_dir / "engine.json").unlink(missing_ok=True)
        (isolated_config_dir / ".bundled_version").write_text(
            "seeded", encoding="utf-8"
        )
        # Rebuild ConfigManager against the marker so upgrade is a
        # no-op — the file stays missing.
        from unittest.mock import patch
        with patch("aic_dc.config._bundled_version", return_value="seeded"):
            fresh_config = ConfigManager()
        fresh_settings = Settings(fresh_config)
        result = fresh_settings.get_config_content("engine")
        # Empty content — not an error. The Settings UI opens a
        # blank editor for this case; a next save creates the
        # file, a next startup re-copies the bundle default.
        assert result == {"type": "engine", "content": ""}

    def test_read_allowed_for_non_localhost(self, settings):
        # Reads are always allowed, regardless of collab state.
        settings._collab = _StubCollab(is_localhost=False)
        result = settings.get_config_content("engine")
        assert "error" not in result or result.get("error") != "restricted"

    def test_read_allowed_when_collab_raises(self, settings):
        # Reads don't call _check_localhost_only, so even a raising
        # collab doesn't affect them.
        settings._collab = _RaisingCollab()
        result = settings.get_config_content("app")
        assert "content" in result


# ---------------------------------------------------------------------------
# get_config_info — read, always allowed
# ---------------------------------------------------------------------------


class TestGetConfigInfo:
    def test_it_reports_the_dir_and_what_is_retired_in_it(
        self, settings, isolated_config_dir
    ):
        """Two keys, and no model name among them.

        The model names this used to carry belong to the engine: they
        described the native engine's primary/smaller pair, and the model
        actually in force can be changed mid-session through
        ``ClaudeCodeService.set_model``, so reading one from a config file
        here would show the user a value that is merely a default.

        ``retired_files`` is here rather than on an RPC of its own because
        it is one more fact about the same directory.
        """
        assert settings.get_config_info() == {
            "config_dir": str(isolated_config_dir),
            "retired_files": [],
        }

    def test_a_retired_file_on_disk_is_named(
        self, settings, isolated_config_dir
    ):
        """The whole point: the Settings tab can only explain the card
        that vanished if it knows this install had the file."""
        (isolated_config_dir / "system_extra.md").write_text(
            "months of the user's own prompt work\n", encoding="utf-8"
        )
        assert settings.get_config_info()["retired_files"] == [
            "system_extra.md"
        ]

    def test_a_fresh_install_is_told_nothing(
        self, settings, isolated_config_dir
    ):
        """A note naming files the user has never had would be noise,
        and relevance is the only thing this note has going for it."""
        assert settings.get_config_info()["retired_files"] == []

    def test_live_config_files_are_not_called_retired(
        self, settings, isolated_config_dir
    ):
        """engine.json and app.json are current, and both exist."""
        (isolated_config_dir / "engine.json").write_text("{}", encoding="utf-8")
        (isolated_config_dir / "app.json").write_text("{}", encoding="utf-8")
        assert settings.get_config_info()["retired_files"] == []

    def test_allowed_for_non_localhost(self, settings):
        settings._collab = _StubCollab(is_localhost=False)
        info = settings.get_config_info()
        assert "config_dir" in info  # Not restricted.


# ---------------------------------------------------------------------------
# save_config_content — localhost-only
# ---------------------------------------------------------------------------


class TestSaveConfigContent:
    def test_save_overwrites_file(self, settings, isolated_config_dir):
        new_content = json.dumps({"model": "claude-opus-5"}, indent=2)
        result = settings.save_config_content("engine", new_content)
        assert result["status"] == "ok"
        assert result["type"] == "engine"
        assert "warning" not in result
        on_disk = (isolated_config_dir / "engine.json").read_text(
            encoding="utf-8"
        )
        assert on_disk == new_content

    def test_save_creates_directory_if_missing(
        self, settings, isolated_config_dir
    ):
        # Simulate a vanished config dir (rare but possible — manual
        # rm, filesystem corruption). The save path should re-create.
        import shutil
        shutil.rmtree(isolated_config_dir)
        result = settings.save_config_content("engine", "{}")
        assert result["status"] == "ok"
        assert (isolated_config_dir / "engine.json").read_text(
            encoding="utf-8"
        ) == "{}"

    def test_save_unknown_type_rejected(self, settings):
        result = settings.save_config_content("bogus", "content")
        assert "error" in result
        assert result["error"] != "restricted"
        assert "bogus" in result["error"]

    def test_save_commit_prompt_rejected(self, settings):
        # commit.md not in whitelist — save refuses.
        result = settings.save_config_content("commit", "content")
        assert "error" in result

    def test_save_valid_json_no_warning(self, settings, isolated_config_dir):
        content = json.dumps({"model": "claude-sonnet-5", "cli_path": None})
        result = settings.save_config_content("engine", content)
        assert result["status"] == "ok"
        assert result["type"] == "engine"
        assert "warning" not in result

    def test_save_invalid_json_warns_but_writes(
        self, settings, isolated_config_dir
    ):
        broken = "{not valid json"
        result = settings.save_config_content("engine", broken)
        # File was written despite the parse error.
        assert result["status"] == "ok"
        assert "warning" in result
        assert "JSON" in result["warning"]
        on_disk = (isolated_config_dir / "engine.json").read_text(
            encoding="utf-8"
        )
        assert on_disk == broken

    def test_every_whitelisted_file_gets_json_validation(self, settings):
        """All three are ``.json`` now, so the advisory check always runs.

        The old whitelist was mostly markdown prompts, where a save had
        no syntax to get wrong. Every remaining editable file is parsed
        by something at startup, so a malformed save that reported plain
        success would surface as a broken app on the next run instead.
        """
        assert all(name.endswith(".json") for name in CONFIG_TYPES.values())
        for type_key in CONFIG_TYPES:
            result = settings.save_config_content(type_key, "{oops")
            assert "warning" in result, type_key

    def test_save_localhost_allowed(self, settings):
        settings._collab = _StubCollab(is_localhost=True)
        result = settings.save_config_content("engine", "{}")
        assert result["status"] == "ok"

    def test_save_non_localhost_rejected(self, settings, isolated_config_dir):
        original = (isolated_config_dir / "engine.json").read_text(
            encoding="utf-8"
        )
        settings._collab = _StubCollab(is_localhost=False)
        result = settings.save_config_content("engine", '{"model": "sneaky"}')
        _assert_restricted(result)
        # File content unchanged — the write never fired.
        assert (isolated_config_dir / "engine.json").read_text(
            encoding="utf-8"
        ) == original

    def test_save_collab_raises_fails_closed(
        self, settings, isolated_config_dir
    ):
        original = (isolated_config_dir / "engine.json").read_text(
            encoding="utf-8"
        )
        settings._collab = _RaisingCollab()
        result = settings.save_config_content("engine", "{}")
        _assert_restricted(result)
        # File unchanged.
        assert (isolated_config_dir / "engine.json").read_text(
            encoding="utf-8"
        ) == original


# ---------------------------------------------------------------------------
# Per-field save disposition
# ---------------------------------------------------------------------------


def _write_engine(config_dir, mapping: dict[str, Any]) -> None:
    (config_dir / "engine.json").write_text(
        json.dumps(mapping, indent=2), encoding="utf-8"
    )


class TestSaveDisposition:
    """What a save says about where each changed field takes effect.

    The invariant behind these: "a save never shows an unqualified success
    for a field that did not apply"
    (``specs5/5-webapp/settings.md`` § Invariants). The tab can only honour
    it if the save tells it which fields moved.
    """

    def test_an_engine_field_applies_next_session(
        self, settings, isolated_config_dir
    ):
        _write_engine(isolated_config_dir, {"effort": "low"})
        result = settings.save_config_content(
            "engine", json.dumps({"effort": "high"})
        )
        assert result["disposition"] == {
            "compared": True,
            "changed": ["effort"],
            "live": [],
            "next_session": ["effort"],
            "live_control": {},
        }

    def test_the_two_live_fields_name_where_to_reach_them(
        self, settings, isolated_config_dir
    ):
        """Still next-session, because the save calls neither setter.

        ``model`` and ``permission_mode`` are the only fields with a live
        control behind them, and a save is not that control — it writes a
        file. So they are reported as next-session like everything else,
        plus a pointer at the control that would apply them now.
        """
        _write_engine(isolated_config_dir, {})
        result = settings.save_config_content(
            "engine",
            json.dumps({"model": "claude-opus-5", "permission_mode": "plan"}),
        )
        disposition = result["disposition"]
        assert disposition["next_session"] == ["model", "permission_mode"]
        assert disposition["live"] == []
        assert set(disposition["live_control"]) == {"model", "permission_mode"}
        assert all(where for where in disposition["live_control"].values())

    def test_an_unchanged_save_changes_nothing(
        self, settings, isolated_config_dir
    ):
        """A reformat is not a change, so it offers no restart.

        The user who reindents a file and is told a restart would apply
        something learns to ignore the message that matters.
        """
        _write_engine(isolated_config_dir, {"effort": "high"})
        result = settings.save_config_content(
            "engine", json.dumps({"effort": "high"}, indent=8)
        )
        assert result["disposition"]["changed"] == []
        assert result["disposition"]["compared"] is True

    def test_null_and_absent_are_the_same_value(
        self, settings, isolated_config_dir
    ):
        """Both mean "let the CLI decide", so spelling one as the other
        has changed nothing about what the next session runs."""
        _write_engine(isolated_config_dir, {"effort": None})
        result = settings.save_config_content("engine", json.dumps({}))
        assert result["disposition"]["changed"] == []

    def test_a_removed_field_counts_as_changed(
        self, settings, isolated_config_dir
    ):
        """Dropping a key hands the decision back to the CLI."""
        _write_engine(isolated_config_dir, {"effort": "high"})
        result = settings.save_config_content("engine", json.dumps({}))
        assert result["disposition"]["changed"] == ["effort"]
        assert result["disposition"]["next_session"] == ["effort"]

    def test_app_fields_apply_on_the_reload_this_save_triggers(
        self, settings, isolated_config_dir
    ):
        (isolated_config_dir / "app.json").write_text("{}", encoding="utf-8")
        result = settings.save_config_content(
            "app", json.dumps({"doc_index": {"keywords_enabled": True}})
        )
        assert result["disposition"]["live"] == ["doc_index"]
        assert result["disposition"]["next_session"] == []
        # Engine field names mean nothing here, so none are consulted.
        assert result["disposition"]["live_control"] == {}

    def test_an_unreadable_previous_reports_every_field(
        self, settings, isolated_config_dir
    ):
        """``compared`` False, and nothing hidden.

        "Nothing changed" is a claim this call cannot support when it could
        not read what was there before, and it would be wrong in the
        direction that drops a waiting field from the summary.
        """
        (isolated_config_dir / "engine.json").unlink()
        result = settings.save_config_content(
            "engine", json.dumps({"effort": "high", "cli_path": "/usr/bin/claude"})
        )
        assert result["disposition"]["compared"] is False
        assert result["disposition"]["changed"] == ["cli_path", "effort"]

    def test_an_unparseable_previous_reports_every_field(
        self, settings, isolated_config_dir
    ):
        (isolated_config_dir / "engine.json").write_text(
            "{broken", encoding="utf-8"
        )
        result = settings.save_config_content(
            "engine", json.dumps({"effort": "high"})
        )
        assert result["disposition"]["compared"] is False
        assert result["disposition"]["changed"] == ["effort"]

    def test_unparseable_content_has_no_disposition(
        self, settings, isolated_config_dir
    ):
        """Null, not an empty one.

        There is nothing to diff, and an empty ``changed`` list would read
        as "you saved the same file" over a save that broke it. The warning
        is what the tab shows instead.
        """
        result = settings.save_config_content("engine", "{broken")
        assert result["disposition"] is None
        assert "warning" in result

    def test_a_json_array_is_not_an_object(self, settings, isolated_config_dir):
        """Parses, has no top-level keys, and is not a config either."""
        result = settings.save_config_content("engine", "[1, 2]")
        assert result["disposition"] is None

    def test_a_refused_save_carries_no_disposition(self, settings):
        """The restricted shape stays exactly the restricted shape."""
        settings._collab = _StubCollab(is_localhost=False)
        result = settings.save_config_content("engine", "{}")
        assert "disposition" not in result


# ---------------------------------------------------------------------------
# reload_app_config — localhost-only, and the only reload left
# ---------------------------------------------------------------------------


class TestReloadAppConfig:
    def test_reload_picks_up_on_disk_changes(
        self, settings, isolated_config_dir, config
    ):
        original = config.doc_index_config["keywords_top_n"]
        app_json = isolated_config_dir / "app.json"
        data = json.loads(app_json.read_text(encoding="utf-8"))
        data["doc_index"]["keywords_top_n"] = 55
        app_json.write_text(json.dumps(data), encoding="utf-8")
        assert config.doc_index_config["keywords_top_n"] == original
        result = settings.reload_app_config()
        assert result == {"status": "ok"}
        assert config.doc_index_config["keywords_top_n"] == 55

    def test_reload_localhost_allowed(self, settings):
        settings._collab = _StubCollab(is_localhost=True)
        assert settings.reload_app_config() == {"status": "ok"}

    def test_reload_non_localhost_rejected(self, settings):
        settings._collab = _StubCollab(is_localhost=False)
        _assert_restricted(settings.reload_app_config())

    def test_reload_collab_raises_fails_closed(self, settings):
        settings._collab = _RaisingCollab()
        _assert_restricted(settings.reload_app_config())

    def test_reload_reports_a_failure_rather_than_raising(
        self, settings, config, monkeypatch
    ):
        """A broken reload is an error dict, not an RPC exception.

        An exception crossing the RPC boundary reaches the browser as a
        generic transport failure, which tells the user nothing about
        the file they just edited.
        """
        def _boom():
            raise RuntimeError("simulated reload failure")

        monkeypatch.setattr(config, "reload_app_config", _boom)
        result = settings.reload_app_config()
        assert "simulated reload failure" in result["error"]


class TestNoEngineReload:
    """``engine.json`` deliberately has no reload RPC.

    Session options are assembled once, at connect time. A reload call
    would clear a cache nobody reads and report success for a change
    that has not happened — so the honest surface is no method at all,
    and the Settings tab offers a restart instead.
    """

    def test_reload_llm_config_is_gone(self, settings):
        assert not hasattr(settings, "reload_llm_config")

    def test_there_is_no_engine_reload_either(self, settings):
        assert not hasattr(settings, "reload_engine_config")

    def test_engine_is_not_reloadable(self):
        assert Settings.is_reloadable("engine") is False


# ---------------------------------------------------------------------------
# is_reloadable — static helper
# ---------------------------------------------------------------------------


class TestIsReloadable:
    def test_only_app_is_reloadable(self):
        assert Settings.is_reloadable("app") is True
        assert Settings.is_reloadable("engine") is False

    def test_every_whitelisted_type_has_an_answer(self):
        """No type is silently absent from the reload decision."""
        for type_key in CONFIG_TYPES:
            assert isinstance(Settings.is_reloadable(type_key), bool)

    def test_unknown_type_not_reloadable(self):
        assert Settings.is_reloadable("bogus") is False


class TestStandingPermissionRules:
    """AG-15's review-and-revoke half, on the surface that serves it.

    These live on ``Settings`` rather than on the engine adapter, and the
    reason is worth keeping: a standing permission **outlives the session
    that granted it**, so a user must be able to ask what they have granted
    without an engine running — and especially about the engine they are
    not currently using, which is exactly when they are about to switch to
    it.

    There is a second, harder constraint. The engine router holds two
    invariants: ``RPC_SURFACES`` may hide a method on Antigravity and never
    on Claude, and Antigravity exposes nothing Claude does not. Two
    Antigravity-only methods on the engine surface break both, and the
    first attempt at this feature did exactly that before ``get_agy_gate``
    was noticed as the established precedent.
    """

    def _repo(self, config):
        # The same fallback `Settings._rule_store` uses. `repo_root` is
        # None on a bare ConfigManager, and rules are keyed by repository,
        # so a test that keyed on None would be writing to a different
        # store than the one under test and would pass by not looking.
        from pathlib import Path

        return getattr(config, "repo_root", None) or Path.cwd()

    def _rule(self, config):
        from aic_dc.antigravity.rules import derive_rules

        return derive_rules(
            self._repo(config), "run_command", {"command": "ls"}, "exec"
        )[0]

    def _store(self, config):
        from aic_dc.antigravity.rules import RuleStore

        return RuleStore(self._repo(config), config_dir=config.config_dir)

    def test_no_rules_is_a_real_answer_not_an_error(self, settings):
        # "You have granted nothing" is precisely what someone auditing
        # their permissions wants to be told, so this is not a surface that
        # hides when empty.
        result = settings.get_permission_rules()
        assert result["rules"] == []
        assert result["store"]

    def test_a_granted_rule_is_listed_with_an_id(self, settings, config):
        self._store(config).add(self._rule(config))
        rules = settings.get_permission_rules()["rules"]
        assert len(rules) == 1
        assert rules[0]["id"]
        assert rules[0]["label"] == "Always allow run_command(ls)"

    def test_forgetting_removes_it_and_answers_with_what_is_left(
        self, settings, config
    ):
        self._store(config).add(self._rule(config))
        rule_id = settings.get_permission_rules()["rules"][0]["id"]
        result = settings.forget_permission_rule(rule_id)
        assert result["ok"] is True
        # The remaining rules ride back on the answer, so the panel reads
        # its state from the thing it changed rather than predicting it —
        # the invariant chat.md records after three separate instances.
        assert result["rules"] == []
        assert settings.get_permission_rules()["rules"] == []

    def test_forgetting_an_unknown_rule_says_so(self, settings):
        result = settings.forget_permission_rule("nosuchid")
        assert result["error"] == "unknown"
        assert "already have been removed" in result["reason"]

    def test_forgetting_nothing_is_refused(self, settings):
        assert settings.forget_permission_rule("")["error"] == "unknown"

    def test_forgetting_is_localhost_only(self, config):
        """The permission surface, so the same authority rule as resolve.

        Revoking only ever *narrows* what the agent may do, so the
        direction is safe — but the authority question is identical, and
        answering it differently here would make the rule about the
        direction rather than about the surface.
        """
        svc = Settings(config)
        svc._collab = _StubCollab(is_localhost=False)
        _assert_restricted(svc.forget_permission_rule("anything"))

    def test_listing_is_not_localhost_only(self, config):
        # Reading what you have granted is not a privileged act, and a
        # remote viewer who cannot see the rules cannot notice one they
        # would object to.
        svc = Settings(config)
        svc._collab = _StubCollab(is_localhost=False)
        assert "error" not in svc.get_permission_rules()


# ---------------------------------------------------------------------------
# AG-R-15 — the consultant's model, and the vendor it comes from
# ---------------------------------------------------------------------------


def _fake_models(*values):
    """Stand in for `agy models` without a subprocess."""

    async def _loader(_self):
        return [{"value": v, "displayName": v} for v in values]

    return _loader


class TestConsultantModel:
    """The picker AG-R-15 asked for, and the flag that is its whole point."""

    @pytest.fixture(autouse=True)
    def _models(self, monkeypatch):
        monkeypatch.setattr(
            "aic_dc.agy.service.AgyService._list_models",
            _fake_models(
                "gemini-3.8-flash-high",
                "gemini-3.8-flash-low",
                "claude-opus-4-6-thinking",
                "gpt-oss-120b-medium",
            ),
        )

    def test_it_reports_the_pin_by_default(self, settings):
        result = asyncio.run(settings.get_consultant_model())
        assert result["model"] == consultant_mod.DEFAULT_MODEL

    def test_non_google_entries_are_flagged(self, settings):
        """The risk is shown where the choice is made, not only in risks.md."""
        result = asyncio.run(settings.get_consultant_model())
        flagged = {e["value"]: e["second_vendor"] for e in result["models"]}
        assert flagged["gemini-3.8-flash-high"] is False
        assert flagged["gemini-3.8-flash-low"] is False
        assert flagged["claude-opus-4-6-thinking"] is True
        assert flagged["gpt-oss-120b-medium"] is True

    def test_a_choice_survives_a_restart(self, settings, config):
        """The defect this whole change exists to fix, asserted on a *new*
        ConfigManager rather than on the one that wrote the file."""
        asyncio.run(settings.set_consultant_model("gemini-3.8-flash-low"))
        assert ConfigManager().consultant_model == "gemini-3.8-flash-low"

    def test_auto_means_the_accounts_own_choice(self, settings):
        asyncio.run(settings.set_consultant_model("auto"))
        assert ConfigManager().consultant_model is None

    def test_an_unknown_name_is_refused_here_rather_than_by_agy(self, settings):
        result = asyncio.run(settings.set_consultant_model("gemini-9-imaginary"))
        assert result["error"] == "unknown_model"
        assert ConfigManager().consultant_model == consultant_mod.DEFAULT_MODEL

    def test_it_does_not_validate_against_an_empty_list(self, settings, monkeypatch):
        """An empty list means the subprocess failed, not that the account has
        no models. Refusing every name on that basis breaks the picker
        whenever `agy` is briefly unavailable."""
        monkeypatch.setattr(
            "aic_dc.agy.service.AgyService._list_models", _fake_models()
        )
        result = asyncio.run(settings.set_consultant_model("gemini-3.8-flash-low"))
        assert "error" not in result

    def test_writing_is_localhost_only(self, config):
        svc = Settings(config)
        svc._collab = _StubCollab(is_localhost=False)
        _assert_restricted(asyncio.run(svc.set_consultant_model("gemini-3.8-flash-low")))

    def test_reading_is_not(self, config):
        """Matches every other read on this service."""
        svc = Settings(config)
        svc._collab = _StubCollab(is_localhost=False)
        assert "models" in asyncio.run(svc.get_consultant_model())

    def test_the_list_is_read_once(self, settings, monkeypatch):
        """`agy models` is a ~1s subprocess and the answer is a property of
        the account, not of the render."""
        calls = []

        async def _counted(_self):
            calls.append(1)
            return [{"value": "gemini-3.8-flash-high", "displayName": "High"}]

        monkeypatch.setattr("aic_dc.agy.service.AgyService._list_models", _counted)
        asyncio.run(settings.get_consultant_model())
        asyncio.run(settings.get_consultant_model())
        assert len(calls) == 1

    def test_an_empty_answer_is_not_cached(self, settings, monkeypatch):
        """Empty means the subprocess failed. Caching it would make one bad
        moment permanent for the life of the process."""
        answers = [[], [{"value": "gemini-3.8-flash-high", "displayName": "High"}]]

        async def _flaky(_self):
            return answers.pop(0)

        monkeypatch.setattr("aic_dc.agy.service.AgyService._list_models", _flaky)
        assert asyncio.run(settings.get_consultant_model())["models"] == []
        assert asyncio.run(settings.get_consultant_model())["models"] != []


class TestTheAgyGateSurface:
    """Where the gate lives, and the permission AG-21 gave back.

    These three RPCs existed because the hook was installed **globally**,
    into ``~/.gemini/config/hooks.json``. While it was there, every ``agy``
    the user started by hand ran our hook through our socket — sessions
    this app has nothing to do with, gated by a process that might not be
    running. That is a thing to be asked about, so there was a button and
    no default.

    AG-21 moved the hook into a config root this app creates and spawns
    ``agy`` against. Nothing outside ``<config_dir>/agy-roots`` is written
    any more, so the asking is over — but the surface is kept, because "is
    my ``agy`` gated" is still a fair question to be able to ask with no
    engine running, and because somebody has to take the old global entry
    back out.
    """

    def _master_hooks(self, config):
        from aic_dc.agy import roots

        return roots.hooks_file(roots.master_root(config.config_dir))

    def test_installing_writes_into_the_private_root(self, settings, config):
        report = settings.install_agy_gate()
        assert report["state"] == "current"
        assert self._master_hooks(config).is_file()

    def test_installing_does_not_touch_the_users_own_file(
        self, settings, tmp_path, monkeypatch
    ):
        """The whole of what AG-21 bought, in one assertion."""
        from aic_dc.agy import install

        theirs = tmp_path / "their-hooks.json"
        monkeypatch.setattr(install, "GLOBAL_HOOKS", theirs)
        settings.install_agy_gate()
        assert not theirs.exists()

    def test_the_status_reports_the_private_root(self, settings, config):
        assert settings.get_agy_gate()["state"] == "absent"
        settings.install_agy_gate()
        report = settings.get_agy_gate()
        assert report["state"] == "current"
        assert report["path"] == str(self._master_hooks(config))

    def test_a_pre_ag21_entry_in_the_users_file_is_reported(
        self, settings, tmp_path, monkeypatch
    ):
        """Because this app is what put it there.

        A user who granted that permission is entitled to be told it is
        still in force. Silence would be the worst version of the change:
        the code stops writing there, the entry stays, and nothing in the
        app admits it.
        """
        from aic_dc.agy import install

        theirs = tmp_path / "their-hooks.json"
        monkeypatch.setattr(install, "GLOBAL_HOOKS", theirs)
        install.install(tmp_path / "cfg", path=theirs)

        report = settings.get_agy_gate()
        assert report["legacy_global"]["path"] == str(theirs)
        assert report["legacy_global"]["state"] in {"current", "stale"}

    def test_a_clean_machine_reports_no_legacy_entry(
        self, settings, tmp_path, monkeypatch
    ):
        from aic_dc.agy import install

        monkeypatch.setattr(install, "GLOBAL_HOOKS", tmp_path / "their-hooks.json")
        assert settings.get_agy_gate()["legacy_global"]["state"] == "absent"

    def test_uninstalling_removes_both(self, settings, config, tmp_path, monkeypatch):
        """Leaving the global one behind would keep intercepting sessions
        this app knows nothing about, forever, with no surface that even
        mentions it."""
        from aic_dc.agy import install

        theirs = tmp_path / "their-hooks.json"
        monkeypatch.setattr(install, "GLOBAL_HOOKS", theirs)
        install.install(tmp_path / "cfg", path=theirs)
        settings.install_agy_gate()

        result = settings.uninstall_agy_gate()

        assert result["removed"] is True
        assert result["removed_legacy_global"] is True
        assert not self._master_hooks(config).exists()
        assert not theirs.exists()

    def test_uninstalling_leaves_a_strangers_other_hooks_alone(
        self, settings, tmp_path, monkeypatch
    ):
        """The file may be theirs even though our entry is not."""
        from aic_dc.agy import install

        theirs = tmp_path / "their-hooks.json"
        monkeypatch.setattr(install, "GLOBAL_HOOKS", theirs)
        install.install(tmp_path / "cfg", path=theirs)
        data = json.loads(theirs.read_text(encoding="utf-8"))
        data["their-lint-hook"] = {"PreToolUse": []}
        theirs.write_text(json.dumps(data), encoding="utf-8")

        settings.uninstall_agy_gate()

        left = json.loads(theirs.read_text(encoding="utf-8"))
        assert list(left) == ["their-lint-hook"]

    def test_a_broken_command_is_refused_rather_than_written(
        self, settings, config, monkeypatch
    ):
        """`install` probes before it writes, and the button is now mostly
        a way to turn "the gate is stale" into a sentence saying why."""
        from aic_dc.agy import install

        monkeypatch.setattr(
            install, "hook_runs", lambda *_a, **_k: "exit 127: no such file"
        )
        report = settings.install_agy_gate()
        assert report["state"] == "unrunnable"
        assert not self._master_hooks(config).exists()

    def test_both_writes_are_localhost_only(self, settings):
        """They write outside the repository, which is the rule's whole
        criterion — a private root is still not the caller's to change."""
        settings._collab = _StubCollab(is_localhost=False)
        _assert_restricted(settings.install_agy_gate())
        _assert_restricted(settings.uninstall_agy_gate())


# ---------------------------------------------------------------------------
# Settings profiles
# ---------------------------------------------------------------------------


class TestListSettingsProfiles:
    """The profile picker's list: names of settings copies, never contents."""

    @pytest.fixture
    def claude_dir(self, tmp_path, monkeypatch):
        path = tmp_path / "claude"
        path.mkdir()
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(path))
        return path

    def test_lists_both_naming_styles_and_skips_the_base(self, settings, claude_dir):
        for name in (
            "settings.json",
            "settings.local.json",
            "settings.json.work",
            "settings.home.json",
            "credentials.json",
            "stats-cache.json",
        ):
            (claude_dir / name).write_text('{"env": {"SECRET": "x"}}')
        (claude_dir / "settings.json.dir").mkdir()

        report = settings.list_settings_profiles()

        assert report["profiles"] == ["settings.home.json", "settings.json.work"]
        assert "SECRET" not in repr(report)

    def test_a_missing_config_dir_is_an_empty_list(self, settings, claude_dir):
        claude_dir.rmdir()
        assert settings.list_settings_profiles()["profiles"] == []

    def test_a_collaborator_cannot_list_them(self, config, claude_dir):
        (claude_dir / "settings.json.work").write_text("{}")
        svc = Settings(config)
        svc._collab = _StubCollab(is_localhost=False)
        assert "error" in svc.list_settings_profiles()
