from __future__ import annotations

from app.bm25 import tokenize
from conftest import raw_reading
from model_fakes import discover_with_reading


def test_arabic_morphology_and_normalization():
    assert tokenize("البيانات") == tokenize("بيانات")
    assert tokenize("للبرمجة") == tokenize("برمجة")
    assert tokenize("والبيانات") == tokenize("بيانات")
    assert tokenize("بالتصميم") == tokenize("تصميم")
    assert tokenize("مَدْرَسَـة") == tokenize("مدرسه")
    assert tokenize("إدارة أدارة") == ["اداره", "اداره"]
    assert tokenize("٢٠٢٦ ۱۲") == ["2026", "12"]
    assert tokenize("Workshops COURSES Robotics") == ["workshop", "course", "robotic"]
    assert tokenize("في من the and of الان") == ["الان"]


def test_transliterated_python_queries_and_exact_title_over_http(monkeypatch, tmp_path):
    for query in ("ورشة بايثون للمبتدئين", "ورشة بيثون للمبتدئين"):
        reading = raw_reading(
            opportunity_types=["workshop"], beginner=True, topic="بايثون", search_terms=["بايثون", "Python"]
        )
        response = discover_with_reading(monkeypatch, tmp_path, query, reading)
        assert response.status_code == 200
        sources = [s for card in response.json()["recommendations"] for s in card["source_ids"]]
        assert "SRC-0139" in sources and "SRC-0140" in sources

    exact = discover_with_reading(monkeypatch, tmp_path, "إدارة مشروع صغير", raw_reading(topic="إدارة مشروع صغير"))
    assert exact.status_code == 200
    assert "SRC-0575" in exact.json()["recommendations"][0]["source_ids"]


def test_tokenizer_strips_the_definite_article_and_keeps_digits():
    assert tokenize("البايثون") == tokenize("بايثون") == ["بايثون"]
    assert tokenize("ISO 27001") == ["iso", "27001"]
