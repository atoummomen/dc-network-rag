import os

import psycopg
from fastapi import FastAPI

app = FastAPI()


@app.get("/items")
def items() -> list[dict[str, object]]:
    with psycopg.connect(
        host=os.environ["DB_HOST"],
        dbname="inventory",
        user="postgres",
        password=os.environ["DB_PASSWORD"],
        connect_timeout=3,
    ) as conn:
        rows = conn.execute("SELECT id, name, qty FROM items ORDER BY id").fetchall()
    return [{"id": i, "name": n, "qty": q} for i, n, q in rows]
