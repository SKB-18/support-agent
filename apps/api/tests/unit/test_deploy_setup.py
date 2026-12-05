import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("deploy_setup", Path(__file__).resolve().parents[4] / "scripts" / "deploy_setup.py")
ds = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ds)


def test_load_ignores_comments_and_strips_quotes(tmp_path):
    f = tmp_path / "e"
    f.write_text('# c\nA=1\nB = "two"\n\nC=\n', encoding="utf-8")
    assert ds.load(f) == {"A": "1", "B": "two", "C": ""}


def test_missing_reports_empty_required():
    assert ds.missing({"GROQ_API_KEY": "x"}) == ["DATABASE_URL", "HF_TOKEN", "SESSION_SECRET"]


def test_space_url_is_hf_slug():
    assert ds.space_url("Some_User", "My_Space") == "https://some-user-my-space.hf.space"
