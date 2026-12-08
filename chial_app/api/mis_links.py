"""Names and links for the Contract MIS.

Two kinds of link, both editable and undoable:
  * same contract under another name  (contract.canonical_id): BSNL / Bharat Sanchar Nigam Limited, Rare Plant / Rare Planet.
    Nothing is deleted: the v_contract_* views report the linked contract under the canonical id, so unlinking restores both.
  * contract -> party in Party Master (contract.party_id + a manual party_alias so a future import links by itself).
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..importer.xlsheet import norm_name

router = APIRouter(prefix="/api")


def _db():
    from . import main  # resolved at call time so tests can point main.DSN at another database
    return main.db()


# ------------------------------------------------------------------ similarity helpers

def _words(raw: str) -> list[str]:
    s = re.sub(r"\bM\s*/+\s*S\b\.?", " ", raw or "", flags=re.I)
    return [w for w in re.sub(r"[^A-Za-z0-9& ]+", " ", s).upper().split() if w not in ("THE",)]


def _initials(raw: str) -> str:
    return "".join(w[0] for w in _words(raw))


def name_similarity(raw_a: str, raw_b: str) -> float:
    """How alike two licensee names are: wording, shared words, or one being the other's initials (BSNL / Bharat Sanchar Nigam Limited)."""
    na, nb = norm_name(raw_a), norm_name(raw_b)
    if not na or not nb:
        return 0.0
    ta, tb = set(na.split()), set(nb.split())
    jac = len(ta & tb) / len(ta | tb)
    ratio = SequenceMatcher(None, na, nb).ratio()
    short, long_ = sorted([raw_a, raw_b], key=lambda x: len(_words(x)))
    acr = 1.0 if len(_words(short)) == 1 and _words(short)[0] == _initials(long_) else 0.0
    return max(jac, ratio, acr)


def facility_similarity(a: str | None, b: str | None) -> float:
    ta, tb = set(norm_name(a or "").split()), set(norm_name(b or "").split())
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


# ------------------------------------------------------------------ same contract under another name

class MergeIn(BaseModel):
    from_id: int      # the contract that is really the same as ...
    into_id: int      # ... this one (the one whose id the reports keep)
    note: str | None = None


def _canonical(cur, cid: int):
    cur.execute("select contract_id, licensee_name, first_facility, party_id, canonical_id from contract where contract_id = %s", (cid,))
    c = cur.fetchone()
    if not c:
        raise HTTPException(404, f"contract {cid} not found")
    if c["canonical_id"]:
        return _canonical(cur, c["canonical_id"])
    return c


@router.get("/mis/links")
def links():
    with _db() as cur:
        cur.execute("""select c.contract_id, c.licensee_name, c.first_facility, c.canonical_id, k.licensee_name as canonical_name, k.first_facility as canonical_facility,
                              c.canonical_at, c.canonical_note,
                              (select array_agg(distinct m.sheet || ' (' || to_char(m.mis_month, 'Mon YYYY') || ')' order by m.sheet || ' (' || to_char(m.mis_month, 'Mon YYYY') || ')')
                               from contract_fact f join mis_snapshot m using (snapshot_id) where f.contract_id = c.contract_id) as seen_in
                       from contract c join contract k on k.contract_id = c.canonical_id order by c.canonical_at desc""")
        merges = cur.fetchall()
        cur.execute("""select c.contract_id, c.licensee_name, c.licensee_norm, c.first_facility, p.party_id, p.party_code, p.legal_name,
                              (a.source = 'manual') as manual
                       from contract c join party p on p.party_id = c.party_id
                       left join party_alias a on a.alias_norm = c.licensee_norm and a.party_id = p.party_id
                       where c.canonical_id is null and a.source = 'manual' order by c.licensee_name""")
        party_links = cur.fetchall()
        return dict(merges=merges, party_links=party_links)


@router.get("/mis/suggestions/renames")
def rename_suggestions(a: int, b: int, min_score: float = 0.4):
    """Contracts only in sheet A (removed) against contracts only in sheet B (added), best one-to-one pairs first."""
    with _db() as cur:
        cur.execute("""select cmp.contract_id, cmp.status, cmp.monthly_total_a, cmp.monthly_total_b, c.licensee_name, c.first_facility,
                              (select f.category from v_contract_fact f where f.contract_id = cmp.contract_id and f.snapshot_id in (%s, %s)
                               order by (f.snapshot_id = %s) desc limit 1) as category
                       from fn_contract_compare(%s, %s) cmp join contract c using (contract_id) where cmp.status in ('ADDED', 'REMOVED')""", (a, b, b, a, b))
        rows = cur.fetchall()
        removed = [r for r in rows if r["status"] == "REMOVED"]
        added = [r for r in rows if r["status"] == "ADDED"]
        scored = []
        for r in removed:
            for d in added:
                ns, fs = name_similarity(r["licensee_name"], d["licensee_name"]), facility_similarity(r["first_facility"], d["first_facility"])
                same_cat = 1.0 if (r["category"] or "").strip().lower() == (d["category"] or "").strip().lower() else 0.0
                score = 0.5 * ns + 0.3 * fs + 0.2 * same_cat
                why = [x for x in (f"names alike ({ns:.0%})" if ns >= 0.5 else None, f"same facility wording ({fs:.0%})" if fs >= 0.5 else None,
                                   "same category" if same_cat else None) if x]
                scored.append((score, r, d, why))
        used_r, used_a, pairs = set(), set(), []
        for score, r, d, why in sorted(scored, key=lambda t: -t[0]):
            if score < min_score or r["contract_id"] in used_r or d["contract_id"] in used_a:
                continue
            used_r.add(r["contract_id"]); used_a.add(d["contract_id"])
            pairs.append(dict(score=round(score, 3), why=why, removed=r, added=d))
        return dict(pairs=pairs, removed=removed, added=added)


