"""인스타 게시물 읽기 — 실제 인스타·gallery-dl은 부르지 않고 가짜로."""
import json

import pytest

from starcompass.adapters.instagram import InstaError, canonical, cdn_host, parse_dump, post_code

DUMP = json.dumps([
    [2, {"username": "dev.tips", "fullname": "개발 꿀팁", "description": "git rebase -i 로 커밋 합치기\n#git #꿀팁", "date": "2026-11-20 10:00:00"}],
    [3, "https://scontent-ssn1-1.cdninstagram.com/v/a.jpg", {"extension": "jpg", "num": 1}],
    [3, "https://scontent-ssn1-1.cdninstagram.com/v/b.mp4", {"extension": "mp4", "num": 2, "display_url": "https://scontent-ssn1-1.cdninstagram.com/v/b_cover.jpg"}],
])


def test_post_code_and_canonical():
    assert post_code("https://www.instagram.com/p/ABC_1-x/?igsh=xyz") == ("p", "ABC_1-x")
    assert post_code("https://instagram.com/reel/XYZ/") == ("reel", "XYZ")
    assert post_code("https://www.instagram.com/someone/p/ABC/") == ("p", "ABC")
    assert post_code("https://www.instagram.com/someone/") is None
    assert post_code("https://evil-instagram.com/p/ABC/") is None
    assert canonical("https://instagram.com/reels/XYZ/?x=1") == "https://www.instagram.com/reel/XYZ/"
    assert cdn_host("https://scontent.cdninstagram.com/a.jpg") and not cdn_host("http://scontent.cdninstagram.com/a.jpg")
    assert not cdn_host("https://127.0.0.1/a.jpg") and not cdn_host("https://cdninstagram.com.evil.io/a.jpg")


def test_parse_dump():
    p = parse_dump(DUMP)
    assert p["author"] == "dev.tips" and p["caption"].startswith("git rebase")
    assert p["images"] == ["https://scontent-ssn1-1.cdninstagram.com/v/a.jpg", "https://scontent-ssn1-1.cdninstagram.com/v/b_cover.jpg"]
    assert p["video"] is True
    with pytest.raises(InstaError):
        parse_dump("[]")
    with pytest.raises(InstaError):
        parse_dump(json.dumps([[-1, {"message": "HttpError: 401 Unauthorized"}]]))


class FakeSocial:
    def __init__(self, post=None, fail=None):
        self.post, self.fail, self.calls = post, fail, []

    def handles(self, url):
        return post_code(url) is not None

    def fetch(self, url, out_dir):
        self.calls.append(url)
        if self.fail:
            raise InstaError(self.fail)
        return self.post


def test_ingest_reads_caption(env):
    env["ingest"].social = FakeSocial(dict(author="dev.tips", fullname="", caption="git rebase -i 로 커밋 합치기\n#git", images=[], video=False))
    iid = env["ingest"].add_text("https://www.instagram.com/p/ABC/?igsh=1")
    it = env["store"].get(iid)
    assert it["title"] == "git rebase -i 로 커밋 합치기" and "@dev.tips" in it["text"]
    assert it["extract_method"] == "instagram" and it["cat_name"] == "개발"
    other = env["ingest"].add_text("https://example.com/x")      # 인스타가 아니면 원래대로
    assert env["ingest"].social.calls == ["https://www.instagram.com/p/ABC/?igsh=1"] and env["store"].get(other)


def test_ingest_keeps_link_when_instagram_fails(env):
    env["ingest"].social = FakeSocial(fail="HttpError: 401 Unauthorized")
    iid = env["ingest"].add_text("https://www.instagram.com/p/ABC/")
    it = env["store"].get(iid)
    assert it["source_url"] == "https://www.instagram.com/p/ABC/" and it["extract_note"].startswith("내용 못 가져옴")
    assert not it["error"]


def test_delete_removes_instagram_photos(env, tmp_path):
    """자료를 지우면 표지뿐 아니라 그 게시물 사진 폴더(files/insta/<id>)도 지움. 다른 자료 사진은 그대로."""
    import os
    ing = env["ingest"]

    class Saver(FakeSocial):
        def fetch(self, url, out_dir):
            os.makedirs(out_dir, exist_ok=True)
            imgs = []
            for n in ("1.jpg", "2.jpg"):
                p = os.path.join(out_dir, n)
                open(p, "wb").write(b"jpg")
                imgs.append(p)
            return dict(author="a", fullname="", caption="사진 두 장", images=imgs, video=False)

    ing.social = Saver()
    a = ing.add_text("https://www.instagram.com/p/AAA/")
    b = ing.add_text("https://www.instagram.com/p/BBB/")
    folder_a, folder_b = (os.path.join(ing.files_dir, "insta", str(i)) for i in (a, b))
    assert len(os.listdir(folder_a)) == 2 and env["store"].get(a)["file_path"].startswith(folder_a)
    ing.delete(a)
    assert not os.path.exists(folder_a) and len(os.listdir(folder_b)) == 2
