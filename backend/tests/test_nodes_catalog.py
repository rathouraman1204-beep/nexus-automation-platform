def test_node_catalog_covers_required_categories(client):
    response = client.get("/api/nodes")
    assert response.status_code == 200
    categories = {item["category"] for item in response.json()}
    for required in ["triggers", "applications", "ai", "transform", "logic", "http", "storage", "schedule", "code", "utilities"]:
        assert required in categories
    for item in response.json():
        assert item["inputSchema"]
        assert item["outputSchema"]
        assert "parametersSchema" in item


def test_integration_catalog(client):
    response = client.get("/api/integrations")
    keys = {item["key"] for item in response.json()}
    for required in ["gmail", "google_drive", "google_sheets", "telegram", "github", "slack", "discord", "notion", "rest", "webhook"]:
        assert required in keys
        item = next(entry for entry in response.json() if entry["key"] == required)
        assert item["actions"] or item["triggers"]
        assert item["documentation"]
