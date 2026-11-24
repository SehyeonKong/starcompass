"""예시 자료 넣기: 검색 시험용 예시 50개 + 메모·파일 몇 개. 분류는 흉내 분류기가 직접 함."""
from __future__ import annotations

import json
import os
import random
import struct
import zlib

from .config import ROOT

MEMOS = [
    ("합주 셋리스트 11/30", "1. 신곡 데모 2. 커버 두 곡 3. 앵콜\n리허설 7시, 공연 9시. 베이스 앰프 확인"),
    ("믹싱 체인 메모", "보컬: 컴프레서 → EQ → 디에서. 리버브는 센드로, 플러그인 프리셋 저장해 두기"),
    ("새 곡 가사 아이디어", "후렴: 별을 세다 잠든 밤. 멜로디는 데모 2번이 좋음, 코드 진행 Am-F-C-G"),
    ("로직 프로젝트 정리 규칙", "곡 이름_날짜_버전. 데모는 bounce 폴더, 편곡 바뀌면 버전 올리기"),
    ("11월 2주 기획 회의록", "결정 사항: 부스 패널 다시 그리기, 액션 아이템은 금요일까지. 다음 회의 화요일"),
    ("분기 회고", "잘한 것: 일정 지킴. 아쉬운 것: 회의가 길어짐. 회고는 30분 안에"),
    ("공모전 발표 준비", "슬라이드 12장, 발표 5분. 첫 장에 문제 정의, 시연 영상 30초"),
    ("견적서 메모", "견적서 v2 보냄. 세금계산서는 다음 달 초 발행"),
    ("OpenCV calcHist 주의", "OpenCV 5에서 calcHist는 1차원만. 히스토그램 정규화 따로 해야 함"),
    ("소켓 과제 정리", "TCP 에코 서버, UDP 브로드캐스트. 네트워크 프로그래밍 과제 마감 12/3"),
    ("프롬프트 잘 쓰는 법", "생성형 AI에 역할·예시·형식을 주면 결과가 안정됨. 프롬프트는 짧게 시작"),
    ("FastAPI 백그라운드 작업", "BackgroundTasks는 응답 뒤에 돌지만 같은 프로세스. 오래 걸리면 큐로 빼기. 서버 재시작 시 사라짐"),
    ("Riverpod 상태 관리 메모", "Flutter에서 provider 대신 riverpod. 위젯 테스트에서 override 쉬움"),
    ("연말정산 준비물", "의료비 영수증, 기부금, 월세 납입 증명. 돈 관련 서류는 한 폴더에"),
    ("주말 장보기", "계란, 두부, 양파, 닭가슴살. 다음 주 식단 메뉴 미리 정하기"),
    ("러닝 기록", "5km 31분. 다음 주 목표 10km 코스, 운동 끝나고 스트레칭"),
]
FILES = [
    ("부스 운영 회의록.md", "# 부스 운영 회의\n\n- 결정 사항: 시연 순서 고정\n- 회의 다음 일정: 금요일\n"),
    ("전세 계약 체크리스트.txt", "전세 계약 전에 등기부등본, 확정일자, 전입신고 확인. 부동산에서 특약 문구 받기"),
    ("도커 정리.md", "# 도커 컴포즈로 개발 환경\n\ndocker compose up -d, 볼륨은 이름 붙여서. 자동화 스크립트는 make로"),
    ("곡 작업 일지.txt", "데모 3번 편곡 바꿈. 가사 2절 수정, 멜로디 후렴 반 키 올림"),
]
PHOTOS = ["합주 리허설 사진.png", "전세 계약서 스캔.png", "젠틀몬스터 매장 사진.png"]


def _png(w=8, h=8, rgb=(40, 60, 90)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def seed(ingest, now: float) -> int:
    rnd = random.Random(20261125)
    fx = json.load(open(os.path.join(ROOT, "tools", "fixtures", "brand_search.json"), encoding="utf-8"))
    n = 0

    def back(iid):
        ingest.store.backdate(iid, now - (rnd.random() ** 1.6) * 420 * 86400)

    for i, line in enumerate(fx["items"]):
        title, _, rest = line.partition(":")
        back(ingest.add_prefetched(f"https://example.com/saved/{i}", title.strip(), line.strip()))
        n += 1
    for title, body in MEMOS:
        back(ingest.add_text(title + "\n" + body, as_note=True, channel="seed"))
        n += 1
    for name, body in FILES:
        back(ingest.add_file(name, body.encode(), channel="seed"))
        n += 1
    for name in PHOTOS:
        back(ingest.add_file(name, _png(rgb=(rnd.randrange(30, 200), rnd.randrange(30, 200), rnd.randrange(30, 200))), channel="seed"))
        n += 1
    return n
