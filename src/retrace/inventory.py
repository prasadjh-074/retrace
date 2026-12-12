from hashlib import sha256
from io import BytesIO
from json import dumps
from time import time
from typing import Annotated, TypeVar
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ValidationError
from psycopg.types.json import Jsonb
import qrcode

from .contracts import Found, Report, Transfer
from .db import audit, event, vector_change
from .images import MAX_IMAGE_BYTES, Photo, sanitize
from .security import User, authenticate, rate_limit, redact, roles, scope, sign_photo, verify_photo
from .store import moderated_preview

router = APIRouter(prefix="/api")
Passenger = Annotated[User, Depends(roles("passenger"))]
Operator = Annotated[User, Depends(roles("operator", "admin"))]
Viewer = Annotated[User, Depends(authenticate)]
FormModel = TypeVar("FormModel", bound=BaseModel)


def parse_form(model: type[FormModel], metadata: str) -> FormModel:
    try:
        return model.model_validate_json(metadata)
    except ValidationError as exc:
        messages = [".".join(map(str, error["loc"])) + " " + error["msg"]
                    for error in exc.errors(include_input=False, include_context=False, include_url=False)]
        raise HTTPException(422, " / ".join(messages)) from exc


def clean_uploads(files: list[UploadFile], *, maximum: int = 4) -> list[Photo]:
    if len(files) > maximum:
        raise HTTPException(422, f"Attach at most {maximum} photos.")
    unique = {}
    for file in files:
        try:
            photo = sanitize(file.file.read(MAX_IMAGE_BYTES + 1))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        unique[photo.digest] = photo
    return list(unique.values())


def check_stations(conn, codes) -> None:
    wanted = {code for code in codes if code is not None}
    actual = {row["code"] for row in conn.execute("SELECT code FROM stations WHERE code=ANY(%s)", (list(wanted),))}
    if actual != wanted:
        raise HTTPException(422, "Choose station codes from the station directory.")


def register_entry(request, user, metadata, photos, request_key, kind):
    state = request.app.state
    if isinstance(metadata, Found):
        scope(user, metadata.station)
        if not photos:
            raise HTTPException(422, "Inventory registration needs at least one photo.")
    elif not photos and not metadata.description and not any(
        getattr(metadata, clue) for clue in ("brand", "color", "material", "distinctive")
    ) and metadata.category == "other":
        raise HTTPException(422, "Add an item description, known attributes, or a reference photo.")
    fingerprint = sha256(
        (dumps(metadata.model_dump(mode="json"), sort_keys=True) +
         "".join(sorted(photo.digest for photo in photos))).encode()
    ).hexdigest()
    entry_id = uuid4()
    with state.db.connection() as conn:
        row = conn.execute("""INSERT INTO entries
            (id,kind,created_by,category,request_key,request_hash,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,now()+make_interval(days=>%s))
            ON CONFLICT (created_by,kind,request_key) DO NOTHING RETURNING id,state""",
            (entry_id, kind, user.id, metadata.category, request_key, fingerprint, state.settings.retention_days)).fetchone()
        if not row:
            prior = conn.execute("""SELECT id,state,request_hash FROM entries
                WHERE created_by=%s AND kind=%s AND request_key=%s""", (user.id, kind, request_key)).fetchone()
            if prior["request_hash"] != fingerprint:
                raise HTTPException(409, "That request key belongs to different content.")
            return {"id": prior["id"], "state": prior["state"], "duplicate": True}
        if isinstance(metadata, Found):
            station = metadata.station
            check_stations(conn, [station])
            inventory_id = f"RT-{entry_id.hex[:16].upper()}"
            conn.execute("""INSERT INTO found_items
                (entry_id,inventory_id,found_station,custody_station,counter,found_at)
                VALUES (%s,%s,%s,%s,%s,%s)""",
                (entry_id, inventory_id, station, station, redact(metadata.counter), metadata.found_at))
            conn.execute("""INSERT INTO custody_history (item_id,actor_id,station_code,action)
                            VALUES (%s,%s,%s,'registered')""", (entry_id, user.id, station))
        else:
            station = None
            check_stations(conn, [metadata.boarding, metadata.destination, metadata.direction])
            conn.execute("""INSERT INTO lost_reports (entry_id,description,lost_at,boarding,destination,direction)
                            VALUES (%s,%s,%s,%s,%s,%s)""",
                         (entry_id, redact(metadata.description), metadata.lost_at,
                          metadata.boarding, metadata.destination, metadata.direction))
        for name in ("brand", "color", "material", "distinctive"):
            if value := getattr(metadata, name):
                conn.execute("INSERT INTO attributes VALUES (%s,%s,%s,%s)",
                             (entry_id, name, "verified" if kind == "found" else "reported", Jsonb(redact(value))))
        for photo in photos:
            original = state.store.put(f"{kind}/{entry_id}", photo.jpeg)
            preview = (state.store.put(f"preview/{entry_id}", moderated_preview(photo))
                       if isinstance(metadata, Found) and metadata.publish_preview else None)
            conn.execute("INSERT INTO photos (id,entry_id,object_key,preview_key,digest) VALUES (%s,%s,%s,%s,%s)",
                         (uuid4(), entry_id, original, preview, photo.digest))
        event(conn, f"{kind}.registered", f"{kind}:{entry_id}", {"entry_id": str(entry_id)})
        audit(conn, f"{kind}.registered", user.id, entry_id, station)
    return {"id": entry_id, "state": "pending", "duplicate": False}


