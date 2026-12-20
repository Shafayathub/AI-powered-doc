"""Runs the evaluation: uploads eval/dataset/, waits for processing, scores the results.

Writes eval/results.json (raw numbers) and docs/evaluation.md (report).
The API key is read from the repo-root .env and is never printed or written.

Usage: python eval/run.py [--base-url http://localhost:4100/api/v1] [--timeout 600]
"""

import argparse
import json
import re
import statistics
import time
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
DATASET = ROOT / "dataset"
TERMINAL = {"COMPLETED", "NEEDS_REVIEW", "FAILED"}
FIELDS = [
    ("invoice_number", "invoiceNumber", "string"),
    ("invoice_date", "invoiceDate", "date"),
    ("due_date", "dueDate", "date"),
    ("supplier_name", "supplierName", "string"),
    ("customer_name", "customerName", "string"),
    ("subtotal", "subtotal", "amount"),
    ("tax_amount", "taxAmount", "amount"),
    ("total_amount", "totalAmount", "amount"),
    ("currency", "currency", "exact"),
    ("line_item_count", "lineItems", "count"),
]
MIME = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".tiff": "image/tiff",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel", ".csv": "text/csv"}


def read_api_key() -> str:
    for line in (REPO / ".env").read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("API_KEY not found in .env")


def norm_str(v):
    return None if v is None else re.sub(r"\s+", " ", str(v)).strip().casefold()


def norm_amount(v):
    if v is None:
        return None
    try:
        return Decimal(str(v)).normalize()
    except InvalidOperation:
        return str(v)


def extracted_value(inv, api_key, kind):
    if kind == "count":
        items = inv.get("lineItems")
        return None if items is None else len(items)
    return inv.get(api_key)


def same(label, got, kind):
    if kind == "string":
        return norm_str(label) == norm_str(got)
    if kind == "amount":
        return norm_amount(label) == norm_amount(got)
    if kind == "date":
        return str(label) == (str(got)[:10] if got else None)
    if kind == "count":
        return label == got
    return label == got


def norm_number(v):
    return re.sub(r"[^A-Z0-9]", "", str(v or "").upper())


def match_invoices(labeled, extracted):
    """Pairs labeled to extracted invoices by invoice number, then by total amount."""
    pairs, used = {}, set()
    for i, lab in enumerate(labeled):
        for j, ext in enumerate(extracted):
            if j not in used and norm_number(lab["invoice_number"]) == norm_number(ext.get("invoiceNumber")):
                pairs[i] = (j, "invoice_number")
                used.add(j)
                break
    for i, lab in enumerate(labeled):
        if i in pairs:
            continue
        for j, ext in enumerate(extracted):
            if j not in used and norm_amount(lab["total_amount"]) == norm_amount(ext.get("totalAmount")):
                pairs[i] = (j, "total_amount")
                used.add(j)
                break
    return pairs, [j for j in range(len(extracted)) if j not in used]


def list_field(page):
    for key in ("items", "data", "invoices", "results"):
        if isinstance(page.get(key), list):
            return page[key]
    return next((v for v in page.values() if isinstance(v, list)), [])


def all_issue_codes(obj):
    """Collects every issue code found anywhere in a JSON object (document or invoice)."""
    codes = set()
    if isinstance(obj, dict):
        if isinstance(obj.get("code"), str) and "severity" in obj:
            codes.add(obj["code"])
        for v in obj.values():
            codes |= all_issue_codes(v)
    elif isinstance(obj, list):
        for v in obj:
            codes |= all_issue_codes(v)
    return codes


def parse_ts(s):
    from datetime import datetime
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None


def stats(values):
    values = [v for v in values if v is not None]
    if not values:
        return {"n": 0, "median": None, "max": None}
    return {"n": len(values), "median": round(statistics.median(values), 2), "max": round(max(values), 2)}


