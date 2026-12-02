"""v0.1 전체 회귀 측정(PLAN D43, PRD §10 성공 기준 → docs/REGRESSION.md).

실제 데이터(~/StarcompassData)는 건드리지 않음: 임시 폴더에 앱을 띄워(받은 폴더도 임시) 잼.
Claude는 안 씀(규칙 정리). 맥 글자 인식(Vision)·격리 글 꺼내기·textutil·hdiutil은 실제로 씀.

실행: .venv/bin/python tools/regression_probe.py [--n 2000] [--chars 3000] [--keep]
  --n      채울 가짜 자료 수(PRD: 2,000개에서 끊김 없이)
  --chars  가짜 자료 하나의 본문 길이
  --keep   끝난 뒤 임시 폴더를 남김(경로를 알려 줌)
결과: 항목마다 숫자와 기준 통과 여부, 끝에 JSON 한 줄.
"""
import argparse
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from starcompass.config import default_dir  # noqa: E402

# 가짜 자료 낱말: 형식별 문서의 찾을 말과 일부러 겹치게('예산'·'마감'·'보고서'·'회의'·'계약') 해서 순위가 의미 있게
VOCAB = ("예산 마감 보고서 회의 계약 일정 프로젝트 정리 공부 개발 서버 데이터 분석 발표 자료 수업 과제 합주 녹음 곡 "
         "여행 숙소 맛집 운동 달리기 건강 고양이 강아지 책 영화 음악 기타 레슨 코드 파이썬 디자인 색상 글꼴 사진 "
         "카메라 노트북 키보드 모니터 전기 요금 관리비 세금 은행 적금 주식 뉴스 기사 블로그 영상 강의 시험 성적 "
         "학교 동아리 공연 무대 조명 음향 장비 대여 견적 메일 답장 연락 약속 저녁 점심 회사 면접 이력서 포트폴리오").split()

# 형식별 시험 문서: (파일 이름, 만드는 법, 본문, 찾을 말). 찾을 말은 파일 이름에 없는 내용 낱말
DOCS = [
    ("회의록.docx", "docx", "3분기 회의록\n다음 분기 홍보는 인스타그램 광고에 집중하기로 결정했다. 담당은 마케팅팀.", "인스타그램 광고"),
    ("발표.pptx", "pptx", ["표지", "현황", "물류 창고 자동화 로봇 도입 효과: 출고 시간 40% 단축"], "창고 자동화 로봇"),
    ("정산.xlsx", "xlsx", [("항목", "금액"), ("회식비", 320000), ("간식", 45000), ("교통비", 120000)], "회식비"),
    ("공문.hwpx", "hwpx", "체육대회 안내\n우천 시 실내 강당으로 장소를 변경합니다.", "우천 강당"),
    ("notice.pdf", "textpdf", "공지\n기말 보고서 제출 마감은 금요일 자정입니다. 늦은 제출은 감점.", "보고서 제출 마감"),
    ("scan.pdf", "scanpdf", "전세 계약 갱신 안내\n보증금 인상 상한은 5퍼센트입니다.", "보증금 인상 상한"),
    ("IMG_0412.png", "png", "주차권 등록은 관리사무소 2층에서", "주차권 관리사무소"),
]


def filler(rng: random.Random, i: int, chars: int) -> str:
    words, n = [], 0
    while n < chars:
        w = rng.choice(VOCAB)
        words.append(w + ("." if rng.random() < 0.12 else ""))
        n += len(w) + 1
    title = " ".join(rng.sample(VOCAB, 3)) + f" 메모 {i}"
    return title + "\n" + " ".join(words)


def make_doc(kind: str, path: str, body, mkdoc: str) -> None:
    if kind == "docx":
        html = path + ".html"
        with open(html, "w", encoding="utf-8") as f:
            f.write('<html><meta charset="utf-8"><body>' + "".join(f"<p>{line}</p>" for line in body.split("\n")) + "</body></html>")
        subprocess.run(["textutil", "-convert", "docx", html, "-output", path], check=True, capture_output=True)
        os.remove(html)
    elif kind == "pptx":
        from pptx import Presentation
        p = Presentation()
        for line in body:
            s = p.slides.add_slide(p.slide_layouts[1])
            s.shapes.title.text = line.split(":")[0]
            s.placeholders[1].text = line
        p.save(path)
    elif kind == "xlsx":
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "예산"
        for row in body:
            ws.append(list(row))
        wb.save(path)
    elif kind == "hwpx":
        ns = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'
        paras = "".join(f"<hp:p><hp:run><hp:t>{line}</hp:t></hp:run></hp:p>" for line in body.split("\n"))
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("mimetype", "application/hwp+zip")
            z.writestr("Contents/section0.xml", f'<?xml version="1.0" encoding="UTF-8"?><hs:sec xmlns:hs="x" {ns}>{paras}</hs:sec>')
    else:
        subprocess.run([mkdoc, kind, path, body], check=True, capture_output=True)


