from gameops.storage.secrets import openai_api_key


def test_local_key_and_environment_precedence(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert openai_api_key(path) is None
    path.write_text(
        'GAMEOPS_DB_PASSWORD=other\nOPENAI_API_KEY="local-test"\n', encoding="utf-8"
    )
    assert openai_api_key(path) == "local-test"
    monkeypatch.setenv("OPENAI_API_KEY", "environment-test")
    assert openai_api_key(path) == "environment-test"
