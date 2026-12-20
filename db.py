"""PostgreSQL (asyncpg): ulanish, jadvallar, sozlamalar va adminlar keshi."""
import asyncio
import logging
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

import config

logger = logging.getLogger(__name__)

pool: asyncpg.Pool | None = None

# Sozlamalar va adminlar xotirada saqlanadi (bazaga har safar murojaat qilmaslik uchun).
SETTINGS: dict[str, str] = {}
ADMINS: set[int] = set()

# Neon kabi "uxlaydigan" bazalarda birinchi so'rov ulanishni uzib qo'yishi mumkin — qayta uramiz.
_RETRY_ERRORS = (
    asyncpg.PostgresConnectionError,
    asyncpg.InterfaceError,
    ConnectionError,
    OSError,
    asyncio.TimeoutError,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS admins (
    user_id  BIGINT PRIMARY KEY,
    added_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS users (
    user_id   BIGINT PRIMARY KEY,
    username  TEXT,
    full_name TEXT,
    strikes   INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    kicked_at TIMESTAMP            -- jarima tufayli chiqarilgan vaqt (NULL = chiqarilmagan)
);

CREATE TABLE IF NOT EXISTS tasks (
    id        SERIAL PRIMARY KEY,
    title     TEXT NOT NULL,
    doc_url   TEXT,
    deadline  TIMESTAMP NOT NULL,
    is_closed BOOLEAN NOT NULL DEFAULT FALSE   -- dedlayn tekshirilgan
);

CREATE TABLE IF NOT EXISTS submissions (
    user_id      BIGINT,
    task_id      INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    status       TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected
    level        TEXT,                              -- alo | yaxshi | qoniqarli
    submitted_at TIMESTAMP NOT NULL,
    PRIMARY KEY (user_id, task_id)
);

CREATE TABLE IF NOT EXISTS excuses (
    user_id BIGINT,
    task_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    reason  TEXT,
    status  TEXT NOT NULL DEFAULT 'pending',        -- pending | approved | rejected
    PRIMARY KEY (user_id, task_id)
);

CREATE TABLE IF NOT EXISTS tests (
    id        SERIAL PRIMARY KEY,
    title     TEXT NOT NULL,
    kind      TEXT NOT NULL,                        -- link | bot | poll
    link      TEXT,
    deadline  TIMESTAMP NOT NULL,
    is_closed BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS test_questions (
    test_id  INTEGER REFERENCES tests(id) ON DELETE CASCADE,
    idx      INTEGER,
    question TEXT NOT NULL,
    options  TEXT[] NOT NULL,
    correct  INTEGER NOT NULL,
    PRIMARY KEY (test_id, idx)
);

CREATE TABLE IF NOT EXISTS test_answers (
    test_id     INTEGER REFERENCES tests(id) ON DELETE CASCADE,
    user_id     BIGINT,
    idx         INTEGER,
    option      INTEGER NOT NULL,
    is_correct  BOOLEAN NOT NULL,
    answered_at TIMESTAMP NOT NULL,
    PRIMARY KEY (test_id, user_id, idx)
);

CREATE TABLE IF NOT EXISTS test_results (
    test_id      INTEGER REFERENCES tests(id) ON DELETE CASCADE,
    user_id      BIGINT,
    status       TEXT NOT NULL DEFAULT 'pending',   -- pending | graded | rejected
    correct      INTEGER,
    total        INTEGER,
    level        TEXT,                              -- alo | yaxshi | qoniqarli | yoq
    submitted_at TIMESTAMP NOT NULL,
    PRIMARY KEY (test_id, user_id)
);

CREATE TABLE IF NOT EXISTS poll_map (
    poll_id    TEXT PRIMARY KEY,
    test_id    INTEGER REFERENCES tests(id) ON DELETE CASCADE,
    idx        INTEGER NOT NULL,
    chat_id    BIGINT,
    message_id BIGINT
);

CREATE TABLE IF NOT EXISTS plans (
    id        SERIAL PRIMARY KEY,
    kind      TEXT NOT NULL,                        -- vazifa | test | boshqa
    title     TEXT NOT NULL,
    starts_at TIMESTAMP NOT NULL,
    day_sent  BOOLEAN NOT NULL DEFAULT FALSE,
    hour_sent BOOLEAN NOT NULL DEFAULT FALSE
);
"""


def _now() -> datetime:
    return datetime.now(config.TZ).replace(tzinfo=None)


def _clean_dsn(url: str) -> str:
    """Neon havolasidagi `channel_binding` asyncpg uchun begona parametr — olib tashlaymiz."""
    parts = urlsplit(url)
    query = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() != "channel_binding"
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


async def _retry(run):
    delay = 1.0
    for attempt in range(1, 5):
        try:
            return await run()
        except _RETRY_ERRORS as e:
            if attempt == 4:
                raise
            logger.warning(f"Baza ulanishida xato ({attempt}/4): {e!r} — qayta uriniladi")
            await asyncio.sleep(delay)
            delay *= 2


# ----------------------------------------------------------
# Past darajadagi so'rovlar
# ----------------------------------------------------------
async def fetch(query: str, *args):
    async def run():
        async with pool.acquire() as con:
            return await con.fetch(query, *args)
    return await _retry(run)


async def fetchrow(query: str, *args):
    async def run():
        async with pool.acquire() as con:
            return await con.fetchrow(query, *args)
    return await _retry(run)


async def fetchval(query: str, *args):
    async def run():
        async with pool.acquire() as con:
            return await con.fetchval(query, *args)
    return await _retry(run)


async def execute(query: str, *args):
    async def run():
        async with pool.acquire() as con:
            return await con.execute(query, *args)
    return await _retry(run)


async def in_transaction(body):
    """`body(con)` ni bitta tranzaksiyada bajaradi (xato bo'lsa hammasi bekor qilinadi)."""
    async def run():
        async with pool.acquire() as con:
            async with con.transaction():
                return await body(con)
    return await _retry(run)


# ----------------------------------------------------------
# Ishga tushirish
# ----------------------------------------------------------
async def init():
    global pool
    # statement_cache_size=0: Neon/Supabase pooler (pgbouncer) bilan ham ishlashi uchun
    pool = await asyncpg.create_pool(
        dsn=_clean_dsn(config.DATABASE_URL),
        min_size=0,
        max_size=5,
        max_inactive_connection_lifetime=60,
        timeout=30,
        command_timeout=30,
        statement_cache_size=0,
    )

    async def ensure_schema():
        async with pool.acquire() as con:
            await con.execute(SCHEMA)

    await _retry(ensure_schema)
    await execute(
        "INSERT INTO admins (user_id, added_at) VALUES ($1, $2) ON CONFLICT (user_id) DO NOTHING",
        config.OWNER_ID, _now(),
    )
    await load_cache()
    logger.info("PostgreSQL bazasiga ulandi")


async def close():
    if pool:
        await pool.close()


async def load_cache():
    SETTINGS.clear()
    SETTINGS.update({r["key"]: r["value"] for r in await fetch("SELECT key, value FROM settings")})
    ADMINS.clear()
    ADMINS.update(r["user_id"] for r in await fetch("SELECT user_id FROM admins"))
    ADMINS.add(config.OWNER_ID)


# ----------------------------------------------------------
# Sozlamalar
# ----------------------------------------------------------
def get_setting(key: str, default: str | None = None) -> str | None:
    return SETTINGS.get(key, default)


def get_int(key: str, default: int) -> int:
    try:
        return int(SETTINGS.get(key, default))
    except (TypeError, ValueError):
        return default


async def set_setting(key: str, value) -> None:
    await execute(
        "INSERT INTO settings (key, value) VALUES ($1, $2) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        key, str(value),
    )
    SETTINGS[key] = str(value)


def group_id() -> int:
    return get_int("group_id", 0)


def channel_id() -> str:
    return get_setting("channel_id", "") or ""


# ----------------------------------------------------------
# Adminlar
# ----------------------------------------------------------
async def add_admin(user_id: int) -> None:
    await execute(
        "INSERT INTO admins (user_id, added_at) VALUES ($1, $2) ON CONFLICT (user_id) DO NOTHING",
        user_id, _now(),
    )
    ADMINS.add(user_id)


async def remove_admin(user_id: int) -> None:
    await execute("DELETE FROM admins WHERE user_id = $1", user_id)
    ADMINS.discard(user_id)


# ----------------------------------------------------------
# Foydalanuvchilar
# ----------------------------------------------------------
async def get_user(user_id: int):
    return await fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)


async def upsert_user(user, activate: bool = False) -> None:
    """Foydalanuvchini yozadi/yangilaydi. activate=True bo'lsa faollashtiradi
    (jarima bilan chiqarilgan a'zo admin ruxsatisiz faollashmaydi)."""
    await execute(
        """
        INSERT INTO users (user_id, username, full_name) VALUES ($1, $2, $3)
        ON CONFLICT (user_id) DO UPDATE SET
            username  = EXCLUDED.username,
            full_name = EXCLUDED.full_name,
            is_active = CASE WHEN $4::boolean AND users.kicked_at IS NULL
                             THEN TRUE ELSE users.is_active END
        """,
        user.id, user.username, user.full_name, activate,
    )
