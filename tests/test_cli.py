"""`ship run` checks the reviewer set-up before anything runs."""

from __future__ import annotations

import sys

import pytest

from shipkit import cli
from shipkit.pipeline import State

GEMINI = """[ship]
[ship.review]
provider = "gemini"
model = "gemini-test"
price_in_per_mtok = 1.25
price_out_per_mtok = 10.0
"""


@pytest.fixture
def proj(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    return tmp_path


@pytest.fixture
def pipelines(monkeypatch):
    """Replace Pipeline: record how it was built, run nothing."""
    made: list[dict] = []

    class FakePipeline:
        def __init__(self, project, cfg, runner, confirm=None, review_client=None, **kw):
            made.append({"cfg": cfg, "review_client": review_client})

        async def run(self, brief, resume):
            return State()

    monkeypatch.setattr(cli, "Pipeline", FakePipeline)
    return made


def test_missing_gemini_key_stops_before_anything_runs(proj, pipelines, capsys):
    (proj / "ship.toml").write_text(GEMINI)
    assert cli.main(["run", "build it"]) == 1
    assert pipelines == []
    assert "GEMINI_API_KEY" in capsys.readouterr().out


def test_google_api_key_is_not_a_substitute(proj, pipelines, monkeypatch):
    (proj / "ship.toml").write_text(GEMINI)
    monkeypatch.setenv("GOOGLE_API_KEY", "google-key")
    assert cli.main(["run", "build it"]) == 1
    assert pipelines == []


def test_gemini_reviewer_is_built_from_config_and_gemini_api_key(proj, pipelines, monkeypatch):
    (proj / "ship.toml").write_text(GEMINI)
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setenv("GOOGLE_API_KEY", "google-key")
    assert cli.main(["run", "build it"]) == 0
    client = pipelines[0]["review_client"]
    assert (client.provider, client.model) == ("gemini", "gemini-test")
    assert client._client._api_client.api_key == "gemini-key"


def test_review_provider_flag_still_needs_model_and_prices(proj, pipelines, capsys, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    assert cli.main(["run", "build it", "--review-provider", "gemini"]) == 1
    assert pipelines == []
    assert "price" in capsys.readouterr().out


def test_review_model_flag_sets_the_outside_model(proj, pipelines, monkeypatch):
    (proj / "ship.toml").write_text(GEMINI)
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    assert cli.main(["run", "x", "--review-model", "gemini-other"]) == 0
    assert pipelines[0]["review_client"].model == "gemini-other"


def test_missing_library_says_how_to_install_it(proj, pipelines, capsys, monkeypatch):
    (proj / "ship.toml").write_text(GEMINI)
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setitem(sys.modules, "google.genai", None)  # import fails
    assert cli.main(["run", "x"]) == 1
    assert "shipkit[gemini]" in capsys.readouterr().out


def test_claude_reviewer_needs_no_client(proj, pipelines):
    assert cli.main(["run", "x"]) == 0
    assert pipelines[0]["review_client"] is None


def test_a_bad_ship_toml_is_reported_not_a_traceback(proj, pipelines, capsys):
    (proj / "ship.toml").write_text('[ship]\n[ship.review]\napi_key = "abc"\n')
    assert cli.main(["run", "x"]) == 1
    out = capsys.readouterr().out
    assert "environment" in out and "abc" not in out
