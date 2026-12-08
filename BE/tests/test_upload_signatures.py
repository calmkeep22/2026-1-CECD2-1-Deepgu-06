from app.services.upload_policy import _has_expected_signature


def test_mp4_signature_requires_ftyp_as_first_box():
    valid = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
    disguised = b"malicious-prefix-ftyp-is-not-a-box"

    assert _has_expected_signature(valid, "video") is True
    assert _has_expected_signature(disguised, "video") is False


def test_thumbnail_signature_accepts_jpeg_and_png_only():
    assert _has_expected_signature(b"\xff\xd8\xffimage", "thumbnail") is True
    assert _has_expected_signature(b"\x89PNG\r\n\x1a\nimage", "thumbnail") is True
    assert _has_expected_signature(b"GIF89a", "thumbnail") is False