@router.get("/stations")
def stations(request: Request):
    with request.app.state.db.connection() as conn:
        return {
            "stations": conn.execute("SELECT * FROM stations ORDER BY code").fetchall(),
            "routes": conn.execute("SELECT * FROM routes ORDER BY code").fetchall(),
            "edges": conn.execute("SELECT * FROM route_edges ORDER BY route_code,from_code,to_code").fetchall(),
        }


@router.post("/found", status_code=202)
def register_found(
    request: Request, user: Operator, metadata: Annotated[str, Form(max_length=5000)],
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    photos: Annotated[list[UploadFile] | None, File()] = None,
):
    rate_limit(request.app.state.db, "found", str(user.id), 90, 3600)
    return register_entry(request, user, parse_form(Found, metadata), clean_uploads(photos or []), idempotency_key, "found")


@router.post("/reports", status_code=202)
def register_report(
    request: Request, user: Passenger, metadata: Annotated[str, Form(max_length=5000)],
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    photos: Annotated[list[UploadFile] | None, File()] = None,
):
    rate_limit(request.app.state.db, "reports", str(user.id), 20, 3600)
    return register_entry(request, user, parse_form(Report, metadata), clean_uploads(photos or []), idempotency_key, "report")


@router.get("/found")
def list_found(request: Request, user: Operator, offset: int = Query(0, ge=0, le=100000)):
    with request.app.state.db.connection() as conn:
        return conn.execute("""SELECT e.id,e.category,e.state,f.inventory_id,f.found_station,
            f.custody_station,f.counter,f.found_at,e.created_at,
            (SELECT p.id FROM photos p WHERE p.entry_id=e.id ORDER BY p.id LIMIT 1) AS photo_id
            FROM entries e JOIN found_items f ON f.entry_id=e.id
            WHERE (%s::text IS NULL OR f.custody_station=%s)
            ORDER BY e.created_at DESC,e.id LIMIT 50 OFFSET %s""",
            (user.station_code, user.station_code, offset)).fetchall()


