import os
import pytest
import psycopg2

ADMIN_DSN = os.environ.get("CHIAL_ADMIN_DSN", "host=127.0.0.1 port=5433 dbname=postgres user=chial")
TEST_DSN = os.environ.get("CHIAL_TEST_DSN", "host=127.0.0.1 port=5433 dbname=chial_test user=chial")


@pytest.fixture(scope="session")
def test_db():
    admin = psycopg2.connect(ADMIN_DSN)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("drop database if exists chial_test")
        cur.execute("create database chial_test")
    admin.close()
    from chial_app.importer.loader import connect, ensure_schema
    conn = connect(TEST_DSN)
    ensure_schema(conn)
    conn.close()
    yield TEST_DSN


@pytest.fixture()
def db(test_db):
    from chial_app.importer.loader import connect
    conn = connect(test_db)
    cur = conn.cursor()
    cur.execute("truncate chial.import_batch, chial.account, chial.party, chial.interest_policy restart identity cascade")
    cur.execute("insert into chial.interest_policy (code, name) values ('STD18', 'std') returning policy_id")
    pid = cur.fetchone()[0]
    cur.execute("insert into chial.account (account_key, display_name, policy_id) values ('A1', 'Test party', %s) returning account_id", (pid,))
    aid = cur.fetchone()[0]
    cur.execute("insert into chial.import_batch (kind, source_file, file_sha256, as_on_excel) values ('dues', 't.xlsx', 'x', date '2026-08-14') returning batch_id")
    bid = cur.fetchone()[0]
    conn.commit()
    yield conn, cur, aid, bid
    conn.rollback()
    conn.close()
