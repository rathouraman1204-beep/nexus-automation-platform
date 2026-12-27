from typing import Any

from app.config import get_settings
from app.integrations.base import Connector, ConnectorAction, ConnectorTrigger, mock_base, request_json


def _token(creds: dict[str, Any]) -> str:
    token = creds.get("access_token") or creds.get("token") or creds.get("api_key") or creds.get("bot_token")
    if not token:
        raise RuntimeError("Credential is missing a token")
    return str(token)


def _auth_header(creds: dict[str, Any], prefix: str = "Bearer") -> dict[str, str]:
    return {"Authorization": f"{prefix} {_token(creds)}"}


def _base(creds: dict[str, Any], live: str) -> str:
    if creds.get("mock") and mock_base():
        return f"{mock_base()}/{creds.get('mock_provider', 'generic')}"
    return live


def test_gmail(creds: dict[str, Any]) -> dict[str, Any]:
    result = request_json("GET", f"{_base(creds, 'https://gmail.googleapis.com')}/gmail/v1/users/me/profile", headers=_auth_header(creds))
    email = result["body"].get("emailAddress") or result["body"].get("email")
    return {"ok": True, "account": email or "gmail"}


def exec_gmail(action: str, creds: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    base = _base(creds, "https://gmail.googleapis.com")
    headers = _auth_header(creds)
    if action == "list_messages":
        return request_json("GET", f"{base}/gmail/v1/users/me/messages", headers=headers, params={"maxResults": params.get("maxResults", 10)})
    if action == "send_email":
        payload = {
            "to": params.get("to") or params.get("input", {}).get("to"),
            "subject": params.get("subject") or params.get("input", {}).get("subject"),
            "body": params.get("body") or params.get("input", {}).get("body"),
        }
        return request_json("POST", f"{base}/gmail/v1/users/me/messages/send", headers=headers, json_body=payload)
    raise RuntimeError(f"Unknown Gmail action: {action}")


def test_drive(creds: dict[str, Any]) -> dict[str, Any]:
    result = request_json("GET", f"{_base(creds, 'https://www.googleapis.com')}/drive/v3/about", headers=_auth_header(creds), params={"fields": "user"})
    user = (result["body"].get("user") or {}).get("emailAddress") or result["body"].get("email")
    return {"ok": True, "account": user or "drive"}


def exec_drive(action: str, creds: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    base = _base(creds, "https://www.googleapis.com")
    headers = _auth_header(creds)
    if action == "list_files":
        return request_json("GET", f"{base}/drive/v3/files", headers=headers, params={"pageSize": params.get("pageSize", 10)})
    if action == "delete_file":
        file_id = params.get("fileId") or params.get("input", {}).get("fileId")
        return request_json("DELETE", f"{base}/drive/v3/files/{file_id}", headers=headers)
    raise RuntimeError(f"Unknown Drive action: {action}")


def test_sheets(creds: dict[str, Any]) -> dict[str, Any]:
    spreadsheet_id = creds.get("spreadsheet_id") or ("healthcheck" if creds.get("mock") else "")
    if not spreadsheet_id:
        raise RuntimeError("Google Sheets connection test needs spreadsheet_id")
    result = request_json(
        "GET",
        f"{_base(creds, 'https://sheets.googleapis.com')}/v4/spreadsheets/{spreadsheet_id}",
        headers=_auth_header(creds),
        params={"fields": "spreadsheetId,properties.title"},
    )
    return {"ok": True, "account": result["body"].get("properties", {}).get("title") or spreadsheet_id}


def exec_sheets(action: str, creds: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    base = _base(creds, "https://sheets.googleapis.com")
    headers = _auth_header(creds)
    spreadsheet_id = params.get("spreadsheetId") or creds.get("spreadsheet_id")
    range_name = params.get("range", "Sheet1!A1")
    if action == "read_rows":
        return request_json("GET", f"{base}/v4/spreadsheets/{spreadsheet_id}/values/{range_name}", headers=headers)
    if action == "append_row":
        values = params.get("values") or [list((params.get("input") or {}).values())]
        return request_json(
            "POST",
            f"{base}/v4/spreadsheets/{spreadsheet_id}/values/{range_name}:append",
            headers=headers,
            params={"valueInputOption": "USER_ENTERED"},
            json_body={"values": values},
        )
    raise RuntimeError(f"Unknown Sheets action: {action}")


def test_telegram(creds: dict[str, Any]) -> dict[str, Any]:
    token = _token(creds)
    base = _base(creds, "https://api.telegram.org")
    result = request_json("GET", f"{base}/bot{token}/getMe")
    username = (result["body"].get("result") or {}).get("username") or result["body"].get("username")
    return {"ok": True, "account": username or "telegram-bot"}


def exec_telegram(action: str, creds: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    token = _token(creds)
    base = _base(creds, "https://api.telegram.org")
    if action == "send_message":
        payload = {
            "chat_id": params.get("chatId") or params.get("input", {}).get("chatId"),
            "text": params.get("text") or params.get("input", {}).get("text"),
        }
        return request_json("POST", f"{base}/bot{token}/sendMessage", json_body=payload)
    raise RuntimeError(f"Unknown Telegram action: {action}")


def test_github(creds: dict[str, Any]) -> dict[str, Any]:
    result = request_json("GET", f"{_base(creds, 'https://api.github.com')}/user", headers={**_auth_header(creds), "Accept": "application/vnd.github+json"})
    return {"ok": True, "account": result["body"].get("login") or "github"}


def exec_github(action: str, creds: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    base = _base(creds, "https://api.github.com")
    headers = {**_auth_header(creds), "Accept": "application/vnd.github+json"}
    if action == "get_repo":
        repo = params.get("repo") or params.get("input", {}).get("repo")
        return request_json("GET", f"{base}/repos/{repo}", headers=headers)
    if action == "create_issue":
        repo = params.get("repo") or params.get("input", {}).get("repo")
        payload = {
            "title": params.get("title") or params.get("input", {}).get("title"),
            "body": params.get("body") or params.get("input", {}).get("body", ""),
        }
        return request_json("POST", f"{base}/repos/{repo}/issues", headers=headers, json_body=payload)
    raise RuntimeError(f"Unknown GitHub action: {action}")


def test_slack(creds: dict[str, Any]) -> dict[str, Any]:
    result = request_json("POST", f"{_base(creds, 'https://slack.com/api')}/auth.test", headers=_auth_header(creds))
    if result["body"].get("ok") is False:
        raise RuntimeError(result["body"].get("error") or "Slack auth failed")
    return {"ok": True, "account": result["body"].get("user") or result["body"].get("team") or "slack"}


def exec_slack(action: str, creds: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    if action == "post_message":
        payload = {
            "channel": params.get("channel") or params.get("input", {}).get("channel"),
            "text": params.get("text") or params.get("input", {}).get("text"),
        }
        result = request_json("POST", f"{_base(creds, 'https://slack.com/api')}/chat.postMessage", headers=_auth_header(creds), json_body=payload)
        if result["body"].get("ok") is False:
            raise RuntimeError(result["body"].get("error") or "Slack post failed")
        return result
    raise RuntimeError(f"Unknown Slack action: {action}")


def test_discord(creds: dict[str, Any]) -> dict[str, Any]:
    result = request_json("GET", f"{_base(creds, 'https://discord.com/api/v10')}/users/@me", headers=_auth_header(creds, "Bot" if creds.get("bot_token") else "Bearer"))
    return {"ok": True, "account": result["body"].get("username") or "discord"}


def exec_discord(action: str, creds: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    headers = _auth_header(creds, "Bot" if creds.get("bot_token") else "Bearer")
    if action == "send_message":
        channel = params.get("channelId") or params.get("input", {}).get("channelId")
        payload = {"content": params.get("text") or params.get("input", {}).get("text")}
        return request_json("POST", f"{_base(creds, 'https://discord.com/api/v10')}/channels/{channel}/messages", headers=headers, json_body=payload)
    raise RuntimeError(f"Unknown Discord action: {action}")


def test_notion(creds: dict[str, Any]) -> dict[str, Any]:
    result = request_json(
        "GET",
        f"{_base(creds, 'https://api.notion.com')}/v1/users/me",
        headers={**_auth_header(creds), "Notion-Version": "2022-06-28"},
    )
    return {"ok": True, "account": result["body"].get("name") or "notion"}


def exec_notion(action: str, creds: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    headers = {**_auth_header(creds), "Notion-Version": "2022-06-28"}
    base = _base(creds, "https://api.notion.com")
    if action == "create_page":
        payload = params.get("page") or {
            "parent": {"database_id": params.get("databaseId")},
            "properties": params.get("properties") or {},
        }
        return request_json("POST", f"{base}/v1/pages", headers=headers, json_body=payload)
    if action == "search":
        return request_json("POST", f"{base}/v1/search", headers=headers, json_body={"query": params.get("query", "")})
    raise RuntimeError(f"Unknown Notion action: {action}")


def test_rest(creds: dict[str, Any]) -> dict[str, Any]:
    url = creds.get("base_url") or creds.get("test_url")
    if not url:
        raise RuntimeError("REST credential needs base_url or test_url")
    headers = {}
    if creds.get("token") or creds.get("api_key"):
        headers["Authorization"] = f"Bearer {_token(creds)}"
    result = request_json(creds.get("test_method", "GET"), url, headers=headers)
    return {"ok": True, "account": url, "status": result["status"]}


def exec_rest(action: str, creds: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    if action != "request":
        raise RuntimeError(f"Unknown REST action: {action}")
    base = (creds.get("base_url") or "").rstrip("/")
    path = params.get("path") or params.get("input", {}).get("path") or ""
    url = params.get("url") or f"{base}{path}"
    headers = dict(params.get("headers") or {})
    if creds.get("token") or creds.get("api_key"):
        headers.setdefault("Authorization", f"Bearer {_token(creds)}")
    return request_json(params.get("method", "GET"), url, headers=headers, json_body=params.get("body") or params.get("input"))


def test_webhook(creds: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "account": "webhook", "note": "Webhook credentials store an optional signing secret"}


def exec_webhook(action: str, creds: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "action": action, "secretConfigured": bool(creds.get("secret"))}


def _oauth(provider: str, auth_url: str, token_url: str, scopes: list[str], client_id: str) -> dict[str, Any]:
    return {
        "provider": provider,
        "authorizationUrl": auth_url,
        "tokenUrl": token_url,
        "scopes": scopes,
        "configured": bool(client_id),
    }


def build_connectors() -> list[Connector]:
    settings = get_settings()
    obj = {"type": "object"}
    return [
        Connector(
            "gmail",
            "Gmail",
            "google",
            "Read and send Gmail messages.",
            ["oauth2"],
            "Connect a Google OAuth app with gmail.readonly and gmail.send. Live calls stay disabled until OAuth succeeds.",
            [
                ConnectorAction("list_messages", "List messages", "List recent messages.", obj, obj),
                ConnectorAction("send_email", "Send email", "Send an email.", obj, obj, sensitive=True),
            ],
            [ConnectorTrigger("new_message", "New message", "Fires when a matching message is received.", obj)],
            test_gmail,
            exec_gmail,
            _oauth("google", "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token", ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send"], settings.google_client_id),
        ),
        Connector(
            "google_drive",
            "Google Drive",
            "google",
            "List and manage Drive files.",
            ["oauth2"],
            "Uses Google OAuth with drive.metadata.readonly and drive.file.",
            [
                ConnectorAction("list_files", "List files", "List Drive files.", obj, obj),
                ConnectorAction("delete_file", "Delete file", "Delete a Drive file.", obj, obj, sensitive=True),
            ],
            [ConnectorTrigger("new_file", "New file", "Fires when a new file appears.", obj)],
            test_drive,
            exec_drive,
            _oauth("google", "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token", ["https://www.googleapis.com/auth/drive.metadata.readonly", "https://www.googleapis.com/auth/drive.file"], settings.google_client_id),
        ),
        Connector(
            "google_sheets",
            "Google Sheets",
            "google",
            "Read and append spreadsheet rows.",
            ["oauth2"],
            "Uses Google OAuth with spreadsheets scope. A connection test reads spreadsheet metadata.",
            [
                ConnectorAction("read_rows", "Read rows", "Read a range.", obj, obj),
                ConnectorAction("append_row", "Append row", "Append values to a sheet.", obj, obj),
            ],
            [ConnectorTrigger("new_row", "New row", "Fires when a row is added.", obj)],
            test_sheets,
            exec_sheets,
            _oauth("google", "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token", ["https://www.googleapis.com/auth/spreadsheets"], settings.google_client_id),
        ),
        Connector(
            "telegram",
            "Telegram",
            "messaging",
            "Send Telegram bot messages.",
            ["bot_token"],
            "Store a bot token from BotFather. Connection test calls getMe.",
            [ConnectorAction("send_message", "Send message", "Send a chat message.", obj, obj, sensitive=True)],
            [ConnectorTrigger("new_message", "New message", "Incoming bot update.", obj)],
            test_telegram,
            exec_telegram,
        ),
        Connector(
            "github",
            "GitHub",
            "developer",
            "Read repositories and create issues.",
            ["oauth2", "api_key"],
            "Use a GitHub OAuth app or a personal access token. Connection test calls GET /user.",
            [
                ConnectorAction("get_repo", "Get repository", "Fetch repository metadata.", obj, obj),
                ConnectorAction("create_issue", "Create issue", "Create an issue.", obj, obj, sensitive=True),
            ],
            [ConnectorTrigger("issues", "Issue event", "Incoming GitHub issue webhook.", obj)],
            test_github,
            exec_github,
            _oauth("github", "https://github.com/login/oauth/authorize", "https://github.com/login/oauth/access_token", ["repo", "read:user"], settings.github_client_id),
        ),
        Connector(
            "slack",
            "Slack",
            "messaging",
            "Post Slack messages.",
            ["oauth2", "bot_token"],
            "OAuth or bot token. Connection test calls auth.test.",
            [ConnectorAction("post_message", "Post message", "Post a channel message.", obj, obj, sensitive=True)],
            [ConnectorTrigger("message", "New message", "Incoming Slack event.", obj)],
            test_slack,
            exec_slack,
            _oauth("slack", "https://slack.com/oauth/v2/authorize", "https://slack.com/api/oauth.v2.access", ["chat:write", "channels:read"], settings.slack_client_id),
        ),
        Connector(
            "discord",
            "Discord",
            "messaging",
            "Send Discord messages.",
            ["oauth2", "bot_token"],
            "Bot token or OAuth. Connection test calls /users/@me.",
            [ConnectorAction("send_message", "Send message", "Send a channel message.", obj, obj, sensitive=True)],
            [ConnectorTrigger("message", "New message", "Incoming Discord event.", obj)],
            test_discord,
            exec_discord,
            _oauth("discord", "https://discord.com/api/oauth2/authorize", "https://discord.com/api/oauth2/token", ["bot", "identify"], settings.discord_client_id),
        ),
        Connector(
            "notion",
            "Notion",
            "productivity",
            "Search and create Notion pages.",
            ["oauth2", "api_key"],
            "Internal integration token or OAuth. Connection test calls /v1/users/me.",
            [
                ConnectorAction("search", "Search", "Search pages.", obj, obj),
                ConnectorAction("create_page", "Create page", "Create a page.", obj, obj),
            ],
            [ConnectorTrigger("page_updated", "Page updated", "Incoming Notion change.", obj)],
            test_notion,
            exec_notion,
            _oauth("notion", "https://api.notion.com/v1/oauth/authorize", "https://api.notion.com/v1/oauth/token", [], settings.notion_client_id),
        ),
        Connector(
            "rest",
            "Generic REST API",
            "developer",
            "Call a user-defined REST API.",
            ["api_key", "none"],
            "Configure a base URL and optional token. Connection test calls the configured test URL.",
            [ConnectorAction("request", "HTTP request", "Perform a REST call.", obj, obj)],
            [],
            test_rest,
            exec_rest,
        ),
        Connector(
            "webhook",
            "Generic Webhooks",
            "developer",
            "Receive signed HTTP events.",
            ["none", "hmac"],
            "NEXUS issues a unique webhook URL. Optional HMAC secrets are stored encrypted.",
            [ConnectorAction("inspect", "Inspect registration", "Return webhook configuration status.", obj, obj)],
            [ConnectorTrigger("incoming", "Incoming webhook", "Starts a published workflow.", obj)],
            test_webhook,
            exec_webhook,
        ),
    ]