@router.get("/found/{item_id}")
def found_details(item_id: UUID, request: Request, user: Operator):
    with request.app.state.db.connection() as conn:
        item = conn.execute("SELECT * FROM found_items WHERE entry_id=%s", (item_id,)).fetchone()
        if not item:
            raise HTTPException(404, "Inventory record not found.")
        scope(user, item["custody_station"])
        return {
            "item": item,
            "attributes": conn.execute("SELECT name,source,value FROM attributes WHERE entry_id=%s", (item_id,)).fetchall(),
            "photos": conn.execute("""SELECT p.id,p.perceptual_hash,
                 (SELECT count(DISTINCT other.entry_id) FROM photos other JOIN found_items f ON f.entry_id=other.entry_id
                  JOIN entries e ON e.id=other.entry_id WHERE other.perceptual_hash=p.perceptual_hash
                  AND other.entry_id<>p.entry_id AND e.state IN ('open','pending') AND e.expires_at>now()
                  AND (%s::text IS NULL OR f.custody_station=%s)) AS duplicate_hints
                FROM photos p WHERE p.entry_id=%s""", (user.station_code, user.station_code, item_id)).fetchall(),
            "custody": conn.execute("""SELECT action,station_code,note,occurred_at FROM custody_history
                                       WHERE item_id=%s ORDER BY id DESC""", (item_id,)).fetchall(),
            "leads": conn.execute("""SELECT m.score,m.state,m.generated_at,m.contributions,r.entry_id AS report_id,
                r.lost_at,e.category FROM candidate_matches m JOIN lost_reports r ON r.entry_id=m.report_id
                JOIN entries e ON e.id=r.entry_id WHERE m.item_id=%s AND e.state='open'
                AND e.expires_at>now() AND m.state<>'no_reliable_match'
                ORDER BY m.score DESC LIMIT 20""", (item_id,)).fetchall(),
        }


@router.get("/reports")
def list_reports(request: Request, user: Passenger, offset: int = Query(0, ge=0, le=100000)):
    with request.app.state.db.connection() as conn:
        return conn.execute("""SELECT e.id,e.category,e.state,e.created_at,r.description,r.lost_at,r.boarding,r.destination
            FROM entries e JOIN lost_reports r ON r.entry_id=e.id WHERE e.created_by=%s
            ORDER BY e.created_at DESC,e.id LIMIT 50 OFFSET %s""", (user.id, offset)).fetchall()


@router.post("/reports/{report_id}/close")
def close_report(report_id: UUID, request: Request, user: Passenger):
    with request.app.state.db.connection() as conn:
        row = conn.execute("""UPDATE entries SET state='closed' WHERE id=%s AND created_by=%s AND kind='report'
            AND state IN ('open','pending','failed') RETURNING id""", (report_id, user.id)).fetchone()
        if not row:
            raise HTTPException(404, "An active report was not found.")
        conn.execute("UPDATE claims SET status='withdrawn' WHERE report_id=%s AND status='submitted'", (report_id,))
        vector_change(conn, report_id)
        audit(conn, "report.closed", user.id, report_id)
    return {"state": "closed"}


@router.get("/reports/{report_id}/matches")
def matches(report_id: UUID, request: Request, user: Passenger):
    with request.app.state.db.connection() as conn:
        report = conn.execute("SELECT state FROM entries WHERE id=%s AND kind='report' AND created_by=%s",
                              (report_id, user.id)).fetchone()
        if not report:
            raise HTTPException(404, "Report not found.")
        rows = conn.execute("""SELECT m.item_id,m.score,m.probability,m.state,m.generated_at,m.contributions,e.category,
            f.found_station,f.custody_station,date_trunc('day',f.found_at AT TIME ZONE 'Asia/Kolkata')::date AS found_date,
            (SELECT p.id FROM photos p WHERE p.entry_id=e.id AND p.preview_key IS NOT NULL ORDER BY p.id LIMIT 1) AS photo_id
            FROM candidate_matches m JOIN found_items f ON f.entry_id=m.item_id JOIN entries e ON e.id=m.item_id
            WHERE m.report_id=%s AND m.state<>'no_reliable_match' AND e.state='open' AND e.expires_at>now()
              AND %s='open' ORDER BY m.score DESC,e.id LIMIT 20""", (report_id, report["state"])).fetchall()
    public_signals = {"clip_image": "Reference photo", "clip_text": "Item description",
                      "visual": "Visual details", "detail": "Regional details", "category": "Category",
                      "route": "Travel route", "time": "Time window", "color": "Colour"}
    for row in rows:
        scores = row.pop("contributions")
        row["signals"] = [public_signals[key] for key in
                          sorted(public_signals, key=lambda name: scores.get(name, 0), reverse=True)
                          if scores.get(key, 0) > .02][:3]
    return {"report_state": report["state"], "decision": rows[0]["state"] if rows else "no_reliable_match", "candidates": rows}


