from __future__ import annotations

import pytest

from shipkit.config import ConfigError, ReviewConfig, load_config, review_api_key

GEMINI = """
[ship.review]
provider = "gemini"
model = "gemini-test"
price_in_per_mtok = 1.25
price_out_per_mtok = 10.0
"""


def write(tmp_path, text):
    (tmp_path / "ship.toml").write_text("[ship]\nmax_retries = 3\n" + text)
    return tmp_path


def test_default_reviewer_is_claude(tmp_path):
    cfg = load_config(write(tmp_path, ""))
    assert cfg.review.provider == "claude"
    assert review_api_key(cfg.review, {}) is None  # nothing needed


def test_gemini_review_settings_are_read(tmp_path):
    cfg = load_config(write(tmp_path, GEMINI + "max_output_tokens = 32000\n"))
    r = cfg.review
    assert (r.provider, r.model, r.price_in_per_mtok, r.price_out_per_mtok) == ("gemini", "gemini-test", 1.25, 10.0)
    assert r.max_output_tokens == 32000
    assert cfg.max_retries == 3  # the rest of [ship] still loads


def test_default_output_limit_leaves_room_for_thinking():
    assert ReviewConfig().max_output_tokens >= 16000


@pytest.mark.parametrize(
    "text,expected",
    [
        ('[ship.review]\nprovider = "gpt"\n', "provider"),
        ('[ship.review]\nprovider = "gemini"\nprice_in_per_mtok = 1.0\nprice_out_per_mtok = 1.0\n', "model"),
        ('[ship.review]\nprovider = "gemini"\nmodel = "m"\nprice_out_per_mtok = 1.0\n', "price_in_per_mtok"),
        ('[ship.review]\nprovider = "gemini"\nmodel = "m"\nprice_in_per_mtok = 1.0\n', "price_out_per_mtok"),
        (GEMINI.replace("1.25", "0.0"), "price_in_per_mtok"),
        (GEMINI.replace("10.0", "-1.0"), "price_out_per_mtok"),
        (GEMINI.replace("1.25", '"cheap"'), "price_in_per_mtok"),
        (GEMINI + "max_output_tokens = 0\n", "max_output_tokens"),
        (GEMINI + "max_request_bytes = -5\n", "max_request_bytes"),
        (GEMINI + "temprature = 0.2\n", "temprature"),  # typos are not silently ignored
    ],
)
def test_bad_review_settings_are_refused(tmp_path, text, expected):
    with pytest.raises(ConfigError) as exc:
        load_config(write(tmp_path, text))
    assert expected in str(exc.value)


@pytest.mark.parametrize("key", ["api_key", "gemini_api_key", "token", "secret", "password"])
def test_secrets_in_ship_toml_are_refused(tmp_path, key):
    with pytest.raises(ConfigError) as exc:
        load_config(write(tmp_path, GEMINI + f'{key} = "abc"\n'))
    assert "environment" in str(exc.value)
    assert "abc" not in str(exc.value)  # never echo the value


def test_secret_at_the_top_level_is_refused_too(tmp_path):
    (tmp_path / "ship.toml").write_text('[ship]\nanthropic_api_key = "sk-xyz"\n')
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path)
    assert "sk-xyz" not in str(exc.value)


def test_gemini_key_comes_only_from_gemini_api_key(tmp_path):
    review = load_config(write(tmp_path, GEMINI)).review
    assert review_api_key(review, {"GEMINI_API_KEY": " k1 "}) == "k1"
    with pytest.raises(ConfigError) as exc:
        review_api_key(review, {"GOOGLE_API_KEY": "k2"})  # not a substitute
    assert "GEMINI_API_KEY" in str(exc.value)
    with pytest.raises(ConfigError):
        review_api_key(review, {"GEMINI_API_KEY": "  "})


def test_the_template_example_is_refused_until_filled_in(tmp_path):
    """Uncommenting the example as shipped must fail loudly, never run with no budget cap."""
    from shipkit.scaffold import TEMPLATES

    lines = (TEMPLATES / "base" / "ship.toml").read_text().splitlines()
    start = lines.index("# [ship.review]")
    block = [ln[2:] for ln in lines[start:] if ln.startswith("# ") and ("=" in ln or "[ship.review]" in ln)]
    (tmp_path / "ship.toml").write_text("[ship]\n" + "\n".join(block) + "\n")
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path)
    assert "price" in str(exc.value)
