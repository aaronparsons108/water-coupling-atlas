import os

from water_coupling_atlas.settings import load_env_file


def test_env_file_fills_in_but_never_overrides(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(
        "# my settings\n"
        "ATLAS_TEST_KEY='from-file'\n"
        'export ATLAS_TEST_QUOTED="a b"\n'
        "ATLAS_TEST_SHELL=from-file\n"
        "not a setting\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("ATLAS_TEST_KEY", raising=False)
    monkeypatch.delenv("ATLAS_TEST_QUOTED", raising=False)
    monkeypatch.setenv("ATLAS_TEST_SHELL", "from-shell")
    found = load_env_file(env)
    assert found == {
        "ATLAS_TEST_KEY": "from-file",
        "ATLAS_TEST_QUOTED": "a b",
        "ATLAS_TEST_SHELL": "from-file",
    }
    assert os.environ["ATLAS_TEST_KEY"] == "from-file"
    assert os.environ["ATLAS_TEST_QUOTED"] == "a b"
    assert os.environ["ATLAS_TEST_SHELL"] == "from-shell"  # the shell wins
    monkeypatch.delenv("ATLAS_TEST_KEY")
    monkeypatch.delenv("ATLAS_TEST_QUOTED")


def test_missing_env_file_is_fine(tmp_path):
    assert load_env_file(tmp_path / "nope.env") == {}