@router.post("/found/{item_id}/transfer")
def transfer(item_id: UUID, payload: Transfer, request: Request, user: Operator):
    with request.app.state.db.connection() as conn:
        row = conn.execute("""SELECT f.custody_station,e.state FROM found_items f JOIN entries e ON e.id=f.entry_id
                             WHERE f.entry_id=%s FOR UPDATE OF e,f""", (item_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Inventory record not found.")
        scope(user, row["custody_station"])
        if row["state"] not in {"open", "pending", "failed"}:
            raise HTTPException(409, "Only uncollected inventory can be transferred.")
        check_stations(conn, [payload.station])
        conn.execute("UPDATE found_items SET custody_station=%s,counter=%s WHERE entry_id=%s",
                     (payload.station, redact(payload.counter), item_id))
        conn.execute("""INSERT INTO custody_history (item_id,actor_id,station_code,action,note)
                        VALUES (%s,%s,%s,'transferred',%s)""", (item_id, user.id, payload.station, redact(payload.note)))
        audit(conn, "found.transferred", user.id, item_id, payload.station)
        if row["custody_station"] != payload.station:
            audit(conn, "found.transferred_out", user.id, item_id, row["custody_station"])
    return {"custody_station": payload.station}


@router.get("/found/{item_id}/qr")
def inventory_qr(item_id: UUID, request: Request, user: Operator):
    with request.app.state.db.connection() as conn:
        item = conn.execute("SELECT inventory_id,custody_station FROM found_items WHERE entry_id=%s", (item_id,)).fetchone()
    if not item:
        raise HTTPException(404, "Inventory record not found.")
    scope(user, item["custody_station"])
    buffer = BytesIO()
    qrcode.make(item["inventory_id"]).save(buffer, "PNG")
    return Response(buffer.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})


def photo_key(conn, photo_id, user):
    row = conn.execute("""SELECT p.object_key,p.preview_key,p.entry_id,e.kind,e.created_by,e.state,
        e.expires_at>now() AS retained,f.custody_station FROM photos p
        JOIN entries e ON e.id=p.entry_id LEFT JOIN found_items f ON f.entry_id=e.id WHERE p.id=%s""",
        (photo_id,)).fetchone()
    if not row or not row["retained"]:
        raise HTTPException(404, "Photo not found.")
    if (row["kind"] == "report" and row["created_by"] == user.id) or (
        row["kind"] == "found" and user.role in {"operator", "admin"}
        and (user.role == "admin" or row["custody_station"] == user.station_code)
    ):
        return row["object_key"], "original"
    if user.role == "passenger" and row["preview_key"] and row["state"] == "open":
        match = conn.execute("""SELECT 1 FROM candidate_matches m JOIN entries e ON e.id=m.report_id
            WHERE m.item_id=%s AND e.created_by=%s AND e.state='open' AND e.expires_at>now()
            AND m.state<>'no_reliable_match' LIMIT 1""", (row["entry_id"], user.id)).fetchone()
        if match:
            return row["preview_key"], "preview"
    raise HTTPException(404, "Photo not found.")


@router.get("/photos/{photo_id}/link")
def photo_link(photo_id: UUID, request: Request, user: Viewer):
    state = request.app.state
    with state.db.connection() as conn:
        _, variant = photo_key(conn, photo_id, user)
    expires = int(time()) + 120
    sig = sign_photo(state.settings.signing_key.get_secret_value(), user.id, photo_id, variant, expires)
    return {"url": f"/api/photos/{photo_id}?variant={variant}&expires={expires}&sig={sig}", "expires": expires}


@router.get("/photos/{photo_id}")
def download_photo(photo_id: UUID, variant: str, expires: int, sig: str, request: Request, user: Viewer):
    state = request.app.state
    if len(sig) != 64 or not verify_photo(state.settings.signing_key.get_secret_value(),
                                           user.id, photo_id, variant, expires, sig):
        raise HTTPException(404, "Photo link expired or invalid.")
    with state.db.connection() as conn:
        key, allowed = photo_key(conn, photo_id, user)
    if variant != allowed:
        raise HTTPException(404, "Photo not found.")
    return Response(state.store.get(key), media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})
