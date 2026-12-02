"""형식별 실제 파일 시험(PLAN D24, PRD §10): 글 꺼내기 결과만(내용은 안 보임·안 보냄).

실행: .venv/bin/python tools/format_check.py 파일1 파일2 …
결과: 파일 이름 · 형식 · 방법 · 글자 수 · 한글 글자 수 · 부분 수(쪽·슬라이드·시트) · 걸린 초 · 안내
iCloud에만 있는 파일(맥에 안 내려온 것)은 내려받지 않고 건너뜀.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from starcompass.adapters.extractors import BasicExtractor  # noqa: E402
from starcompass.adapters.isolated import IsolatedExtractor  # noqa: E402
from starcompass.adapters.vision_ocr import VisionOCR  # noqa: E402

bin_dir = os.path.expanduser(os.environ.get("STARCOMPASS_DATA_DIR", "~/StarcompassData") + "/bin")
ex = IsolatedExtractor(BasicExtractor(VisionOCR(bin_dir)), bin_dir)
ok = 0
for p in sys.argv[1:]:
    name = os.path.basename(p)
    if os.stat(p).st_flags & 0x40000000:
        print(f"{name}\t건너뜀(iCloud에만 있음)")
        continue
    t = time.time()
    r = ex.extract_file(p, name)
    good = r.method not in ("failed", "none") and len(r.text.replace("\f", "").strip()) > 0
    ok += good
    print(f"{'✓' if good else '✗'} {name}\t{os.path.splitext(name)[1]}\t{r.method}\t{len(r.text)}자\t한글 {sum('가' <= c <= '힣' for c in r.text)}"
          f"\t부분 {len(r.locs) or 1}\t{time.time() - t:.1f}초\t{r.note}")
print(f"성공 {ok}/{len(sys.argv) - 1}")
