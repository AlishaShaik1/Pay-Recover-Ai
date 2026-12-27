"""Standalone loopback AP lab with its own receipt database."""
import hmac
import os
import sqlite3
import time
from contextlib import contextmanager
from html import escape
from typing import Literal
from uuid import UUID, uuid4

import jwt
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse

load_dotenv()
app = FastAPI(title="PayRecover controlled AP lab", docs_url=None, redoc_url=None)
MAX_UPLOAD = 10 * 1024 * 1024
FORM = """<!doctype html><html lang=en><meta charset=utf-8><title>AP test upload</title>
<h1>PayRecover AP test upload</h1>
<form><label>Invoice file <input type=file required></label><button>Submit invoice</button></form>
<output></output><script>
document.querySelector('form').onsubmit = async event => {
    event.preventDefault();
    const file = document.querySelector('input').files[0];
    const response = await fetch(location.pathname.replace('/browser/', '/receipts/') + location.search, {
        method: 'PUT', body: file, headers: {'Content-Type': file.type}
    });
    const result = await response.json();
    const output = document.querySelector('output');
    output.textContent = JSON.stringify(result);
    output.dataset.code = response.status;
};
</script></html>"""


def authorize(org: UUID, authorization: str = Header(default="")):
    secret = os.getenv("AP_LAB_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(503, "Lab authentication is not configured")
    try:
        scheme, token = authorization.split(" ", 1)
        if scheme.lower() != "bearer":
            raise ValueError
        claims = jwt.decode(token, secret, algorithms=["HS256"], audience="payrecover-ap-lab",
                            options={"require": ["exp", "sub"]})
        if hmac.compare_digest(claims["sub"], str(org)):
            return
    except (ValueError, jwt.PyJWTError):
        pass
    raise HTTPException(401, "Lab credential is invalid or expired")


@contextmanager
def database():
    db = sqlite3.connect(os.getenv("AP_LAB_DATABASE", "payrecover-ap-lab.db"), timeout=5)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                org TEXT NOT NULL, operation TEXT NOT NULL, reference TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL, submitted_at INTEGER NOT NULL, reviewed_at INTEGER,
                media_type TEXT NOT NULL, contents BLOB NOT NULL, PRIMARY KEY(org, operation))""")
            yield db
    finally:
        db.close()


def receipt(db, org, operation):
    row = db.execute("SELECT reference, status, submitted_at, reviewed_at FROM receipts WHERE org=? AND operation=?",
                     (str(org), str(operation))).fetchone()
    if not row:
        raise HTTPException(404, "Receipt not found")
    return dict(row)


@app.get("/health/{org}", dependencies=[Depends(authorize)])
def health(org: UUID):
    with database() as db:
        db.execute("CREATE TABLE IF NOT EXISTS lab_identity (key INTEGER PRIMARY KEY, id TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO lab_identity VALUES (1, ?)", (str(uuid4()),))
        return {"status": "ready", "instance": db.execute("SELECT id FROM lab_identity WHERE key=1").fetchone()[0]}


@app.put("/receipts/{org}/{operation}", dependencies=[Depends(authorize)])
async def upload(org: UUID, operation: UUID, deadline: int, request: Request):
    media_type = request.headers.get("content-type", "")
    signatures = {"application/pdf": b"%PDF-", "image/png": b"\x89PNG\r\n\x1a\n",
                  "image/jpeg": b"\xff\xd8\xff", "image/webp": b"RIFF"}
    payload = bytearray()
    async for part in request.stream():
        payload.extend(part)
        if len(payload) > MAX_UPLOAD:
            raise HTTPException(413, "Invoice exceeds the lab upload limit")
    if (media_type not in signatures or not payload.startswith(signatures[media_type])
            or (media_type == "image/webp" and payload[8:12] != b"WEBP")):
        raise HTTPException(422, "Unsupported or invalid invoice file")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT media_type, contents FROM receipts WHERE org=? AND operation=?",
                              (str(org), str(operation))).fetchone()
        if existing:
            if existing["media_type"] != media_type or existing["contents"] != payload:
                raise HTTPException(409, "Operation key already used for another file")
        else:
            stamp = int(time.time())
            if deadline <= stamp:
                raise HTTPException(409, "Operation lease has expired")
            db.execute("INSERT INTO receipts VALUES (?, ?, ?, 'pending', ?, NULL, ?, ?)",
                       (str(org), str(operation), str(uuid4()), stamp, media_type, bytes(payload)))
        return receipt(db, org, operation)


@app.get("/receipts/{org}/{operation}", dependencies=[Depends(authorize)])
def lookup(org: UUID, operation: UUID):
    with database() as db:
        # A negative verification must wait for any in-flight upload to commit.
        db.execute("BEGIN IMMEDIATE")
        return receipt(db, org, operation)


@app.post("/receipts/{org}/{operation}/decision", dependencies=[Depends(authorize)])
def review(org: UUID, operation: UUID, status: Literal["accepted", "rejected"]):
    with database() as db:
        saved = db.execute("UPDATE receipts SET status=?, reviewed_at=? WHERE org=? AND operation=? AND status='pending'",
                           (status, int(time.time()), str(org), str(operation))).rowcount
        result = receipt(db, org, operation)
        if not saved and result["status"] != status:
            raise HTTPException(409, "Receipt already reviewed")
        return result


@app.get("/browser/{org}/{operation}", response_class=HTMLResponse, dependencies=[Depends(authorize)])
def browser_upload(org: UUID, operation: UUID):
    return FORM


@app.get("/browser/{org}/{operation}/status", response_class=HTMLResponse, dependencies=[Depends(authorize)])
def browser_status(org: UUID, operation: UUID):
    import json

    return f"<h1>Invoice receipt</h1><output>{escape(json.dumps(lookup(org, operation)))}</output>"
