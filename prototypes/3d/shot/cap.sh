#!/bin/bash
# 앱 화면을 실제 자료 모양으로 찍기(이 맥엔 크롬 없음 → WKWebView 화면 밖 캡처, WebGL 지도까지 찍힘). 12/08
# cap.sh <url> <출력.png> [첫 화면 비행 진행 0~1, 1 = 도착 화면] [대기초=8] [w=1600] [h=1000] [찍기 전 JS(함수 본문)]
# pageshot은 처음 쓸 때 임시 폴더에 알아서 빌드함(바이너리는 저장소에 두지 않음).
# env: PAGESHOT = pageshot 경로(기본 $TMPDIR/sc-pageshot), GRAPH = 지도 자료 JSON(없으면 실서버 /api/graph를 받아 씀 — 읽기만)
D=$(cd "$(dirname "$0")" && pwd)
P=${PAGESHOT:-${TMPDIR:-/tmp}/sc-pageshot}
[ -x "$P" ] || xcrun swiftc -O "$D/pageshot.swift" -o "$P" || exit 1
if [ -n "$GRAPH" ]; then G=$GRAPH; else
  G=$(mktemp -t scgraph) && trap 'rm -f "$G"' EXIT
  curl -sf -m 10 http://127.0.0.1:8765/api/graph -o "$G" || echo null > "$G"
fi
B=$(sed -e "s/__AT__/${3:-1}/" "$D/pageboot.tpl.js" | /usr/bin/python3 -c "import sys;t=sys.stdin.read();print(t.replace('__GRAPH__', open(sys.argv[1]).read()))" "$G")
PAGESHOT_BOOT="$B" "$P" "$1" "$2" "${5:-1600}" "${6:-1000}" "${4:-8}" "${7:-}"
