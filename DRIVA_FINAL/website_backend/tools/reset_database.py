"""DELETES EVERY TABLE (and all the data in them) in the database your .env points to, so you can start fresh.
After this, start the website again: it creates the empty tables by itself, and you sign up again.

Run from the website_backend folder:   python tools/reset_database.py
It shows which database it will wipe and only continues if you type that database's name."""
# HELPER SCRIPT (not part of the website). Use it ONLY to wipe the database completely and start fresh. It is destructive, which is why it asks you to type the database name.
import os, re, sys
# ROOT = the website_backend folder. Added to the import path so the script can reuse the website's own code.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


# Read the .env file so the script connects to the same database as the website.
def load_env(path):
    """Reads NAME=value lines from .env (no extra packages needed)."""
    if not os.path.isfile(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        os.environ.setdefault(k.strip(), v)


# List every table by reading the CREATE TABLE lines of database/schema.sql (so this list is never out of date).
def table_names():
    sql = open(os.path.join(ROOT, "database", "schema.sql"), encoding="utf-8").read()
    return re.findall(r"CREATE TABLE\s+(\w+)", sql, flags=re.I)


# Drop the tables in REVERSE order (children first, parents last) so the foreign-key links never block the deletion.
def drop_all(store):
    """Drops the website's tables, children before parents. Returns how many it dropped."""
    n = 0
    with store._tx() as t:
        for name in reversed(table_names()):
            t.x(f"DROP TABLE IF EXISTS {name}")
            n += 1
    return n


# Run only when started directly (python tools/reset_database.py).
if __name__ == "__main__":
    load_env(os.path.join(ROOT, ".env"))
    from app.config import Config
    from app.store import make_store
    cfg = Config()
    # If no MySQL settings exist there is nothing to delete (local test data is temporary).
    if cfg.storage != "mysql":
        print("Your .env has no MySQL settings, so there is no saved database to delete. (The test database is temporary and clears itself.)")
        sys.exit(0)
    where = cfg.mysql_database if not cfg.mysql_url else cfg.mysql_url.rsplit("/", 1)[-1].split("?")[0]
    host = cfg.mysql_host or "(from MYSQL_URL)"
    # SAFETY: shows exactly which database will be wiped and continues only if the exact database name is typed.
    print(f"This will DELETE ALL TABLES AND DATA in database '{where}' on {host}.")
    if input(f"Type the database name ({where}) to continue, or press Enter to cancel: ").strip() != where:
        print("Cancelled. Nothing was deleted.")
        sys.exit(0)
    # Connect to the database. After this script, the next start of the website recreates the empty tables by itself.
    store = make_store(cfg)
    print(f"Done. Deleted {drop_all(store)} tables. Now start the website again and sign up.")
