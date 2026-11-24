# 3D 구조 화면 시안 (프로토타입)

PRD §7.2 · SRS §6.17의 3D 구조 화면 시안. 실제 앱 코드가 아니라 방향을 고르기 위한 시안이다.

- 시안 캔버스(비공개): https://claude.ai/artifact/Kd5KyZZnN2tABJWUKExzCV
- `Final.dc.html`: **최종** — 별·태양계 두 모양을 머리줄에서 골라 쓰고 화려하게 켜고 끄기
- `sc-engine.js`: three.js r147 엔진. 시안 A 궤도·B 지층·C 천구·D 빛나는 궤도·E 성운·F 은하·A-1 별·A-2 궤도 맞춤(태양계)
- `sc-data.js`: 예시 자료 99개
- `*.dc.html`: 캔버스 화판(캔버스 쪽 `support.js`가 있어야 열림)
- 빛 번짐은 직접 만든 셰이더(13탭 내려받기 + 텐트 올리기). three.js UnrealBloomPass는 번짐을 1σ에서 잘라 네모 상자가 생겨서 안 씀

## 화면 찍어 보기 (크롬 없이, 맥 WebKit)

```sh
cd prototypes/3d/shot
swiftc -O shot.swift -o shot            # 한 번만
./shot "$PWD/shot.html" "v=solarGlow&shots=40" /tmp/sc 60          # /tmp/sc_f40.png
./shot "$PWD/shot.html" "v=solarGlow&shots=70&acts=focus:1@5" /tmp/sc 60   # 대분류 1에 다가가서
```

쿼리: `v`(variant) · `d`(예시만/500/2000) · `q`(높음/보통/절전) · `bloom` · `shots`(찍을 프레임) · `acts`(`focus:번호@프레임`, `time@프레임`, `search:말@프레임`) · `zoom`(가운데 확대) · `speed`. 화면 밖 창에서 그려서 화면에 안 보인다.
