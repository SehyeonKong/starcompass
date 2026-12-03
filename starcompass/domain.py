"""도메인 값과 기본 카테고리. 바깥 기술(SQLite·HTTP)을 모른다."""
from __future__ import annotations

from dataclasses import dataclass, field

# 자료 종류(SRS items.kind) → 3D 화면 모양(web·doc·memo·photo·song)
KIND_LINK, KIND_NOTE, KIND_FILE = "link", "note", "file"
KIND_DOC = "doc"            # 스타컴퍼스에서 직접 쓴 문서(마크다운, 고칠 수 있음)
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic"}

# 단계 상태(SRS: extract_state·ai_state·index_state)
PENDING, DONE, FAILED, SKIPPED = "pending", "done", "failed", "skipped"


@dataclass(frozen=True)
class SubSeed:
    name: str
    keywords: tuple[str, ...]


@dataclass(frozen=True)
class CategorySeed:
    key: str
    name: str
    subs: tuple[SubSeed, ...]


# 기본 6개 대분류(PRD §6.8) + 소분류. keywords는 흉내 분류기가 쓰는 낱말(실제 서비스에선 Claude가 판단)
DEFAULT_TREE: tuple[CategorySeed, ...] = (
    CategorySeed("work", "업무", (
        SubSeed("브랜드 사례", ("브랜드", "브랜딩", "리브랜딩", "캠페인", "광고", "마케팅", "슬로건", "로고", "팬덤", "세계관",
                             "네이밍", "커머스", "충성 고객", "플래그십", "D2C", "기업 이미지", "정체성", "신뢰")),
        SubSeed("회의록", ("회의", "회의록", "결정 사항", "안건", "회고", "액션 아이템")),
        SubSeed("계약·서류", ("계약서", "용역", "서류", "증명서", "영수증", "견적서", "세금계산서", "보험", "증권")),
        SubSeed("발표 자료", ("발표", "슬라이드", "프레젠테이션", "무대", "언팩", "피치")),
    )),
    CategorySeed("dev", "개발", (
        SubSeed("도구·자동화", ("git", "rebase", "merge", "zsh", "도커", "docker", "컴포즈", "launchd", "brew", "tmux",
                             "리눅스", "명령어", "쿠버네티스", "kubernetes", "자동화", "노션", "figma", "오토레이아웃")),
        SubSeed("Flutter", ("flutter", "riverpod", "위젯", "안드로이드", "ios", "모바일 앱", "ble")),
        SubSeed("서버·DB", ("fastapi", "sqlite", "wal", "db", "서버", "데이터베이스", "api", "동시성", "mqtt", "비동기",
                          "asyncio", "파이썬", "python", "백엔드")),
        SubSeed("AI", ("머신러닝", "딥러닝", "llm", "claude", "추천 알고리즘", "과적합", "정규화", "신경망", "모델 학습")),
        SubSeed("코드 조각", ("react", "타입스크립트", "typescript", "제네릭", "코드 조각", "정규식", "javascript", "자바스크립트",
                          "상태 관리", "zustand", "redux")),
    )),
    CategorySeed("music", "음악", (
        SubSeed("곡 작업", ("작곡", "가사", "데모", "멜로디", "코드 진행", "로직", "logic", "편곡", "신곡")),
        SubSeed("합주·공연", ("합주", "공연", "셋리스트", "리허설", "밴드", "버스킹")),
        SubSeed("믹싱·장비", ("믹싱", "마스터링", "이펙터", "오디오 인터페이스", "플러그인", "컴프레서", "eq", "리버브")),
    )),
    CategorySeed("study", "공부", (
        SubSeed("컴퓨터비전", ("opencv", "컴퓨터비전", "히스토그램", "영상처리", "calchist", "이미지 처리")),
        SubSeed("네트워크 프로그래밍", ("소켓", "tcp", "udp", "네트워크 프로그래밍", "패킷")),
        SubSeed("생성형 AI", ("생성형", "프롬프트", "디퓨전", "gpt", "생성 모델")),
        SubSeed("영어·자격증", ("영어", "회화", "쉐도잉", "토익", "자격증", "시험", "글쓰기", "문장")),
    )),
    CategorySeed("life", "생활", (
        SubSeed("집·계약", ("전세", "월세", "부동산", "이사", "자취", "옷장", "미니멀", "가구", "정리법", "청소")),
        SubSeed("요리·장보기", ("요리", "레시피", "식단", "맛집", "핸드드립", "홈카페", "메뉴", "장보기", "냉장고")),
        SubSeed("여행·건강", ("여행", "코스", "드라이브", "캠핑", "러닝", "다이어트", "명상", "수면", "건강", "운동")),
        SubSeed("돈", ("주식", "etf", "투자", "가계부", "수수료", "저축", "적금", "연말정산")),
    )),
    CategorySeed("etc", "기타", (
        SubSeed("모음", ()),
    )),
)
FALLBACK = ("기타", "모음")


@dataclass
class Enrichment:
    """분류·요약 결과(SRS enrichments). 뒤쪽 칸은 Claude 정리(M1)에서 채움, 흉내 분류기는 비워 둠."""
    category: str
    sub: str
    confidence: float
    summary: str
    tags: list[str] = field(default_factory=list)
    model: str = "rule-v1"
    summary_long: str = ""
    search_phrases: list[str] = field(default_factory=list)   # 찾을 말(FR-P12)
    item_type: str = ""
    lang: str = ""
    stale: str | None = None                                  # 오래될 수 있는 이유(FR-U6)
    has_code: bool = False
    alternatives: list[tuple[str, str]] = field(default_factory=list)   # 다음 후보 분류(FR-K5)
    new_sub: str | None = None                                # 새 소분류 제안(FR-K4)
    review: str | None = None                                 # 확인 필요 이유(확신 낮음·목록에 없는 대분류 …)
    dates: list[dict] = field(default_factory=list)           # 날짜 후보(FR-P14)
    input_chars: int = 0                                      # Claude에 보낸 글자 수


@dataclass
class Extracted:
    """꺼낸 글(SRS contents의 일부). 쪽·슬라이드·시트가 있는 문서는 text를 \f로 나누고 locs에 그 이름('3쪽'·'슬라이드 5')."""
    title: str
    text: str
    method: str
    note: str = ""
    locs: list[str] = field(default_factory=list)


def type_code(kind: str, file_name: str | None) -> str:
    """3D 화면의 점 모양."""
    if kind == KIND_LINK:
        return "web"
    if kind == KIND_NOTE:
        return "memo"
    if kind == KIND_DOC:
        return "doc"
    if kind == "linked":          # 연결한 음악 작업 파일(고리 있는 점)
        return "song"
    if file_name and any(file_name.lower().endswith(e) for e in IMAGE_EXTS):
        return "photo"
    return "doc"
