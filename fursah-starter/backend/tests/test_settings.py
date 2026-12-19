from app.infrastructure.config import Settings


def test_settings_reads_env_file_and_defaults(tmp_path, monkeypatch):
    for var in (
        "OPENROUTER_API_KEY",
        "FURSAH_MODEL_API_KEY",
        "FURSAH_MODEL_NAME",
    ):
        monkeypatch.delenv(var, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "OPENROUTER_API_KEY=sk-from-dotenv\nFURSAH_MODEL_NAME=a:free\n",
        encoding="utf-8",
    )
    loaded = Settings(_env_file=env_file, model_api_key="")
    assert loaded.effective_api_key == "sk-from-dotenv" and loaded.model_name == "a:free"


def test_default_model_name_is_free_tier(monkeypatch):
    monkeypatch.delenv("FURSAH_MODEL_NAME", raising=False)
    assert Settings(_env_file=None).model_name.endswith(":free")
