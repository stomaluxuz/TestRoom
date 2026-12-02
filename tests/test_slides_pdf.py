"""PDF-рендер презентации (картинками) — базовые проверки: валидный PDF, нужное число страниц,
работает без фото и с битым фото (не падает)."""
import io

from app.slides_pdf import build_pdf


def _slides():
    return [
        {"title": "Этап 1. Опрос", "bullets": ["Жалобы и анамнез.", "История болезни.", "Аллергии."]},
        {"title": "Этап 2. Осмотр", "bullets": ["Осмотр лица.", "Цвет кожи."],
         "images": [b"not-an-image"], "image_src": [{"caption": "Фото", "source": "Open-i"}]},
    ]


def test_build_pdf_valid_and_pages():
    name, data = build_pdf("Этапы обследования пациента", "Группа Про", _slides(),
                           sources=["Робустова. Хирургическая стоматология"], lang="ru")
    assert name.endswith(".pdf")
    assert data[:5] == b"%PDF-"           # валидный PDF
    assert len(data) > 2000
    # обложка + 2 слайда + литература = 4 страницы
    assert data.count(b"/Type /Page") >= 4 or data.count(b"/Type/Page") >= 4


def test_build_pdf_bad_image_does_not_crash():
    # битые байты картинки не должны ронять рендер — слайд просто без фото
    name, data = build_pdf("Тест", "", [{"title": "A", "bullets": ["раз", "два"], "images": [b"xx"]}],
                           sources=None, lang="ru")
    assert data[:5] == b"%PDF-"


def test_build_pdf_empty_slides():
    name, data = build_pdf("Пустая", "", [], sources=None, lang="uz")
    assert data[:5] == b"%PDF-"           # хотя бы обложка
