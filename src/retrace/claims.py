from time import time
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from .contracts import ClaimInput, Release, VerifyClaim
from .db import audit, vector_change
from .events import queue_notification
from .inventory import Operator, Passenger, Viewer, clean_uploads, parse_form
from .security import rate_limit, redact, scope, sign_photo, verify_photo

router = APIRouter(prefix="/api")


@router.get("/claims")
def list_claims(request: Request, user: Viewer):
    with request.app.state.db.connection() as conn:
        return conn.execute("""SELECT c.id,c.report_id,c.item_id,c.status,c.created_at,c.reviewed_at,
            f.inventory_id,f.custody_station,f.counter,e.category FROM claims c
            JOIN found_items f ON f.entry_id=c.item_id JOIN entries e ON e.id=c.item_id
            WHERE (%s='passenger' AND c.claimant_id=%s) OR
            (%s='operator' AND f.custody_station=%s) OR %s='admin'
            ORDER BY c.created_at DESC,c.id LIMIT 100""",
            (user.role, user.id, user.role, user.station_code, user.role)).fetchall()


@router.post("/claims", status_code=201)
def create_claim(request: Request, user: Passenger, metadata: Annotated[str, Form(max_length=6000)],
                 photos: Annotated[list[UploadFile] | None, File()] = None):
    state = request.app.state
    rate_limit(state.db, "claim", str(user.id), 8, 86400)
    payload = parse_form(ClaimInput, metadata)
    receipts = clean_uploads(photos or [], maximum=2)
    if len(payload.evidence) < 12 and not receipts:
        raise HTTPException(422, "Describe a private identifying detail or provide a receipt photo.")
    claim_id = uuid4()
    with state.db.connection() as conn:
        conn.execute("SELECT id FROM entries WHERE id=ANY(%s) ORDER BY id FOR UPDATE",
                     ([payload.report_id, payload.item_id],)).fetchall()
        row = conn.execute("""SELECT f.custody_station FROM candidate_matches m
            JOIN entries r ON r.id=m.report_id JOIN entries i ON i.id=m.item_id
            JOIN found_items f ON f.entry_id=m.item_id
            WHERE m.report_id=%s AND m.item_id=%s AND r.created_by=%s AND m.state<>'no_reliable_match'
            AND r.state='open' AND i.state='open' AND r.expires_at>now() AND i.expires_at>now()
            """, (payload.report_id, payload.item_id, user.id)).fetchone()
        if not row:
            raise HTTPException(404, "An active candidate was not found for this report.")
        approved = conn.execute("SELECT 1 FROM claims WHERE item_id=%s AND status IN ('approved','released')",
                                (payload.item_id,)).fetchone()
        if approved:
            raise HTTPException(409, "This item is being processed for release.")
        inserted = conn.execute("""INSERT INTO claims (id,report_id,item_id,claimant_id)
            VALUES (%s,%s,%s,%s) ON CONFLICT (claimant_id,item_id) DO NOTHING RETURNING id""",
            (claim_id, payload.report_id, payload.item_id, user.id)).fetchone()
        if not inserted:
            raise HTTPException(409, "A claim for this item already exists.")
        if payload.evidence:
            conn.execute("""INSERT INTO ownership_evidence (id,claim_id,private_text,expires_at)
                VALUES (%s,%s,%s,now()+make_interval(days=>%s))""",
                (uuid4(), claim_id, payload.evidence, state.settings.evidence_days))
        for photo in receipts:
            key = state.store.put(f"evidence/{claim_id}", photo.jpeg)
            conn.execute("""INSERT INTO ownership_evidence (id,claim_id,object_key,expires_at)
                VALUES (%s,%s,%s,now()+make_interval(days=>%s))""",
                (uuid4(), claim_id, key, state.settings.evidence_days))
        audit(conn, "claim.submitted", user.id, claim_id, row["custody_station"])
    return {"id": claim_id, "status": "submitted"}


def lock_claim(conn, claim_id, user):
    target = conn.execute("SELECT item_id,report_id FROM claims WHERE id=%s", (claim_id,)).fetchone()
    if not target:
        raise HTTPException(404, "Claim not found.")
    entries = conn.execute("""SELECT id,state,expires_at>now() AS retained FROM entries
        WHERE id=ANY(%s) ORDER BY id FOR UPDATE""", ([target["item_id"], target["report_id"]],)).fetchall()
    availability = {row["id"]: row for row in entries}
    claim = conn.execute("""SELECT c.*,f.custody_station FROM claims c JOIN found_items f ON f.entry_id=c.item_id
        WHERE c.id=%s FOR UPDATE OF c,f""", (claim_id,)).fetchone()
    scope(user, claim["custody_station"])
    return claim, availability


