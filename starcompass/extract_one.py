"""글 꺼내기를 따로 떨어진 프로세스에서 한 번(SRS §6.16 격리): 이상한 파일이 서버를 멈추거나 메모리를 다 먹지 않게.
부르는 쪽(adapters/isolated.py)이 시간 제한을 걸고, 여기서는 메모리 상한을 걸고 결과를 JSON 한 줄로 내보냄."""
from __future__ import annotations

import json
import sys


def main() -> None:
    path, name, bin_dir = sys.argv[1], sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else "")
    try:
        import resource
        lim = 2 * 1024 ** 3                      # 2GB(맥은 RLIMIT_AS를 잘 안 지키므로 DATA도)
        for r in (resource.RLIMIT_AS, resource.RLIMIT_DATA):
            try:
                resource.setrlimit(r, (lim, lim))
            except (ValueError, OSError):
                pass
    except ImportError:
        pass
    from .adapters.extractors import BasicExtractor
    ocr = None
    if bin_dir:
        from .adapters.vision_ocr import VisionOCR
        ocr = VisionOCR(bin_dir)
    ex = BasicExtractor(ocr).extract_file(path, name)
    sys.stdout.write(json.dumps(dict(title=ex.title, text=ex.text, method=ex.method, note=ex.note, locs=ex.locs), ensure_ascii=False))


if __name__ == "__main__":
    main()
