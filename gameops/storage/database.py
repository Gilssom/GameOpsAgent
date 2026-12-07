from pathlib import Path

from sqlalchemy import URL, create_engine, text


def create_agent_engine():
    # Never read credentials from the game server's environment or access its DB.
    settings = {}
    for line in (
        (Path(__file__).resolve().parents[2] / ".env")
        .read_text(encoding="utf-8")
        .splitlines()
    ):
        name, sep, value = line.partition("=")
        if sep and name == "GAMEOPS_DB_PASSWORD":
            settings[name] = value
    password = settings.get("GAMEOPS_DB_PASSWORD")
    if not password:
        raise RuntimeError("Agent DB password is not configured")
    url = URL.create(
        "mysql+pymysql",
        username="gameops_agent",
        password=password,
        host="127.0.0.1",
        port=3307,
        database="gameops_agent",
    )
    engine = create_engine(
        url,
        hide_parameters=True,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5, "read_timeout": 10, "write_timeout": 10},
    )
    with engine.connect() as conn:
        if conn.execute(text("SELECT DATABASE()")).scalar_one() != "gameops_agent":
            engine.dispose()
            raise RuntimeError("Unexpected database; refusing operation")
    return engine