@router.get("/claims/{claim_id}/evidence")
def review_evidence(claim_id: UUID, request: Request, user: Operator):
    with request.app.state.db.connection() as conn:
        row = conn.execute("""SELECT f.custody_station FROM claims c JOIN found_items f ON f.entry_id=c.item_id
            WHERE c.id=%s""", (claim_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Claim not found.")
        scope(user, row["custody_station"])
        evidence = conn.execute("""SELECT id,private_text,object_key IS NOT NULL AS photo
            FROM ownership_evidence WHERE claim_id=%s AND expires_at>now() ORDER BY id""", (claim_id,)).fetchall()
        audit(conn, "claim.evidence_viewed", user.id, claim_id, row["custody_station"])
    expires = int(time()) + 120
    key = request.app.state.settings.signing_key.get_secret_value()
    for record in evidence:
        if record["photo"]:
            signature = sign_photo(key, user.id, record["id"], "evidence", expires)
            record["photo_url"] = f"/api/evidence/{record['id']}?expires={expires}&sig={signature}"
    return evidence


@router.get("/evidence/{evidence_id}")
def view_attachment(evidence_id: UUID, expires: int, sig: str, request: Request, user: Operator):
    state = request.app.state
    if len(sig) != 64 or not verify_photo(state.settings.signing_key.get_secret_value(),
                                           user.id, evidence_id, "evidence", expires, sig):
        raise HTTPException(404, "Attachment link expired or invalid.")
    with state.db.connection() as conn:
        row = conn.execute("""SELECT o.object_key,c.id,f.custody_station FROM ownership_evidence o
            JOIN claims c ON c.id=o.claim_id JOIN found_items f ON f.entry_id=c.item_id
            WHERE o.id=%s AND o.object_key IS NOT NULL AND o.expires_at>now()""", (evidence_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Attachment not found.")
        scope(user, row["custody_station"])
        audit(conn, "claim.attachment_viewed", user.id, row["id"], row["custody_station"])
    return Response(state.store.get(row["object_key"]), media_type="image/jpeg",
                    headers={"Cache-Control": "private, no-store"})


@router.post("/claims/{claim_id}/review")
def review_claim(claim_id: UUID, payload: VerifyClaim, request: Request, user: Operator):
    with request.app.state.db.connection() as conn:
        claim, availability = lock_claim(conn, claim_id, user)
        if claim["status"] != "submitted":
            raise HTTPException(409, "This claim has already been reviewed.")
        if payload.decision == "approved":
            if any(row["state"] != "open" or not row["retained"] for row in availability.values()):
                raise HTTPException(409, "The report or item is no longer available.")
            has_evidence = conn.execute("SELECT 1 FROM ownership_evidence WHERE claim_id=%s AND expires_at>now()",
                                        (claim_id,)).fetchone()
            if not has_evidence:
                raise HTTPException(409, "The private evidence has expired.")
            exists = conn.execute("SELECT 1 FROM claims WHERE item_id=%s AND status IN ('approved','released')",
                                  (claim["item_id"],)).fetchone()
            if exists:
                raise HTTPException(409, "Another claim holds release authorization.")
        conn.execute("UPDATE claims SET status=%s,reviewer_id=%s,review_note=%s,reviewed_at=now() WHERE id=%s",
                     (payload.decision, user.id, redact(payload.note), claim_id))
        audit(conn, f"claim.{payload.decision}", user.id, claim_id, claim["custody_station"])
        queue_notification(conn, key=f"{claim_id}:{payload.decision}", kind=f"claim_{payload.decision}",
                           user_id=claim["claimant_id"], claim_id=claim_id, report_id=claim["report_id"])
    return {"status": payload.decision}


@router.post("/claims/{claim_id}/release")
def release_item(claim_id: UUID, payload: Release, request: Request, user: Operator):
    with request.app.state.db.connection() as conn:
        claim, availability = lock_claim(conn, claim_id, user)
        item = claim["item_id"]
        if claim["status"] != "approved" or availability[item]["state"] != "open" or not availability[item]["retained"]:
            raise HTTPException(409, "Review and approve the claim before releasing this item.")
        conn.execute("UPDATE claims SET status='released' WHERE id=%s", (claim_id,))
        other_claims = conn.execute("""UPDATE claims SET status='rejected',reviewer_id=%s,reviewed_at=now(),
            review_note='Item released under another verified claim.'
            WHERE item_id=%s AND status='submitted' RETURNING id,claimant_id,report_id""", (user.id, item)).fetchall()
        for other in other_claims:
            audit(conn, "claim.rejected", user.id, other["id"], claim["custody_station"])
            queue_notification(conn, key=f"{other['id']}:rejected", kind="claim_rejected",
                               user_id=other["claimant_id"], claim_id=other["id"], report_id=other["report_id"])
        conn.execute("UPDATE entries SET state='collected' WHERE id=%s", (item,))
        conn.execute("UPDATE entries SET state='closed' WHERE id=%s AND state='open'", (claim["report_id"],))
        for entry in (item, claim["report_id"]):
            vector_change(conn, entry)
        conn.execute("""INSERT INTO custody_history (item_id,actor_id,station_code,action,note)
            VALUES (%s,%s,%s,'released',%s)""", (item, user.id, claim["custody_station"], redact(payload.note)))
        audit(conn, "claim.released", user.id, claim_id, claim["custody_station"])
        queue_notification(conn, key=f"{claim_id}:released", kind="claim_released",
                           user_id=claim["claimant_id"], claim_id=claim_id, report_id=claim["report_id"])
    return {"status": "released"}