def pct(a, b):
    return None if not b else round(100.0 * a / b, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:4100/api/v1")
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--batch", type=int, default=20)
    args = ap.parse_args()

    meta = json.loads((DATASET / "labels.json").read_text(encoding="utf-8"))
    labels = meta["files"]
    names = sorted(labels)
    client = httpx.Client(base_url=args.base_url, headers={"x-api-key": read_api_key()}, timeout=120)

    # ---- upload
    docs = {}  # filename -> {id, uploaded_at}
    upload_rejected = {}
    for start in range(0, len(names), args.batch):
        batch = names[start:start + args.batch]
        handles = [open(DATASET / n, "rb") for n in batch]
        try:
            files = [("files", (n, h, MIME[Path(n).suffix.lower()])) for n, h in zip(batch, handles)]
            t0 = time.time()
            resp = client.post("/documents", files=files)
        finally:
            for h in handles:
                h.close()
        body = resp.json()
        print(f"upload batch {start // args.batch + 1}: HTTP {resp.status_code}, "
              f"accepted={len(body.get('accepted', []))} rejected={len(body.get('rejected', []))}")
        for acc in body.get("accepted", []):
            docs[acc.get("originalName")] = {"id": acc["id"], "uploaded_at": t0}
        for rej in body.get("rejected", []):
            upload_rejected[rej.get("originalName")] = rej
    missing = [n for n in names if n not in docs and n not in upload_rejected]
    if missing:
        print("WARNING: could not map uploads for", missing)

    # ---- poll
    deadline = time.time() + args.timeout
    final = {}
    while time.time() < deadline and len(final) < len(docs):
        for name, d in docs.items():
            if name in final:
                continue
            r = client.get(f"/documents/{d['id']}")
            if r.status_code == 200 and r.json().get("status") in TERMINAL:
                d["terminal_at"] = time.time()
                final[name] = r.json()
        if len(final) < len(docs):
            print(f"  {len(final)}/{len(docs)} terminal ...")
            time.sleep(3)
    for name, d in docs.items():
        if name not in final:
            final[name] = client.get(f"/documents/{d['id']}").json()
            final[name]["_timed_out"] = True

    # ---- fetch invoices & score
    per_doc, field_tot = {}, defaultdict(lambda: {"correct": 0, "total": 0})
    invented, null_kept, invented_list = 0, 0, []
    matched_by = defaultdict(int)
    missed_invoices, spurious_invoices, labeled_count = 0, 0, 0
    for name in names:
        lab = labels[name]
        doc = final.get(name)
        rec = {"format": lab["format"], "expected_status": lab["expected_status"],
               "document_id": docs.get(name, {}).get("id")}
        if doc is None:
            rec.update(status="NOT_UPLOADED", rejected=upload_rejected.get(name))
            per_doc[name] = rec
            labeled_count += len(lab["invoices"])
            missed_invoices += len(lab["invoices"])
            for inv in lab["invoices"]:
                for f, _, _ in FIELDS:
                    if inv.get(f) is not None:
                        field_tot[f]["total"] += 1
            continue
        rec.update(status=doc.get("status"), error_code=doc.get("errorCode"),
                   timed_out=doc.get("_timed_out", False),
                   wall_seconds=round(docs[name]["terminal_at"] - docs[name]["uploaded_at"], 2)
                   if "terminal_at" in docs[name] else None)
        s, c = parse_ts(doc.get("processingStartedAt")), parse_ts(doc.get("processingCompletedAt"))
        rec["processing_seconds"] = round(c - s, 2) if s and c else None
        rec["document_issue_codes"] = sorted(all_issue_codes({k: v for k, v in doc.items() if k != "events"}))
        rec["events"] = [{k: e.get(k) for k in ("stage", "status", "durationMs", "message")}
                         for e in doc.get("events", [])]
        page = client.get(f"/documents/{docs[name]['id']}/invoices", params={"limit": 100}).json()
        extracted = list_field(page)
        rec["extracted_invoice_count"] = len(extracted)
        rec["expected_invoice_count"] = len(lab["invoices"])
        rec["extracted"] = [{k: inv.get(k) for k in ("invoiceNumber", "invoiceDate", "dueDate", "supplierName",
                                                    "customerName", "subtotal", "taxAmount", "totalAmount",
                                                    "currency", "needsReview")}
                            | {"lineItemCount": len(inv.get("lineItems") or []),
                               "issues": [(i.get("code"), i.get("severity"), i.get("field"))
                                          for i in inv.get("issues", [])]}
                            for inv in extracted]
        pairs, extra = match_invoices(lab["invoices"], extracted)
        spurious_invoices += len(extra)
        rec["field_errors"] = []
        labeled_count += len(lab["invoices"])
        for i, linv in enumerate(lab["invoices"]):
            if i not in pairs:
                missed_invoices += 1
                rec["field_errors"].append({"invoice": linv["invoice_number"], "error": "not extracted"})
                for f, _, _ in FIELDS:
                    if linv.get(f) is not None:
                        field_tot[f]["total"] += 1
                continue
            j, how = pairs[i]
            matched_by[how] += 1
            ext = extracted[j]
            for f, api, kind in FIELDS:
                want, got = linv.get(f), extracted_value(ext, api, kind)
                if want is None:
                    if f == "line_item_count":
                        continue  # not scored for this file
                    if got not in (None, ""):
                        invented += 1
                        invented_list.append({"file": name, "invoice": linv["invoice_number"], "field": f,
                                              "value": got})
                    else:
                        null_kept += 1
                    continue
                field_tot[f]["total"] += 1
                if same(want, got, kind):
                    field_tot[f]["correct"] += 1
                else:
                    rec["field_errors"].append({"invoice": linv["invoice_number"], "field": f,
                                                "expected": want, "got": got})
        per_doc[name] = rec

    field_acc = {f: {**v, "accuracy_pct": pct(v["correct"], v["total"])} for f, v in field_tot.items()}
    overall_c = sum(v["correct"] for v in field_tot.values())
    overall_t = sum(v["total"] for v in field_tot.values())

    # ---- document outcomes
    processable = [n for n in names if labels[n]["expected_status"] == "processable"]
    ok = [n for n in processable if per_doc[n]["status"] in ("COMPLETED", "NEEDS_REVIEW")]
    failed = [n for n in processable if per_doc[n]["status"] not in ("COMPLETED", "NEEDS_REVIEW")]
    expected_fail = [n for n in names if labels[n]["expected_status"] == "FAILED"]
    corrupted_checks = {n: {"status": per_doc[n]["status"], "error_code": per_doc[n].get("error_code"),
                            "expected_error_code": labels[n]["expected_error_code"],
                            "pass": per_doc[n]["status"] == "FAILED"
                            and per_doc[n].get("error_code") == labels[n]["expected_error_code"]}
                        for n in expected_fail}

    # ---- validation catches
    def inv_codes(n):
        return set(c for inv in per_doc[n].get("extracted", []) for c, _, _ in inv["issues"])

    def any_review(n):
        return any(inv.get("needsReview") for inv in per_doc[n].get("extracted", []))

    validation = {}
    for n in names:
        exp = labels[n]["expected_issue_codes"]
        if not exp:
            continue
        codes = inv_codes(n) | set(per_doc[n].get("document_issue_codes", []))
        entry = {"expected_any_of": exp, "observed_codes": sorted(codes), "needs_review": any_review(n),
                 "document_status": per_doc[n]["status"]}
        if "duplicate_of" in labels[n]:
            other = labels[n]["duplicate_of"]
            other_codes = inv_codes(other) | set(per_doc[other].get("document_issue_codes", []))
            entry["pair_observed_codes"] = {other: sorted(other_codes)}
            entry["pair_needs_review"] = any_review(other)
            hit = bool(set(exp) & (codes | other_codes))
            entry["pass"] = hit and (entry["needs_review"] or entry["pair_needs_review"])
        elif "no_invoice_found" in exp:
            entry["pass"] = bool(set(exp) & codes) and per_doc[n].get("extracted_invoice_count", 0) == 0
        else:
            entry["pass"] = bool(set(exp) & codes) and entry["needs_review"]
        validation[n] = entry

    # false-positive review flags on invoices that should be clean
    clean_docs = [n for n in processable if not labels[n]["expected_issue_codes"]]
    clean_invs = [(n, inv) for n in clean_docs for inv in per_doc[n].get("extracted", [])]
    flagged_clean = [{"file": n, "invoice": inv["invoiceNumber"], "issues": inv["issues"]}
                     for n, inv in clean_invs if inv.get("needsReview")]

    # ---- timing by format
    by_fmt = defaultdict(lambda: {"wall": [], "proc": []})
    for n in names:
        r = per_doc[n]
        by_fmt[r["format"]]["wall"].append(r.get("wall_seconds"))
        by_fmt[r["format"]]["proc"].append(r.get("processing_seconds"))
    timing = {f: {"wall_seconds": stats(v["wall"]), "processing_seconds": stats(v["proc"])}
              for f, v in sorted(by_fmt.items())}
    timing["ALL"] = {"wall_seconds": stats([per_doc[n].get("wall_seconds") for n in names]),
                     "processing_seconds": stats([per_doc[n].get("processing_seconds") for n in names])}

    # ---- search checks
    t = meta["token"]
    id_of = {n: per_doc[n]["document_id"] for n in names}

    def search(params):
        r = client.get("/search", params=params)
        try:
            body = r.json()
        except ValueError:
            body = {}
        return r.status_code, body

    checks = []
    q = f"INV-{t}-002"
    code, body = search({"q": q, "mode": "keyword"})
    ids = [x.get("documentId") for x in body.get("results", [])]
    checks.append({"name": "keyword: exact invoice number", "params": {"q": q, "mode": "keyword"},
                   "http": code, "total": body.get("total"), "expected_document": "02_clean_table_gbp.pdf",
                   "rank": ids.index(id_of["02_clean_table_gbp.pdf"]) + 1 if id_of["02_clean_table_gbp.pdf"] in ids else None,
                   "pass": bool(ids) and ids[0] == id_of["02_clean_table_gbp.pdf"]})
    q = "ergonomic office chairs and height adjustable desks"
    code, body = search({"q": q, "mode": "semantic", "limit": 10})
    ids = [x.get("documentId") for x in body.get("results", [])]
    rank = ids.index(id_of["05_german.pdf"]) + 1 if id_of["05_german.pdf"] in ids else None
    checks.append({"name": "semantic: English query -> German invoice", "params": {"q": q, "mode": "semantic"},
                   "http": code, "total": body.get("total"), "expected_document": "05_german.pdf",
                   "rank": rank, "pass": rank is not None and rank <= 5,
                   "warnings": body.get("warnings"), "error": body.get("error") or body.get("message")})
    params = {"supplier": "Blue Harbor", "currency": "GBP", "dateFrom": "2026-10-01", "dateTo": "2026-10-31"}
    code, body = search(params)
    res = body.get("results", [])
    ids = [x.get("documentId") for x in res]
    consistent = all((x.get("invoice") or {}).get("currency") == "GBP"
                     and "2026-10-01" <= str((x.get("invoice") or {}).get("invoiceDate"))[:10] <= "2026-10-31"
                     for x in res)
    checks.append({"name": "filter: supplier + currency + date range (no q)", "params": params, "http": code,
                   "total": body.get("total"), "expected_document": "02_clean_table_gbp.pdf",
                   "found": id_of["02_clean_table_gbp.pdf"] in ids, "all_results_match_filter": consistent,
                   "pass": id_of["02_clean_table_gbp.pdf"] in ids and consistent})

    results = {
        "token": t, "dataset_generated_at": meta["generated_at"], "run_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "documents": {"total": len(names), "uploaded": len(docs), "rejected_at_upload": upload_rejected,
                      "expected_processable": len(processable), "processed_ok": len(ok),
                      "success_rate_pct": pct(len(ok), len(processable)),
                      "failed_unexpectedly": failed, "failure_rate_pct": pct(len(failed), len(processable)),
                      "timed_out": [n for n in names if per_doc[n].get("timed_out")],
                      "status_counts": dict(sorted(
                          {s: sum(1 for n in names if per_doc[n]["status"] == s)
                           for s in {per_doc[n]["status"] for n in names}}.items()))},
        "expected_failures": corrupted_checks,
        "invoices": {"labeled": labeled_count, "matched": labeled_count - missed_invoices,
                     "missed": missed_invoices, "spurious_extra": spurious_invoices,
                     "matched_by": dict(matched_by)},
        "field_accuracy": field_acc,
        "overall_field_accuracy": {"correct": overall_c, "total": overall_t, "accuracy_pct": pct(overall_c, overall_t)},
        "invented_values": {"count": invented, "null_fields_correctly_empty": null_kept, "details": invented_list},
        "validation_checks": validation,
        "clean_invoices_flagged_for_review": {"count": len(flagged_clean), "of": len(clean_invs),
                                              "details": flagged_clean},
        "timing_by_format": timing,
        "search_checks": checks,
        "per_document": per_doc,
    }
    (ROOT / "results.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    write_report(results, labels)
    print(json.dumps({k: results[k] for k in ("documents", "invoices", "overall_field_accuracy")}, indent=1))


def write_report(r, labels):
    from report import render
    out = REPO / "docs" / "evaluation.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(render(r, labels), encoding="utf-8")


if __name__ == "__main__":
    main()
