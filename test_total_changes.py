import sqlite3
from contextlib import closing

INT32_MAX = 0x7FFFFFFF
POOL_SIZE = 1 << 16  # Evenly divides INT32_MAX + 1.


def main():
    with closing(sqlite3.connect(":memory:")) as con:
        # WITHOUT ROWID makes clearing the table about 15% faster.
        con.execute("CREATE TABLE items (value INTEGER PRIMARY KEY) WITHOUT ROWID")
        con.execute("""
            WITH RECURSIVE n(x) AS (
                VALUES(1) UNION ALL SELECT x + 1 FROM n WHERE x < ?
            )
            INSERT INTO items SELECT x FROM n
        """, (POOL_SIZE,))
        con.commit()

        # The INSERT counted the first pool. Each DELETE counts it again, and
        # ROLLBACK restores the rows without resetting total_changes.
        for _ in range((INT32_MAX + 1) // POOL_SIZE - 1):
            con.execute("DELETE FROM items")
            con.rollback()

        assert con.total_changes == -INT32_MAX - 1
        print(con.total_changes)


if __name__ == "__main__":
    main()
