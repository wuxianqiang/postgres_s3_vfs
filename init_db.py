import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

load_dotenv()

def main() -> None:
    dsn = os.environ["DATABASE_URL"]
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    with psycopg.connect(dsn) as conn:
        conn.execute(schema)
    print("Database schema initialized.")

if __name__ == "__main__":
    main()
