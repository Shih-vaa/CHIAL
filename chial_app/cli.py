"""Command line: import a dues workbook, then print app-vs-Excel reconciliation.

  python -m chial_app.cli import  <dues.xlsx> [--dsn ...]
  python -m chial_app.cli recon   <batch_id> [--as-on YYYY-MM-DD] [--csv out.csv]
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import sys

import psycopg2

from .importer.loader import connect, import_workbook

DEFAULT_DSN = os.environ.get("CHIAL_DSN", "host=127.0.0.1 port=5433 dbname=chial user=chial")


def cmd_import(a):
    stats = import_workbook(a.xlsx, a.dsn, note=a.note)
    for k, v in stats.items():
        print(f"  {k}: {v}")


def cmd_recon(a):
    conn = connect(a.dsn)
    cur = conn.cursor()
    cur.execute("select as_on_excel from import_batch where batch_id = %s", (a.batch,))
    as_on = cur.fetchone()[0]
    cur.execute("select * from fn_reconcile(%s, %s)", (a.batch, not a.no_prior_tds))
    rows = cur.fetchall()
    cols = [d[0] for d in cur.description]
    if a.csv:
        with open(a.csv, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            w.writerows(rows)
    by_metric: dict[str, dict[str, int]] = {}
    for r in rows:
        by_metric.setdefault(r[2], {}).setdefault(r[8], 0)
        by_metric[r[2]][r[8]] += 1
    print(f"batch {a.batch} as on {as_on}")
    for m, d in by_metric.items():
        print(f"  {m:20} " + "  ".join(f"{k}={v}" for k, v in sorted(d.items())))


def cmd_pack(a):
    import psycopg2.extras
    from .api import main as api
    api.DSN = a.dsn
    with api.db() as cur:
        data = api.build_verification_pack(cur, a.batch)
    out = a.out or f"reports/verification_batch{a.batch}.xlsx"
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "wb") as fh:
        fh.write(data)
    print("wrote", out)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--dsn", default=DEFAULT_DSN)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("import"); s.add_argument("xlsx"); s.add_argument("--note"); s.set_defaults(fn=cmd_import)
    s = sub.add_parser("recon"); s.add_argument("batch", type=int); s.add_argument("--csv")
    s.add_argument("--no-prior-tds", action="store_true"); s.set_defaults(fn=cmd_recon)
    s = sub.add_parser("pack"); s.add_argument("batch", type=int); s.add_argument("--out"); s.set_defaults(fn=cmd_pack)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
