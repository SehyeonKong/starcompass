"""PowerPoint·엑셀 글 꺼내기와 위치 이름(슬라이드 n·시트 '이름'), PDF 쪽 이름이 저장됨."""
from pptx import Presentation
from pptx.util import Inches
from openpyxl import Workbook

from starcompass.adapters.extractors import BasicExtractor


def make_pptx(path):
    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[0])
    s1.shapes.title.text = "졸업작품 중간 발표"
    s1.placeholders[1].text = "팀 스타컴퍼스"
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "일정"
    tbl = s2.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    tbl.cell(0, 0).text, tbl.cell(0, 1).text, tbl.cell(1, 0).text, tbl.cell(1, 1).text = "단계", "날짜", "데모", "12/10"
    s2.notes_slide.notes_text_frame.text = "데모 영상 1분 준비"
    prs.save(path)


def test_pptx_slides_tables_notes(tmp_path):
    p = tmp_path / "발표.pptx"
    make_pptx(p)
    ex = BasicExtractor().extract_file(str(p), "발표.pptx")
    assert ex.method == "pptx" and ex.title == "졸업작품 중간 발표" and ex.locs == ["슬라이드 1", "슬라이드 2"]
    s2 = ex.text.split("\f")[1]
    assert "데모\t12/10" in s2 and "[메모] 데모 영상 1분 준비" in s2


def test_xlsx_sheets(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "예산"
    ws.append(["항목", "금액"]); ws.append(["대관료", 300000]); ws.append(["합계", "=SUM(B2:B2)"])
    wb.create_sheet("일정").append(["리허설", "12/9"])
    p = tmp_path / "부스.xlsx"
    wb.save(p)
    ex = BasicExtractor().extract_file(str(p), "부스.xlsx")
    assert ex.method == "xlsx" and ex.locs == ["시트 '예산'", "시트 '일정'"]
    assert "대관료\t300000" in ex.text.split("\f")[0] and "리허설\t12/9" in ex.text.split("\f")[1]


def test_locs_saved_with_item(env, tmp_path):
    p = tmp_path / "발표.pptx"
    make_pptx(p)
    iid = env["ingest"].add_file("발표.pptx", p.read_bytes())
    it = env["store"].get(iid)
    assert it["locs"] == ["슬라이드 1", "슬라이드 2"] and it["extract_method"] == "pptx"
    assert any(h["item"]["id"] == iid for h in env["search"].run("데모 영상")["results"])


def test_overview_covers_every_part():
    from starcompass.enrich_spec import overview
    text = "\f".join(["가" * 5000, "", "나" * 5000, "다" * 10])
    ov = overview(text, ["시트 'A'", "시트 'B'", "시트 'C'", "시트 'D'"], budget=900)
    assert "[시트 'A']" in ov and "[시트 'C']" in ov and "[시트 'D']" in ov and "[시트 'B']" not in ov and len(ov) < 1000
    assert overview("한 덩어리", []) == "한 덩어리"


def test_search_points_to_slide_and_drawer_has_anchors(tmp_path):
    from fastapi.testclient import TestClient
    from starcompass.web.app import create_app
    from tests.conftest import FakeClock, FakeFetcher
    p = tmp_path / "발표.pptx"
    make_pptx(p)
    app = create_app(str(tmp_path / "d"), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/files", files=[("files", ("발표.pptx", p.read_bytes(), "application/octet-stream"))]).json()["ids"][0]
        r = app.state.ingest and __import__("starcompass.services", fromlist=["Search"]).Search(app.state.store).run("데모 영상")
        hit = next(x for x in r["results"] if x["item"]["id"] == iid)
        assert hit["loc"] == "슬라이드 2" and hit["loc_i"] == 1
        html = c.get("/f/search", params={"q": "데모 영상"}).text
        assert 'data-loc="1"' in html and ">슬라이드 2<" in html
        d = c.get(f"/f/item/{iid}").text
        assert 'id="loc-0"' in d and 'id="loc-1"' in d and "슬라이드 2</h4>" in d


def test_ask_sends_matched_slide_and_cites_location(tmp_path):
    from fastapi.testclient import TestClient
    from starcompass.web.app import create_app
    from tests.conftest import FakeClock, FakeFetcher

    class Ans:
        prompts = []

        def answer(self, system, prompt, on_text):
            Ans.prompts.append(prompt)
            on_text("데모 영상은 1분이에요 [1]")
            return "데모 영상은 1분이에요 [1]"
    p = tmp_path / "발표.pptx"
    make_pptx(p)
    app = create_app(str(tmp_path / "d"), fetcher=FakeFetcher(), clock=FakeClock(), background=False, answerer=Ans())
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        c.post("/api/files", files=[("files", ("발표.pptx", p.read_bytes(), "application/octet-stream"))])
        jid = c.post("/api/ask", data={"q": "데모 영상 몇 분짜리로 준비해야 해?", "force": 1}).json()["id"]
        html = c.get(f"/f/answer/{jid}").text
    assert '위치="슬라이드 2"' in Ans.prompts[-1] and "데모 영상 1분 준비" in Ans.prompts[-1]
    assert 'data-loc="1"' in html and "· 슬라이드 2" in html
