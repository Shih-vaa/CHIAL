"""Load the Commercial MIS (contract) workbook as one import batch with one snapshot per MIS sheet."""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path

from psycopg2.extras import Json, execute_values

from .contracts_importer import parse_snapshot
from .loader import _issue_row, connect, ensure_schema
from .xlsheet import file_sha256, load_sheets, norm_name


def _name_candidates(name: str) -> list[str]:
    """Spellings to try against party aliases: as written, and without a bracketed trade name."""
    out = [norm_name(name), norm_name(re.sub(r"\(.*?\)", " ", name))]
    return [x for i, x in enumerate(out) if x and x not in out[:i]]


def _tokens(text: str) -> set[str]:
    return set(norm_name(text or "").replace("&", " ").split())


def _similar(a: str, b: str) -> float:
    """Facility wording similarity (Jaccard on words). Words with digits (R-2, Room 3) must agree, so shop R-1 never merges into R-2."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    da, db = {t for t in ta if any(ch.isdigit() for ch in t)}, {t for t in tb if any(ch.isdigit() for ch in t)}
    if da and db and da != db:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def import_contracts(path, dsn, note=None, progress=print):
    path = Path(path)
    sheets = load_sheets(path)
    snaps = [s for s in (parse_snapshot(sh) for sh in sheets.values()) if s]
    if not snaps:
        raise ValueError("no sheet with a 'Name of the Licensee' header found")
    progress(f"parsed {len(snaps)} MIS sheets: " + ", ".join(f"{s.sheet} ({len(s.contracts)} contracts)" for s in snaps))

    conn = connect(dsn)
    ensure_schema(conn)
    cur = conn.cursor()
    cur.execute("select alias_norm, party_id from party_alias")
    alias = dict(cur.fetchall())

    months = [s.mis_month for s in snaps if s.mis_month]
    cur.execute("insert into import_batch (kind, source_file, file_sha256, as_on_excel, note) values ('contracts', %s, %s, %s, %s) returning batch_id",
                (path.name, file_sha256(path), max(months) if months else None, note))
    batch_id = cur.fetchone()[0]

    issues, unmatched = [], {}
    stats = dict(batch_id=batch_id, kind="contracts", snapshots=[], contracts=0, lines=0)
    for snap in snaps:
        cur.execute("""insert into mis_snapshot (batch_id, sheet, kind, layout, mis_month, title, tab_hint)
                       values (%s, %s, %s, %s, %s, %s, %s) returning snapshot_id""",
                    (batch_id, snap.sheet, snap.kind, snap.layout, snap.mis_month, snap.title, snap.tab_hint))
        sid = cur.fetchone()[0]
        n_lines = 0
        # ---- contract identity: exact key first, then the closest facility wording among the same licensee's known contracts
        cur.execute("select coalesce(canonical_id, contract_id), contract_key, licensee_norm, first_facility from contract")   # linked names resolve to their canonical contract
        known = cur.fetchall()
        by_key = {k: cid for cid, k, _n, _f in known}
        by_lic: dict[str, list] = {}
        for cid, k, n_, f_ in known:
            by_lic.setdefault(n_, []).append((cid, k, f_))
        keys, seen = [], {}
        for c in snap.contracts:
            first = next((ln["facility"] for ln in c["lines"] if ln["facility"]), None)
            key = f"{c['licensee_norm']}|{norm_name(first or '')}"
            seen[key] = seen.get(key, 0) + 1
            keys.append((key + (f"#{seen[key]}" if seen[key] > 1 else ""), first))
        assigned: dict[int, int] = {}     # index in snap.contracts -> existing contract_id
        used = set()
        for i, (key, _f) in enumerate(keys):
            if key in by_key and by_key[key] not in used:
                assigned[i] = by_key[key]
                used.add(by_key[key])
        pairs = []
        for i, (key, first) in enumerate(keys):
            if i in assigned:
                continue
            for cid, k, f_ in by_lic.get(snap.contracts[i]["licensee_norm"], []):
                if cid not in used:
                    pairs.append((_similar(first or "", f_ or ""), i, cid))
        for score, i, cid in sorted(pairs, reverse=True):
            if score >= 0.35 and i not in assigned and cid not in used:
                assigned[i] = cid
                used.add(cid)
                issues.append(_issue_row(batch_id, None, dict(sheet=snap.sheet, row=snap.contracts[i]["first_row"], code="CONTRACT_MATCHED_BY_WORDING", severity="info",
                                                              message=f"{snap.contracts[i]['licensee'].strip()}: facility wording differs from an earlier sheet; treated as the same contract (similarity {score:.2f})")))
        # single-to-single: one leftover contract and one unused known contract for the same licensee -> same contract
        left_in: dict[str, list[int]] = {}
        for i in range(len(keys)):
            if i not in assigned:
                left_in.setdefault(snap.contracts[i]["licensee_norm"], []).append(i)
        for lic, idxs in left_in.items():
            free = [cid for cid, _k, _f in by_lic.get(lic, []) if cid not in used]
            if len(idxs) == 1 and len(free) == 1:
                assigned[idxs[0]] = free[0]
                used.add(free[0])
                issues.append(_issue_row(batch_id, None, dict(sheet=snap.sheet, row=snap.contracts[idxs[0]]["first_row"], code="CONTRACT_MATCHED_BY_LICENSEE", severity="info",
                                                              message=f"{snap.contracts[idxs[0]]['licensee'].strip()}: the only contract of this licensee in both sheets; treated as the same contract")))
        # spelling variants of the licensee name (Rare Plant / Rare Planet) with a similar facility
        all_known = [(cid, n_, f_) for n_, lst in by_lic.items() for cid, _k, f_ in lst if cid not in used]
        for i in [i for i in range(len(keys)) if i not in assigned]:
            best = max(((SequenceMatcher(None, snap.contracts[i]["licensee_norm"], n_).ratio(), _similar(keys[i][1] or "", f_ or ""), cid) for cid, n_, f_ in all_known if cid not in used),
                       default=(0, 0, None))
            if best[2] is not None and best[0] >= 0.85 and best[1] >= 0.35:
                assigned[i] = best[2]
                used.add(best[2])
                issues.append(_issue_row(batch_id, None, dict(sheet=snap.sheet, row=snap.contracts[i]["first_row"], code="CONTRACT_MATCHED_BY_SPELLING", severity="info",
                                                              message=f"{snap.contracts[i]['licensee'].strip()}: name spelled differently in an earlier sheet; treated as the same contract")))
        for i, c in enumerate(snap.contracts):
            key, first = keys[i]
            party_id = next((alias[k] for k in _name_candidates(c["licensee"]) if k in alias), None)
            if party_id is None:
                unmatched.setdefault(c["licensee_norm"], c["licensee"])
            if i in assigned:
                cid = assigned[i]
                cur.execute("update contract set licensee_name = %s, party_id = coalesce(%s, party_id) where contract_id = %s", (c["licensee"], party_id, cid))
            else:
                cur.execute("""insert into contract (contract_key, licensee_name, licensee_norm, first_facility, party_id) values (%s, %s, %s, %s, %s)
                               on conflict (contract_key) do update set licensee_name = excluded.licensee_name returning contract_id""",
                            (key, c["licensee"], c["licensee_norm"], first, party_id))
                cid = cur.fetchone()[0]
                by_key[key] = cid
                by_lic.setdefault(c["licensee_norm"], []).append((cid, key, first))
            tot = c.get("xl_total") or {}
            lines = c["lines"]
            xl_rent = tot.get("rent")
            xl_incl = c["xl_incl_total"] if snap.kind == "SUMMARY" else tot.get("incl")
            if snap.kind == "DETAIL" and not tot and lines and all(ln.get("incl_xl") is not None for ln in lines if ln["rent_basis"] != "NONE"):
                # a contract without a total row: Excel's figure is the sum of its own line cells
                xl_rent = sum(ln.get("rent_xl") or 0 for ln in lines)
                xl_incl = sum(ln.get("incl_xl") or 0 for ln in lines if ln["rent_basis"] != "NONE")
            cur.execute("""insert into contract_fact (snapshot_id, contract_id, category, sno, row_no, period_from, period_to, sd_space_cash, sd_elec_cash,
                               xl_sd_total, xl_area_total, xl_rent_total, xl_incl_total, xl_total_row, xl_total_formula, outside_total_rows, flags)
                           values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (sid, cid, c["category"], c["sno"], c["first_row"], next((l["period_from"] for l in lines if l["period_from"]), None),
                         next((l["period_to"] for l in lines if l["period_to"]), None), c["sd_space"], c["sd_elec"], c["xl_sd_total"],
                         tot.get("area"), xl_rent, xl_incl, tot.get("row"), tot.get("formula"), c.get("outside_total_range", []), c["flags"]))

            dup: dict[str, int] = {}
            for ln in lines:
                sk = f"{norm_name(ln['facility'] or '')}|{norm_name(ln['location'] or '')}"
                dup[sk] = dup.get(sk, 0) + 1
                cur.execute("""insert into contract_space (contract_id, space_key, dup_seq, facility, location) values (%s, %s, %s, %s, %s)
                               on conflict (contract_id, space_key, dup_seq) do update set facility = excluded.facility, location = excluded.location
                               returning space_id""", (cid, sk, dup[sk], ln["facility"], ln["location"]))
                space_id = cur.fetchone()[0]
                cur.execute("""insert into contract_line_fact (snapshot_id, contract_id, space_id, row_no, seq, area, period_from, period_to, rent_basis, rate,
                                   rate_area, fixed_add, trips, rent_input, per_pax_rate, cam_pct, cam_rate, cam_fixed, rent_xl, cam_xl, gst_xl, incl_xl, formula, flags)
                               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                            (sid, cid, space_id, ln["row"], ln["seq"], ln["area"], ln["period_from"], ln["period_to"], ln["rent_basis"], ln["rate"],
                             ln["rate_area"], ln["fixed_add"], ln["trips"], ln["rent_input"], ln["per_pax_rate"], ln["cam_pct"], ln["cam_rate"], ln["cam_fixed"],
                             ln["rent_xl"], ln["cam_xl"], ln["gst_xl"], ln["incl_xl"], ln["formula"], ln["flags"]))
                n_lines += 1
            for bg in c["bgs"]:
                cur.execute("""insert into contract_bg_fact (snapshot_id, contract_id, row_no, bg_no, amount, valid_upto, claim_upto, valid_raw)
                               values (%s,%s,%s,%s,%s,%s,%s,%s)""", (sid, cid, bg["row"], bg["bg_no"], bg["amount"], bg["valid_upto"], bg["claim_upto"], bg["valid_raw"]))
        cur.execute("update mis_snapshot set n_contracts = %s, n_lines = %s where snapshot_id = %s", (len(snap.contracts), n_lines, sid))
        issues += [_issue_row(batch_id, None, i) for i in snap.issues]
        stats["snapshots"].append(dict(snapshot_id=sid, sheet=snap.sheet, kind=snap.kind, mis_month=snap.mis_month, contracts=len(snap.contracts), lines=n_lines))
        stats["contracts"] += len(snap.contracts)
        stats["lines"] += n_lines

    for norm, name in sorted(unmatched.items()):
        issues.append(_issue_row(batch_id, None, dict(sheet=None, row=None, code="LICENSEE_NOT_IN_PARTY_MASTER", severity="info",
                                                      message=f"'{name.strip()}' does not match a Party Master name or alias")))
    if issues:
        execute_values(cur, "insert into import_issue (batch_id, account_id, sheet, row_no, col, code, severity, message, detail) values %s", issues, page_size=500)
    conn.commit()
    stats["issues"] = len(issues)
    stats["unmatched_licensees"] = len(unmatched)
    conn.close()
    return stats
