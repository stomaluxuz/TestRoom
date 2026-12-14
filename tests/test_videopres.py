"""Видео-презентация: лёгкие проверки без ffmpeg/сети (текст озвучки, включённость).
Полный пайплайн (рендер+озвучка+ffmpeg) проверяется интеграционно вручную — тут только логика."""
from app import neuronai, videopres
from app.config import settings


def test_narration_cleans_bullets():
    sl = {"title": "Кариес", "bullets": ["• бактерии и кислоты", "- потеря минералов.", "   "]}
    out = videopres._narration(sl)
    assert "•" not in out and out.startswith("Кариес.")
    assert "бактерии и кислоты." in out and "потеря минералов." in out


def test_narration_empty_slide():
    assert videopres._narration({"title": "", "bullets": []}).strip() == ""


def test_neuronai_enabled_flag(monkeypatch):
    monkeypatch.setattr(settings, "neuronai_api_key", "")
    assert neuronai.is_enabled() is False
    monkeypatch.setattr(settings, "neuronai_api_key", "nai_test")
    assert neuronai.is_enabled() is True