def timed(fn, *a, **k):
    t = time.perf_counter()
    r = fn(*a, **k)
    return r, time.perf_counter() - t


def ranked_ids(html: str) -> list[int]:
    seen, out = set(), []
    for m in re.finditer(r'data-item="(\d+)"', html):
        i = int(m.group(1))
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def wait_idle(store, limit: float) -> float:
    t = time.time()
    while store.counts()["working"] and time.time() - t < limit:
        time.sleep(0.3)
    return time.time() - t


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--chars", type=int, default=3000)
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()

    tmp = os.path.realpath(tempfile.mkdtemp(prefix="sc-regress-"))
    real = os.path.realpath(default_dir())
    assert not tmp.startswith(real + os.sep), "실제 데이터 폴더 안에서는 재지 않음"
    data, inbox, work = (os.path.join(tmp, d) for d in ("data", "inbox", "work"))
    os.makedirs(work)
    out, R = {}, []

    def report(key, crit, value, ok, note=""):
        out[key] = dict(value=value, ok=ok, note=note)
        R.append((key, crit, value, "✅" if ok else ("⚠️" if ok is None else "❌"), note))
        print(f"{'✅' if ok else ('⚠️' if ok is None else '❌')} {key}: {value}  ({crit}) {note}", flush=True)

    mkdoc = os.path.join(work, "sc-mkdoc")
    subprocess.run(["swiftc", "-O", os.path.join(ROOT, "tools", "regression_docs.swift"), "-o", mkdoc], check=True, capture_output=True)

    from fastapi.testclient import TestClient
    from starcompass.adapters.rule_enricher import RuleEnricher
    from starcompass.web.app import create_app
    app = create_app(data, enricher=RuleEnricher(), background=True, quiet=True, inbox_dir=inbox)
    store, ingest = app.state.store, app.state.ingest

    # 0) 가짜 자료 채우기(앱이 켜지기 전, 저장 경로 그대로)
    rng = random.Random(20261203)
    t = time.time()
    for i in range(a.n):
        ingest.save_text(filler(rng, i, a.chars), as_note=True)
    print(f"가짜 자료 {a.n}개(본문 {a.chars}자) 넣음 {time.time() - t:.0f}초", flush=True)

    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        idle = wait_idle(store, 900)
        print(f"정리 끝날 때까지 {idle:.0f}초 · 남은 것 {store.counts()['working']}", flush=True)

        # 1) 저장 → 카드(PRD: 1초 안)
        ts = []
        for k in range(10):
            memo = f"회귀 시험 메모 {k} {time.time():.0f}"
            t = time.perf_counter()
            r = c.post("/api/text", data={"text": memo})
            html = c.get("/f/recent").text
            ts.append(time.perf_counter() - t)
            assert r.status_code == 200 and f'data-item="{r.json()["id"]}"' in html, (r.status_code, memo)
        report("save_to_card", "1초 안", f"중간 {statistics.median(ts):.3f}초 · 최대 {max(ts):.3f}초", max(ts) < 1.0)

        # 2) 처음 보는 형식(거절 없이 저장, 원본 그대로)
        blob = os.urandom(4096)
        r = c.post("/api/files", files=[("files", ("측정값.qzx", blob, "application/octet-stream"))])
        iid = (r.json().get("ids") or [None])[0] if r.status_code == 200 else None
        orig = c.get(f"/items/{iid}/original") if iid else None
        same = bool(orig is not None and orig.status_code == 200 and orig.content == blob)
        report("unknown_format", "거절 없이 저장", f"HTTP {r.status_code} · 원본 같음 {same}", r.status_code == 200 and same)

        # 3) 형식별 문서 → 내용으로 찾기(PRD: 상위 5개 안)
        ids = {}
        for name, kind, body, _q in DOCS:
            p = os.path.join(work, name)
            make_doc(kind, p, body, mkdoc)
            with open(p, "rb") as f:
                r = c.post("/api/files", files=[("files", (name, f.read(), "application/octet-stream"))])
            ids[name] = r.json()["ids"][0]
        t = time.time()
        wait_idle(store, 600)
        print(f"문서 {len(DOCS)}개 글 꺼내기·정리 {time.time() - t:.0f}초", flush=True)
        ranks = {}
        for name, kind, _b, q in DOCS:
            it = store.get(ids[name]) or {}
            order = ranked_ids(c.get("/f/search", params={"q": q}).text)
            rank = order.index(ids[name]) + 1 if ids[name] in order else None
            ranks[name] = rank
            report(f"content_search:{kind}", "상위 5개", f"'{q}' → {rank or '없음'}위 · 글 {len(it.get('text') or '')}자 · {it.get('extract_method')}",
                   bool(rank and rank <= 5))

        # 4) 자료 N개에서 단어 검색(PRD: 1초 안, NFR-1: 0.5초 안)·카드 열기(1초 안)·지도 데이터
        for q in ("예산", "보고서 마감", "프로젝트", "회식비", "고양이 사료 고르기"):
            ts = [timed(c.get, "/f/search", params={"q": q})[1] for _ in range(5)]
            report(f"word_search:{q}", "1초(NFR 0.5초)", f"중간 {statistics.median(ts):.3f}초 · 최대 {max(ts):.3f}초",
                   True if max(ts) < 0.5 else (None if max(ts) < 1.0 else False))
        all_ids = [it["id"] for it in store.list(limit=100000, light=True)]
        ts = [timed(c.get, f"/f/item/{i}")[1] for i in random.Random(7).sample(all_ids, 30)]
        report("card_open", "1초 안", f"자료 {len(all_ids)}개 중 30개: 중간 {statistics.median(ts):.3f}초 · 최대 {max(ts):.3f}초", max(ts) < 1.0)
        r, dt = timed(c.get, "/api/graph")
        report("graph_data", "참고(지도 첫 그리기 전)", f"{dt:.3f}초 · {len(r.content) // 1024}KB", True)

        # 5) 받은 폴더(PRD: 5초 안) — 3초마다 훑고, 크기가 두 번 연속 같을 때 넣음
        trials = []
        for k, (name, kind, body) in enumerate([("메모1.txt", "txt", "받은 폴더 시험 첫째"), ("메모2.txt", "txt", "받은 폴더 시험 둘째"),
                                                ("링크.md", "txt", "읽을거리 https://example.com/a"), ("공지2.pdf", "textpdf", "받은 폴더 PDF 시험")]):
            time.sleep(random.Random(k).uniform(0, 3))   # 훑는 주기와 엇갈리게
            p = os.path.join(inbox, name)
            before = store.counts()["total"]
            t = time.time()
            if kind == "txt":
                with open(p, "w", encoding="utf-8") as f:
                    f.write(body)
            else:
                make_doc(kind, p + ".tmp", body, mkdoc)
                os.replace(p + ".tmp", p)
            while store.counts()["total"] == before and time.time() - t < 30:
                time.sleep(0.05)
            trials.append(time.time() - t)
        report("inbox", "5초 안", " · ".join(f"{x:.1f}" for x in trials) + "초", max(trials) < 5.0)

    # 6) 백업 → 암호 이미지 → 빈 폴더에 되살리기(PRD: 자료 수·원문 그대로)
    from starcompass import backup
    from starcompass.store import Store
    pw = "regress-" + os.urandom(6).hex()
    t = time.time()
    lb = backup.local_backup(data)
    ob = backup.offsite_backup(lb["path"], pw, offsite_dir=os.path.join(tmp, "offsite"))
    dmg = next(os.path.join(tmp, "offsite", f) for f in os.listdir(os.path.join(tmp, "offsite")) if f.endswith(".dmg"))
    rs = backup.restore(dmg, os.path.join(tmp, "restored"), pw)
    a_store, b_store = store, Store(os.path.join(tmp, "restored", "starcompass.db"))
    sample = random.Random(3).sample(all_ids, 50)
    same = all((a_store.get(i) or {}).get("text") == (b_store.get(i) or {}).get("text") for i in sample)
    try:
        backup.restore(dmg, os.path.join(tmp, "restored-bad"), "틀린 암호")
        wrong = "열림(문제)"
    except RuntimeError:
        wrong = "거절"
    report("backup_restore", "자료 수·원문 그대로", f"자료 {lb['items']} → {rs['items']} · 원문 50개 같음 {same} · 파일 {lb['files']} → {rs['files']} · "
           f"검사 {rs['ok']} · 틀린 암호 {wrong} · {time.time() - t:.0f}초", lb["items"] == rs["items"] and same and rs["ok"] and wrong == "거절")
    del ob

    print(json.dumps(out, ensure_ascii=False))
    if a.keep:
        print("임시 폴더:", tmp)
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0 if all(v["ok"] is not False for v in out.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
