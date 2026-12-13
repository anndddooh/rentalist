"""表紙の設定 API（PUT /api/series/{id}/cover/）のテスト。画像アップロードは廃止済み。"""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from catalog.models import Series, VolumeCover

URL = "https://example.com/cover.jpg"


@pytest.fixture
def series(user):
    return Series.objects.create(user=user, title="テスト作品")


def test_set_cover_by_url(api, series):
    res = api.put(
        f"/api/series/{series.id}/cover/",
        {"volume_number": 2, "image_url": URL},
        format="json",
    )
    assert res.status_code == 200
    assert res.data["resolved_url"] == URL
    cover = series.covers.get(volume_number=2)
    assert (cover.image_url, cover.source) == (URL, VolumeCover.SOURCE_MANUAL)


def test_upload_is_rejected_and_keeps_existing_cover(api, series):
    """旧 iOS アプリがファイルを送ってきても、既存の表紙を消さずに 400 を返す。"""
    VolumeCover.objects.create(
        series=series, volume_number=1, image_url=URL, source=VolumeCover.SOURCE_RAKUTEN
    )
    res = api.put(
        f"/api/series/{series.id}/cover/",
        {
            "volume_number": 1,
            "image_file": SimpleUploadedFile("c.png", b"x", content_type="image/png"),
        },
        format="multipart",
    )
    assert res.status_code == 400
    assert "画像URL" in res.data["detail"]
    cover = series.covers.get()
    assert (cover.image_url, cover.source) == (URL, VolumeCover.SOURCE_RAKUTEN)
    assert not cover.image_file


def test_existing_uploaded_cover_still_resolves(api, series):
    """廃止前にアップロードされた行は、これまでどおりの URL を返す。"""
    VolumeCover.objects.create(
        series=series,
        volume_number=1,
        image_file="covers/old.png",
        source=VolumeCover.SOURCE_UPLOAD,
    )
    res = api.get(f"/api/series/{series.id}/cover/", {"volume": 1})
    assert res.status_code == 200
    assert res.data["resolved_url"].endswith("/media/covers/old.png")


def test_admin_has_no_upload_field(client, admin_user, series, settings):
    # テスト環境では collectstatic 済みマニフェストが無いので、素の staticfiles を使う
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        },
    }
    cover = VolumeCover.objects.create(
        series=series, volume_number=1, image_url=URL, source=VolumeCover.SOURCE_RAKUTEN
    )
    client.force_login(admin_user)
    for path in ("add/", f"{cover.id}/change/"):
        res = client.get(f"/admin/catalog/volumecover/{path}")
        assert res.status_code == 200
        assert 'type="file"' not in res.content.decode()
