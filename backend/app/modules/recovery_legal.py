"""Public legal retrieval. The index is built solely from the reviewed source register."""
from functools import lru_cache
from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
import re

from sqlalchemy import text

DIMENSIONS = 256
ALIASES = {"late": "delay", "delayed": "delay", "overdue": "delay", "dates": "date", "timing": "date",
           "registered": "registration", "certificate": "registration", "filing": "file", "submission": "file",
           "samadhaan": "odr", "facilitation": "msefc", "rates": "rate", "limits": "limit",
           "eligible": "eligibility", "qualifying": "eligibility", "accepted": "acceptance",
           "payments": "payment", "supplier": "supplier", "buyers": "buyer"}
STOP_WORDS = set("the of and a an as for this to with on from it by before at or in is use under".split())


@lru_cache(maxsize=1)
def manifest():
    path = Path(__file__).with_name("recovery_legal_sources.json")
    rows = json.loads(path.read_text(encoding="utf-8"))
    for row in rows:
        if sha256(row["summary"].encode()).hexdigest() != row["sha256"]:
            raise ValueError("Legal passage does not match the reviewed source register")
    return {row["id"]: row for row in rows}


def source(key):
    return manifest()[key]


def tokens(value):
    return {ALIASES.get(word, word) for word in re.findall(r"[a-z0-9]{2,}", value.casefold()) if word not in STOP_WORDS}


def embedding(words):
    vector = [0.0] * DIMENSIONS
    for word in words:
        digest = sha256(word.encode()).digest()
        slot = int.from_bytes(digest[:2], "big") % DIMENSIONS
        vector[slot] += 1 if digest[2] % 2 else -1
    norm = sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def passage_tokens(row):
    return tokens(f"{row['title']} {row['version']} {row['summary']}")


def index_rows():
    from app.modules.recovery_archive import chunks
    return [{"id": row["id"], "sha256": row["sha256"], "vector": json.dumps(embedding(passage_tokens(row)))}
            for row in [*manifest().values(), *chunks()]]


def vector_schema(connection):
    namespace = connection.scalar(text(
        "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON e.extnamespace=n.oid WHERE e.extname='vector'"
    ))
    return connection.dialect.identifier_preparer.quote_identifier(namespace) if namespace else None


def enable_pgvector(connection):
    """Populate the public-only index when the database has pgvector installed."""
    from sqlalchemy.exc import DBAPIError

    namespace = vector_schema(connection)
    if not namespace and connection.scalar(text("SELECT 1 FROM pg_available_extensions WHERE name='vector'")):
        try:
            with connection.begin_nested():
                connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public"))
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) != "42501":
                raise
        namespace = vector_schema(connection)
    if not namespace:
        return False
    vector = f"{namespace}.vector"
    connection.execute(text(
        f"CREATE TABLE IF NOT EXISTS recovery_legal_vectors "
        f"(id varchar(40) PRIMARY KEY, sha256 varchar(64) NOT NULL, embedding {vector}({DIMENSIONS}) NOT NULL)"
    ))
    version = connection.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))
    if tuple(map(int, re.match(r"^\d+\.\d+", version).group().split("."))) >= (0, 5):
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_recovery_legal_cosine ON recovery_legal_vectors "
            f"USING hnsw (embedding {namespace}.vector_cosine_ops)"
        ))
    connection.execute(text(
        f"INSERT INTO recovery_legal_vectors VALUES (:id, :sha256, CAST(:vector AS {vector})) "
        "ON CONFLICT (id) DO UPDATE SET sha256=EXCLUDED.sha256, embedding=EXCLUDED.embedding"
    ), index_rows())
    return True


def retrieve(db, query, *, originals=False):
    from app.modules.recovery_archive import chunks
    words = tokens(query)
    if not words:
        return [], "local"
    candidates = [row for row in (chunks() if originals else manifest().values()) if words & passage_tokens(row)]
    if db.bind.dialect.name == "postgresql" and db.scalar(text("SELECT to_regclass('recovery_legal_vectors')")):
        namespace = vector_schema(db.connection())
        # Match the reviewed chunk hash so a stale index cannot surface a superseded passage.
        results = db.execute(text(
            f"SELECT id, sha256 FROM recovery_legal_vectors "
            f"ORDER BY embedding OPERATOR({namespace}.<=>) CAST(:query AS {namespace}.vector), id"
        ), {"query": json.dumps(embedding(words))})
        permitted = {row["id"]: row for row in candidates}
        matching = [permitted[key] for key, digest in results if key in permitted and permitted[key]["sha256"] == digest]
        if len(matching) == len(candidates):
            return matching[:5], "pgvector"
    vector = embedding(words)

    def score(row):
        terms = passage_tokens(row)
        return -sum(a * b for a, b in zip(vector, embedding(terms), strict=True)), row["id"]

    return sorted(candidates, key=score)[:5], "local"


if __name__ == "__main__":
    from app.db import engine

    if engine.dialect.name != "postgresql":
        raise SystemExit("The public vector index requires PostgreSQL with pgvector.")
    with engine.begin() as connection:
        if not enable_pgvector(connection):
            raise SystemExit("Install pgvector on the database server and enable the vector extension.")
    print("Indexed the approved public legal passages.")