@router.post("/mis/merge")
def merge(body: MergeIn):
    with _db() as cur:
        src, dst = _canonical(cur, body.from_id), _canonical(cur, body.into_id)
        if src["contract_id"] == dst["contract_id"]:
            raise HTTPException(400, "these are already linked as the same contract")
        cur.execute("""select m.sheet from v_contract_fact f join mis_snapshot m using (snapshot_id)
                       where f.contract_id in (%s, %s) group by m.snapshot_id, m.sheet having count(distinct f.contract_id) > 1""", (src["contract_id"], dst["contract_id"]))
        both = [r["sheet"] for r in cur.fetchall()]
        if both:
            raise HTTPException(409, f"both contracts appear in {', '.join(both)}, so they are two different contracts and cannot be the same one")
        cur.execute("update contract set canonical_id = %s where canonical_id = %s", (dst["contract_id"], src["contract_id"]))   # re-point earlier links
        cur.execute("update contract set canonical_id = %s, canonical_at = now(), canonical_note = %s where contract_id = %s",
                    (dst["contract_id"], body.note, src["contract_id"]))
        if dst["party_id"] is None and src["party_id"] is not None:
            cur.execute("update contract set party_id = %s where contract_id = %s", (src["party_id"], dst["contract_id"]))
        cur.connection.commit()
        return dict(ok=True, from_id=src["contract_id"], into_id=dst["contract_id"])


@router.delete("/mis/merge/{contract_id}")
def unmerge(contract_id: int):
    with _db() as cur:
        cur.execute("select canonical_id from contract where contract_id = %s", (contract_id,))
        r = cur.fetchone()
        if not r or not r["canonical_id"]:
            raise HTTPException(404, "this contract is not linked to another")
        cur.execute("update contract set canonical_id = null, canonical_at = null, canonical_note = null where contract_id = %s", (contract_id,))
        cur.connection.commit()
        return dict(ok=True)


# ------------------------------------------------------------------ contract -> party

class PartyLinkIn(BaseModel):
    contract_id: int
    party_id: int


@router.get("/parties")
def parties(q: str = "", limit: int = 15):
    with _db() as cur:
        like = f"%{q.strip()}%"
        cur.execute("""select party_id, party_code, legal_name, gstin, city from party
                       where %s = '' or legal_name ilike %s or party_code ilike %s order by legal_name limit %s""", (q.strip(), like, like, limit))
        return cur.fetchall()


@router.get("/mis/unlinked")
def unlinked(snapshot_id: int):
    """Contracts in a sheet that are not linked to a Party Master party, each with the closest party names."""
    with _db() as cur:
        cur.execute("""select c.contract_id, c.licensee_name, c.first_facility, f.category from v_contract_fact f join contract c on c.contract_id = f.contract_id
                       where f.snapshot_id = %s and c.party_id is null order by f.row_no""", (snapshot_id,))
        rows = cur.fetchall()
        cur.execute("select party_id, party_code, legal_name from party")
        plist = cur.fetchall()
        for r in rows:
            scored = sorted(((name_similarity(r["licensee_name"], p["legal_name"]), p) for p in plist), key=lambda t: -t[0])[:4]
            r["suggestions"] = [dict(score=round(s, 3), **p) for s, p in scored if s >= 0.5]
        return dict(snapshot_id=snapshot_id, rows=rows)


def _group_ids(cur, cid: int) -> list[int]:
    cur.execute("select contract_id from contract where contract_id = %s or canonical_id = %s", (cid, cid))
    return [r["contract_id"] for r in cur.fetchall()]


@router.post("/mis/party-link")
def party_link(body: PartyLinkIn):
    with _db() as cur:
        c = _canonical(cur, body.contract_id)
        cur.execute("select party_id, legal_name from party where party_id = %s", (body.party_id,))
        p = cur.fetchone()
        if not p:
            raise HTTPException(404, "party not found")
        cur.execute("select licensee_norm from contract where contract_id = %s", (c["contract_id"],))
        norm = cur.fetchone()["licensee_norm"]
        cur.execute("""update contract set party_id = %s
                       where contract_id = any(%s) or (licensee_norm = %s and party_id is null and canonical_id is null)""", (body.party_id, _group_ids(cur, c["contract_id"]), norm))
        cur.execute("""insert into party_alias (party_id, alias_norm, source) values (%s, %s, 'manual')
                       on conflict (alias_norm) do update set party_id = excluded.party_id, source = 'manual'""", (body.party_id, norm))
        cur.connection.commit()
        return dict(ok=True, party=p)


@router.delete("/mis/party-link/{contract_id}")
def party_unlink(contract_id: int):
    with _db() as cur:
        c = _canonical(cur, contract_id)
        cur.execute("select licensee_norm from contract where contract_id = %s", (c["contract_id"],))
        norm = cur.fetchone()["licensee_norm"]
        cur.execute("update contract set party_id = null where licensee_norm = %s or contract_id = any(%s)", (norm, _group_ids(cur, c["contract_id"])))
        cur.execute("delete from party_alias where alias_norm = %s and source = 'manual'", (norm,))
        cur.connection.commit()
        return dict(ok=True)
