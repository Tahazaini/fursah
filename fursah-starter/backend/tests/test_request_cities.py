import json

from app import main
from app.data import catalog_cities
from conftest import DEFAULT_NOW as NOW, answer_reply, api_request, chat_response
from model_fakes import fake_chat, match_catalog_ids

QUERY = "إدارة مشروع صغير في مكة المكرمة"


def test_a_request_naming_a_catalog_city_keeps_that_city_and_the_schema_offers_the_catalog(monkeypatch):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    schemas = []

    def handler(req):
        body = json.loads(req.content)
        schema = body["response_format"]["json_schema"]
        schemas.append(schema["schema"])
        user = json.loads(body["messages"][1]["content"])
        matched = match_catalog_ids(user["catalog"], ["إدارة مشروع صغير"])
        return chat_response(answer_reply(cities=["مكة المكرمة"], topic="إدارة مشروع صغير", matched_title_ids=matched))

    monkeypatch.setattr("app.llm.chat", fake_chat(handler))
    res = api_request("POST", "/api/v1/discover", json={"query": QUERY, "profile": {}, "constraints": {}})
    assert "المدن المفضلة: مكة المكرمة" in res.json()["interpreted_filters"]
    (schema,) = schemas
    enum = schema["properties"]["cities"]["items"]["properties"]["name"]["enum"]
    assert enum == catalog_cities(main.settings.data_dir)
