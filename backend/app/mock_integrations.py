from fastapi import FastAPI, Header, HTTPException, Request

app = FastAPI(title="NEXUS mock integrations")


def require_auth(authorization: str | None) -> None:
    if not authorization:
        raise HTTPException(status_code=401, detail="missing auth")


@app.get("/gmail/gmail/v1/users/me/profile")
def gmail_profile(authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"emailAddress": "mock-gmail@example.test"}


@app.get("/gmail/gmail/v1/users/me/messages")
def gmail_messages(authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"messages": [{"id": "m1", "threadId": "t1"}]}


@app.post("/gmail/gmail/v1/users/me/messages/send")
async def gmail_send(request: Request, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"id": "sent-1", "payload": await request.json()}


@app.get("/google_drive/drive/v3/about")
def drive_about(authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"user": {"emailAddress": "mock-drive@example.test"}}


@app.get("/google_drive/drive/v3/files")
def drive_files(authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"files": [{"id": "f1", "name": "Invoice.pdf"}]}


@app.delete("/google_drive/drive/v3/files/{file_id}")
def drive_delete(file_id: str, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"deleted": file_id}


@app.get("/google_sheets/v4/spreadsheets/{spreadsheet_id}")
def sheets_get(spreadsheet_id: str, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"spreadsheetId": spreadsheet_id, "properties": {"title": "Mock Sheet"}}


@app.get("/google_sheets/v4/spreadsheets/{spreadsheet_id}/values/{range_name}")
def sheets_values(spreadsheet_id: str, range_name: str, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"range": range_name, "values": [["vendor", "amount"], ["Acme", "42"]]}


@app.post("/google_sheets/v4/spreadsheets/{spreadsheet_id}/values/{range_name}:append")
async def sheets_append(spreadsheet_id: str, range_name: str, request: Request, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"spreadsheetId": spreadsheet_id, "updates": await request.json()}


@app.get("/telegram/bot{token}/getMe")
def telegram_me(token: str):
    if not token:
        raise HTTPException(status_code=401, detail="missing token")
    return {"ok": True, "result": {"username": "nexus_mock_bot"}}


@app.post("/telegram/bot{token}/sendMessage")
async def telegram_send(token: str, request: Request):
    return {"ok": True, "result": await request.json()}


@app.get("/github/user")
def github_user(authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"login": "nexus-mock"}


@app.get("/github/repos/{owner}/{repo}")
def github_repo(owner: str, repo: str, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"full_name": f"{owner}/{repo}"}


@app.post("/github/repos/{owner}/{repo}/issues")
async def github_issue(owner: str, repo: str, request: Request, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    body = await request.json()
    return {"number": 1, "title": body.get("title"), "repo": f"{owner}/{repo}"}


@app.post("/slack/auth.test")
def slack_auth(authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"ok": True, "user": "nexus-mock", "team": "mock"}


@app.post("/slack/chat.postMessage")
async def slack_post(request: Request, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"ok": True, "message": await request.json()}


@app.get("/discord/users/@me")
def discord_me(authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"username": "nexus-mock"}


@app.post("/discord/channels/{channel_id}/messages")
async def discord_send(channel_id: str, request: Request, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"id": "d1", "channel_id": channel_id, "content": (await request.json()).get("content")}


@app.get("/notion/v1/users/me")
def notion_me(authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"name": "nexus-mock"}


@app.post("/notion/v1/search")
async def notion_search(request: Request, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"results": [], "query": (await request.json()).get("query")}


@app.post("/notion/v1/pages")
async def notion_page(request: Request, authorization: str | None = Header(default=None)):
    require_auth(authorization)
    return {"id": "page-1", "payload": await request.json()}


_poll_counter = {"value": 0}


@app.get("/generic/health")
def generic_health():
    return {"ok": True}


@app.get("/generic/fail")
def generic_fail():
    from fastapi import HTTPException

    raise HTTPException(status_code=503, detail="mock poll unavailable")


@app.get("/generic/poll")
def generic_poll():
    _poll_counter["value"] += 1
    current = _poll_counter["value"]
    items = [{"id": f"evt-{index}", "value": index} for index in range(1, current + 1)]
    return {"items": items, "mock": True}


@app.api_route("/generic/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def generic(path: str, request: Request):
    payload = None
    if request.method != "GET":
        try:
            payload = await request.json()
        except Exception:
            payload = None
    return {"ok": True, "path": path, "method": request.method, "payload": payload}


@app.get("/health")
def health():
    return {"status": "ok", "mock": True}
