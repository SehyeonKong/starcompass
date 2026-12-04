/* 스타컴퍼스 3D 구조 시안 엔진 (three.js r147, 빌드 없음)
   variant: orbit(A 궤도) | strata(B 지층) | sphere(C 천구)
            glowOrbit(D 빛나는 궤도) | nebula(E 성운) | galaxy(F 은하)
            stars·starsGlow(A-1 별) | solar·solarGlow(A-2 궤도 맞춤)
   빛 번짐: 13탭 내려받기 + 텐트 올리기 (UnrealBloomPass는 번짐을 1σ에서 잘라 네모 상자가 생겨서 안 씀)
   window.StarcompassScene.mount(canvas, stage, opts) -> controller */
(function () {
  'use strict';
  var T = window.THREE;
  var ACCENT = '#F2C46D';
  var TINTS = ['#A9BEDF', '#A7CFC6', '#D9B8C4', '#CFC6A2', '#BCB4DC', '#A3ADBD', '#B9D3A6', '#D8C2A6', '#9FC4D6', '#D3B2A0', '#C2CC9A', '#B0B8CF'];   // 사용자가 대분류를 더 만들면 7번째부터
  /* 화려한 시안 색: 허블·JWST 사진처럼 금·청록·구리·하늘·호박·회보라 (보라·분홍 위주 금지) */
  var COSMIC = ['#E8B867', '#5FC9C4', '#D98A78', '#86AEEA', '#E89B52', '#ABA6C8', '#8FCB8A', '#D8BE8C', '#6FB0D0', '#E0896B', '#B9C96A', '#9DB3D9'];
  var NEUTRAL = '#B6C0D0';
  var LINE = 0xA0BEFF;
  var TEXT1 = '#E6ECF5', TEXT2 = '#93A0B8';
  var TYPE_CODE = { web: 0, doc: 1, memo: 2, photo: 3, song: 4 };
  var TYPE_LABEL = ['웹 자료', '문서', '메모', '사진', '곡 카드'];
  var TYPE_SIZE = [1.0, 0.95, 0.72, 1.05, 1.45];
  var DAY = 86400000;
  var FONT_SANS = '"IBM Plex Sans KR", "Apple SD Gothic Neo", sans-serif';
  var FONT_MONO = '"IBM Plex Mono", ui-monospace, monospace';

  var VARIANTS = {
    orbit: { layout: 'orbit', look: 'calm', dist: 138, pitch: 0.32, yaw: 0.4, minDist: 30, maxDist: 260, focusDist: 40, tilt: 0 },
    strata: { layout: 'strata', look: 'calm', dist: 128, pitch: 0.52, yaw: -0.55, minDist: 30, maxDist: 240, focusDist: 46, tilt: 0 },
    sphere: { layout: 'sphere', look: 'calm', dist: 122, pitch: 0.22, yaw: 0.0, minDist: 30, maxDist: 240, focusDist: 52, tilt: 0.36 },
    glowOrbit: { layout: 'orbit', look: 'glow', dist: 142, pitch: 0.3, yaw: 0.4, minDist: 30, maxDist: 260, focusDist: 40, tilt: 0 },
    nebula: { layout: 'nebula', look: 'glow', dist: 150, pitch: 0.24, yaw: 0.3, minDist: 30, maxDist: 280, focusDist: 44, tilt: 0 },
    galaxy: { layout: 'galaxy', look: 'glow', dist: 150, pitch: 0.62, yaw: 0, minDist: 30, maxDist: 300, focusDist: 46, tilt: 0 },
    stars: { layout: 'stars', look: 'calm', dist: 140, pitch: 0.3, yaw: 0.4, minDist: 22, maxDist: 260, focusDist: 34, tilt: 0 },
    starsGlow: { layout: 'stars', look: 'glow', dist: 140, pitch: 0.3, yaw: 0.4, minDist: 22, maxDist: 260, focusDist: 34, tilt: 0 },
    solar: { layout: 'solar', look: 'calm', dist: 190, pitch: 0.36, yaw: 0.5, minDist: 16, maxDist: 360, focusDist: 26, tilt: 0 },
    solarGlow: { layout: 'solar', look: 'glow', dist: 190, pitch: 0.36, yaw: 0.5, minDist: 16, maxDist: 360, focusDist: 26, tilt: 0 }
  };
  var QUALITY = {
    '높음': { pr: 2, qp: 1, msaa: 4, lv: 6 },
    '보통': { pr: 1.5, qp: 0.8, msaa: 4, lv: 6 },
    '절전': { pr: 1, qp: 0.5, msaa: 0, lv: 5 }
  };

  function rng(seed) {
    var s = (seed >>> 0) || 1;
    return function () { s ^= s << 13; s >>>= 0; s ^= s >>> 17; s ^= s << 5; s >>>= 0; return s / 4294967296; };
  }
  function gauss(r) { var u = 1 - r(), v = r(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); }
  function ball(r, radius) {
    var v = new T.Vector3(gauss(r), gauss(r), gauss(r));
    if (v.lengthSq() < 1e-6) v.set(1, 0, 0);
    return v.normalize().multiplyScalar(radius * Math.cbrt(r()));
  }
  function clamp(x, a, b) { return Math.max(a, Math.min(b, x)); }
  function easeOut(t) { return 1 - Math.pow(1 - t, 3); }
  function easeInOut(t) { return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; }
  function easeGlide(t) { return (1 - Math.cos(Math.PI * t)) / 2; }   // 카메라: 살며시 출발해 살며시 멈춤(12/02 '더 천천히, 우아하게')
  function wrapAngle(a) { while (a > Math.PI) a -= 2 * Math.PI; while (a < -Math.PI) a += 2 * Math.PI; return a; }
  function norm(s) { return String(s || '').toLowerCase().replace(/\s+/g, ''); }
  function lin(hex) { return new T.Color(hex).convertSRGBToLinear(); }
  function hstr(str) { var h = 2166136261; str = String(str); for (var i = 0; i < str.length; i++) h = Math.imul(h ^ str.charCodeAt(i), 16777619); return h >>> 0; }

  /* ---------- 자료 모델 ---------- */
  function buildModel(data, density) {
    var r = rng(20261124);
    var today = Date.parse(data.today + 'T00:00:00Z');
    var cats = [], items = [], subs = [];
    data.categories.forEach(function (c, ci) {
      var cat = { idx: ci, id: c.id, name: c.name, color: c.color != null ? c.color : ci, user: !!c.user, subs: [], items: [] };
      cats.push(cat);
      c.subs.forEach(function (s) {
        var sub = { idx: cat.subs.length, gid: subs.length, name: s.name, cat: ci, tags: s.tags || [], items: [], ref: s.id != null ? s.id : null };
        cat.subs.push(sub); subs.push(sub);
        s.items.forEach(function (it) {
          var item = { id: items.length, title: it[0], type: TYPE_CODE[it[1]] || 0, cat: ci, sub: sub.gid,
            days: it[2] != null ? it[2] : Math.floor(r() * 540), synthetic: false, ref: it[3] != null ? it[3] : null };
          items.push(item); sub.items.push(item.id); cat.items.push(item.id);
        });
      });
    });
    var real = items.length;
    var target = density === '2000' ? 2000 : density === '500' ? 500 : real;
    var k = 0;
    while (items.length < target) {
      var sub = subs[Math.floor(r() * subs.length)];
      var proto = items[sub.items[Math.floor(r() * sub.items.length)]];
      var type = r() < 0.7 ? proto.type : Math.floor(r() * 4);
      var it2 = { id: items.length, title: '예시 자료 ' + (++k), type: type, cat: sub.cat, sub: sub.gid,
        days: Math.floor(Math.pow(r(), 1.5) * 720), synthetic: true };
      items.push(it2); sub.items.push(it2.id); cats[sub.cat].items.push(it2.id);
    }
    var maxDays = 1;
    items.forEach(function (it) { maxDays = Math.max(maxDays, it.days); });
    items.forEach(function (it) {
      it.recency = 1 - it.days / maxDays;
      var d = new Date(today - it.days * DAY);
      it.dateStr = d.getUTCFullYear() + '.' + String(d.getUTCMonth() + 1).padStart(2, '0') + '.' + String(d.getUTCDate()).padStart(2, '0');
      var ri = it.ref != null ? rng(hstr('p' + it.ref)) : r;   // 실제 자료는 자기 번호로(다시 그려도 반짝임이 그대로)
      it.phase = ri();
      it.mag = 0.78 + 0.22 * ri();
      it.whiten = ri() * 0.22;
    });
    items.forEach(function (it) {
      var pool = subs[it.sub].items, rel = [];
      if (data.live) { it.related = rel; return; }   // 실제 앱: 진짜 관련 자료가 없으니 점선을 안 그림(아래는 시안용 흉내)
      for (var g = 0; g < 6 && rel.length < 2 && pool.length > 1; g++) {
        var cand = pool[Math.floor(r() * pool.length)];
        if (cand !== it.id && rel.indexOf(cand) < 0) rel.push(cand);
      }
      if (r() < 0.25) {
        var other = items[Math.floor(r() * real)];
        if (other.cat !== it.cat && rel.indexOf(other.id) < 0) rel.push(other.id);
      }
      it.related = rel;
    });
    var byTitle = {};
    items.forEach(function (it) { if (!it.synthetic) byTitle[it.title] = it.id; });
    var bundles = [];
    (data.bundles || []).forEach(function (b) {
      var a = byTitle[b[0]];
      if (a == null) return;
      b[1].forEach(function (t) { if (byTitle[t] != null) bundles.push([a, byTitle[t]]); });
    });
    return { cats: cats, subs: subs, items: items, bundles: bundles, real: real, maxDays: maxDays };
  }

  /* ---------- 배치 ---------- */
  function layoutOrbit(M, R, RS) {
    var r = rng(7), n = M.cats.length;
    M.cats.forEach(function (c, i) {
      var y = 1 - (i + 0.5) / n * 2, rad = Math.sqrt(1 - y * y), th = i * 2.39996323 + 0.6;
      var u = new T.Vector3(Math.cos(th) * rad, y * 0.72, Math.sin(th) * rad).normalize();
      c.center = u.clone().multiplyScalar(R); c.dir = u;
      var t1 = new T.Vector3(0, 1, 0).cross(u); if (t1.lengthSq() < 1e-4) t1.set(1, 0, 0); t1.normalize();
      var t2 = u.clone().cross(t1).normalize();
      var ns = c.subs.length;
      var c0 = c.center.clone().addScaledVector(u, 1.5);
      c.orbit = ns > 1 ? { c: c0, t1: t1, t2: t2, rs: RS } : null;
      c.subs.forEach(function (s, j) {
        var a = (j / ns) * Math.PI * 2 + i * 0.9, rs = ns === 1 ? 0 : RS;
        s.center = c0.clone().addScaledVector(t1, Math.cos(a) * rs).addScaledVector(t2, Math.sin(a) * rs);
        s.radius = 1.5 + 0.85 * Math.cbrt(s.items.length);
        s.orb = rs > 0 ? { c: c0, t1: t1, t2: t2, rs: rs, a: a, k: 0.85 + 0.4 * r() } : null;
      });
    });
    M.items.forEach(function (it) {
      var s = M.subs[it.sub];
      it.offA = ball(r, s.radius);
      it.posA = s.center.clone().add(it.offA);
      var dir = it.posA.clone().normalize();
      it.posB = dir.multiplyScalar(14 + 50 * it.recency).add(ball(r, 1.2));
    });
  }

  function layoutStrata(M) {
    var r = rng(11), n = M.cats.length, gap = 13, W = 66, D = 42;
    M.geo = { W: W, D: D, gap: gap };
    M.cats.forEach(function (c, i) {
      var y = (n - 1) / 2 * gap - i * gap;
      c.center = new T.Vector3(0, y, 0);
      var ns = c.subs.length;
      c.subs.forEach(function (s, j) {
        s.center = new T.Vector3(-W / 2 + (j + 0.5) * W / ns, y, 0);
        s.spread = W / ns;
      });
    });
    M.items.forEach(function (it) {
      var s = M.subs[it.sub];
      var x = s.center.x + clamp(gauss(r) * s.spread * 0.16, -s.spread * 0.42, s.spread * 0.42);
      var z = clamp(gauss(r) * D * 0.15, -D * 0.45, D * 0.45);
      it.posA = new T.Vector3(x, s.center.y + 0.15, z);
      it.posB = new T.Vector3(x, s.center.y + 0.15, D / 2 - 1.5 - (D - 3) * (1 - it.recency));
    });
  }

  function layoutSphere(M) {
    var r = rng(13), R = 34;
    M.geo = { R: R };
    var total = 0;
    M.cats.forEach(function (c) { c.w = Math.sqrt(c.items.length) + 2; total += c.w; });
    var lon = 0;
    M.cats.forEach(function (c) {
      c.lon0 = lon; c.lonW = c.w / total * Math.PI * 2; lon += c.lonW;
      c.lonC = c.lon0 + c.lonW / 2;
      c.center = sph(R, 0, c.lonC);
      var st = 0;
      c.subs.forEach(function (s) { s.w = Math.sqrt(s.items.length) + 1; st += s.w; });
      var sl = c.lon0;
      c.subs.forEach(function (s) {
        s.lon0 = sl; s.lonW = s.w / st * c.lonW; sl += s.lonW;
        s.lonC = s.lon0 + s.lonW / 2;
        s.center = sph(R, 0, s.lonC);
      });
    });
    M.items.forEach(function (it) {
      var s = M.subs[it.sub];
      var lo = s.lon0 + (0.14 + 0.72 * r()) * s.lonW;
      var la = Math.asin(2 * r() - 1) * 0.78;
      it.posA = sph(R + (r() - 0.5) * 0.6, la, lo);
      it.posB = sph(R * (0.42 + 0.58 * it.recency), la, lo);
    });
  }
  function sph(R, lat, lon) {
    return new T.Vector3(R * Math.cos(lat) * Math.sin(lon), R * Math.sin(lat), R * Math.cos(lat) * Math.cos(lon));
  }

  /* 은하: 대분류 = 나선팔, 소분류 = 팔 위 별 무리, 시간 보기 = 안쪽 오래전 → 바깥 최근 */
  function layoutGalaxy(M) {
    var r = rng(17), nC = M.cats.length, r0 = 7, R1 = 60, k = 1 / Math.tan(17 * Math.PI / 180);
    function armTheta(ci, rr) { return ci * Math.PI * 2 / nC + Math.log(Math.max(rr, 0.5) / r0) * k; }
    function armPoint(ci, rr, dth) { var th = armTheta(ci, rr) + (dth || 0); return new T.Vector3(rr * Math.cos(th), 0, rr * Math.sin(th)); }
    M.geo = { r0: r0, R1: R1, armTheta: armTheta, armPoint: armPoint };
    M.cats.forEach(function (c, i) {
      c.center = armPoint(i, r0 + (R1 - r0) * 0.5);
      var ns = c.subs.length;
      c.subs.forEach(function (s, j) {
        s.r = r0 + 5 + (j + 0.5) / ns * (R1 - r0 - 9);
        s.center = armPoint(i, s.r);
        s.radius = 2.2;
        s.orb = null;
      });
    });
    function onArm(ci, rr, perp, yy) {
      var p = armPoint(ci, rr);
      var tg = armPoint(ci, rr + 0.5).sub(p).normalize();
      return p.addScaledVector(new T.Vector3(-tg.z, 0, tg.x), perp).add(new T.Vector3(0, yy, 0));
    }
    M.items.forEach(function (it) {
      var s = M.subs[it.sub];
      it.posA = onArm(it.cat, s.r + gauss(r) * 2.8, gauss(r) * 1.3, gauss(r) * 0.45);
      it.posB = onArm(it.cat, r0 + 3 + (R1 - r0 - 4) * it.recency, gauss(r) * 1.1, gauss(r) * 0.4);
    });
  }

  /* A-1 별: 대분류 = 큰 별, 소분류 = 곁의 작은 별, 자료 = 그 둘레 별 무리. 모두 제자리 (궤도 없음) */
  function layoutStars(M) {
    var r = rng(23), n = M.cats.length, R = 44;
    M.cats.forEach(function (c, i) {
      var y = 1 - (i + 0.5) / n * 2, rad = Math.sqrt(1 - y * y), th = i * 2.39996323 + 0.6;
      var u = new T.Vector3(Math.cos(th) * rad, y * 0.62, Math.sin(th) * rad).normalize();
      c.center = u.clone().multiplyScalar(R * (0.92 + 0.16 * r())); c.dir = u;
      var ns = c.subs.length, spin = new T.Quaternion().setFromEuler(new T.Euler(r() * 6.28, r() * 6.28, 0));
      c.subs.forEach(function (s, j) {
        var d;
        if (ns === 1) d = u.clone();
        else {
          var yy = 1 - (j + 0.5) / ns * 2, rr = Math.sqrt(1 - yy * yy), tt = j * 2.39996323;
          d = new T.Vector3(Math.cos(tt) * rr, yy * 0.7, Math.sin(tt) * rr).applyQuaternion(spin).normalize();
          if (d.dot(u) < -0.5) d.addScaledVector(u, 0.9).normalize();   // 가운데 쪽으로 파고들지 않게
        }
        s.center = c.center.clone().addScaledVector(d, (ns === 1 ? 5.2 : 7.6 + 2.4 * (j % 2)) + 1.2 * r());
        s.radius = 1.2 + 0.7 * Math.cbrt(s.items.length);
        s.orb = null;
      });
    });
    M.items.forEach(function (it) { starsPlace(M, it, it.ref != null ? rng(hstr('i' + it.ref)) : r); });
  }
  function starsPlace(M, it, r) {   // 자료 하나 자리(자기 번호로 정해서 다른 자료가 늘어도 안 움직임)
    var s = M.subs[it.sub];
    var off = new T.Vector3(gauss(r), gauss(r), gauss(r)).multiplyScalar(s.radius * 0.48);
    if (off.length() > s.radius * 1.25) off.setLength(s.radius * (0.85 + 0.4 * r()));
    it.posA = s.center.clone().add(off);
    var dir = it.posA.clone().normalize();
    it.posB = dir.multiplyScalar(14 + 50 * it.recency).add(ball(r, 1.2));
  }

  /* A-2 궤도 맞춤: 가운데 별 둘레를 행성(대분류)이 한 평면에서 각자 다른 반지름으로 돎.
     위성(소분류)은 행성 적도면에서 각자 다른 반지름으로 돌고, 자료는 그 위성 궤도를 따라 함께 도는 알갱이.
     안쪽일수록 빨리 돎 (케플러를 화면용으로 누그러뜨림: 주기 ∝ 반지름). */
  function layoutSolar(M) {
    var r = rng(29);
    // 행성은 작게 (크면 촌스러움): 해보다 확실히 작고, 자료가 많아도 천천히만 커짐
    M.cats.forEach(function (c) { c.body = 0.8 + 0.5 * Math.log10(c.items.length + 1); });
    // 순서는 분류 순서(+ 팝업 '고치기 → 번째로 옮기기', 12/03) 그대로 고정. 예전엔 자료 수로 매번 다시 정렬해서
    // 자료 하나만 늘어도 행성이 궤도를 바꾸고 고리·모양이 옮겨 다녔음(12/02 사용자 '행성 위치가 조정됨')
    var order = M.cats.slice();
    // 고리는 공부 행성에(12/03 사용자: 순서를 바꿔도 공부에). 공부가 없으면(이름을 바꿨으면) 소행성대 바깥 첫 행성에
    var ringed = order.find(function (c) { return c.name === '공부'; }) || order[Math.min(3, order.length - 1)];
    // 위성 궤도 간격: 8번째까지 0.9, 그 뒤로는 0.6 (12/04 사용자: 행성 사이가 너무 멂 → 위성 많은 행성계를 좁혀 가운데 간격도 줄임)
    function bandOff(j) { return j <= 7 ? j * 0.9 : 6.3 + (j - 7) * 0.6; }
    M.cats.forEach(function (c) {
      var rc = c.id != null ? rng(hstr('c' + c.id)) : r;
      c.ring = c === ringed ? { a: c.body * 1.45, b: c.body * 2.3 } : null;
      var b0 = c.ring ? c.ring.b + 0.85 : c.body + 1.25;
      c.subs.forEach(function (s, j) {
        s.band = b0 + bandOff(j);
        s.spread = Math.min(2.4, 0.25 + 0.11 * Math.sqrt(s.items.length));
        s.ang = j * 2.39996323 + (s.ref != null ? rng(hstr('s' + s.ref))() : r()) * 0.8;
        s.rel = Math.pow(s.band / 4, 1.2);
        s.center = new T.Vector3(); s.orb = null; s.labelLift = 0.9;
      });
      c.sysR = b0 + bandOff(c.subs.length - 1) + 0.45;
      var axis = new T.Vector3(rc() - 0.5, 0, rc() - 0.5).normalize();
      c.q = new T.Quaternion().setFromAxisAngle(axis, 0.1 + 0.24 * rc());
      c.center = new T.Vector3();
    });
    /* 궤도 간격(12/04 사용자: 해~첫째·둘째 행성이 아직 가까움 → 1.8배쯤. 그 뒤 '행성 사이가 너무 멂' → 해~첫째는 두고 사이만 약 20% 줄임)
       해 ~ 첫 행성계 가장자리 SUN_GAP(10 → 14 → 20 → 40). 궤도선 사이는 적어도 MIN_GAP(32 → 25)이고, 이웃 행성계의 위성끼리는 CLEAR(6 → 3)만큼 띄움
       (예전 1.6은 기울어진 위성 원반이 바깥 궤도선에 닿아 보였음 — 지금은 MIN_GAP이 그보다 넉넉). 소행성대 앞뒤도 CLEAR/2 */
    var SUN_GAP = 40, MIN_GAP = 25, CLEAR = 3;
    var R = SUN_GAP, prev = null;
    order.forEach(function (c, k) {
      if (!prev) R += c.sysR;
      else if (k === 3) {   // 가운데쯤에 소행성대 (장식)
        var bIn = prev.orbitR + prev.sysR + CLEAR / 2;
        M.belt = { a: bIn, b: bIn + 4 };
        R = Math.max(M.belt.b + CLEAR / 2 + c.sysR, prev.orbitR + MIN_GAP);
      } else R += Math.max(prev.sysR + c.sysR + CLEAR, MIN_GAP);
      c.orbitR = R; c.ang = k * 2.39996323 + 0.5; c.orbitIdx = k;
      c.ptype = k < 2 ? 1 : k === 3 ? 2 : 0;
      prev = c;
    });
    var Rmax = prev.orbitR;
    M.cats.forEach(function (c) { c.rel = c.orbitR / Rmax; });
    M.geo = { Rmax: Rmax, extent: Rmax + prev.sysR, v: new T.Vector3() };
    M.items.forEach(function (it) { solarItem(M, it, it.ref != null ? rng(hstr('i' + it.ref)) : r); });
    solarPlace(M);
  }
  /* 기본 시점 거리: 바깥 궤도가 화면 가로를 꽉 채우게(12/03 사용자가 보낸 화면 기준 — 기타 궤도 양 끝이 가장자리에 닿고,
     기울인 원반의 앞쪽 아래는 화면 밖으로 잘려도 됨). 그 전엔 원반 전체를 다 넣느라 너무 멀어 행성이 작았고,
     더 전엔 바깥 반지름 × 1.85 고정이라 화면 비율에 따라 들쭉날쭉했음.
     장면은 pitch만큼 숙여 있고 카메라는 정면 거리 d: 원반 위 점 (E cosθ, 0, E sinθ) → 화면 x = E cosθ/(d − E sinθ cos p), y = E sinθ sin p/(…).
     가로는 양옆 0.95까지, 세로는 먼 쪽(위)만 탭에 안 닿게 0.8까지. E = 바깥 궤도 + 그 행성 위성 반쯤. aspect는 시험용 */
  function solarFitDist(E, pitch, aspect) {
    var asp = aspect || Math.max(0.5, (window.innerWidth || 1200) / Math.max(1, window.innerHeight || 800));
    var tv = Math.tan(38 * Math.PI / 360), tx = tv * asp * 0.95, ty = tv * 0.8, cp = Math.cos(pitch), sp = Math.sin(pitch);
    function fits(d) {
      for (var i = 0; i < 96; i++) {
        var th = i / 96 * Math.PI * 2, sn = Math.sin(th), z = d - E * sn * cp;
        if (z <= 0 || Math.abs(E * Math.cos(th)) / z > tx) return false;
        if (sn < 0 && -E * sn * sp / z > ty) return false;   // 먼 쪽(화면 위)만 봄, 앞쪽 아래는 잘려도 됨
      }
      return true;
    }
    var lo = E, hi = E * 8;
    for (var k = 0; k < 28; k++) { var mid = (lo + hi) / 2; if (fits(mid)) hi = mid; else lo = mid; }
    return Math.min(hi, E * 2.4);   // 세로로 긴 폰 화면은 가로를 다 채우면 너무 작아져서 이만큼까지만
  }
  function solarItem(M, it, ri) {   // 자료 하나가 위성 궤도에서 앉을 자리(자기 번호로)
    var s = M.subs[it.sub];
    it.dA = clamp(gauss(ri) * s.spread * 0.5, -s.spread, s.spread);
    it.dR = gauss(ri) * 0.12; it.dY = gauss(ri) * 0.05;
    it.bj1 = gauss(ri) * 1.0; it.bj2 = gauss(ri) * 0.45;
    it.posA = new T.Vector3(); it.posB = new T.Vector3();
  }
  function solarPlace(M) {
    var v = M.geo.v, Rm = M.geo.Rmax;
    M.cats.forEach(function (c) { c.center.set(Math.cos(c.ang) * c.orbitR, 0, Math.sin(c.ang) * c.orbitR); });
    M.subs.forEach(function (s) {
      var c = M.cats[s.cat];
      v.set(Math.cos(s.ang) * s.band, 0, Math.sin(s.ang) * s.band).applyQuaternion(c.q);
      s.center.copy(c.center).add(v);
    });
    M.items.forEach(function (it) {
      var s = M.subs[it.sub], c = M.cats[it.cat], a = s.ang + it.dA, rr = s.band + it.dR;
      v.set(Math.cos(a) * rr, it.dY, Math.sin(a) * rr).applyQuaternion(c.q);
      it.posA.copy(c.center).add(v);
      // 시간 보기: 자기 행성 쪽으로 줄 서고, 바깥일수록 최근
      var ca = Math.cos(c.ang), sa = Math.sin(c.ang), d = 7 + (Rm + 2) * it.recency;
      it.posB.set(ca * d - sa * it.bj1, it.bj2, sa * d + ca * it.bj1);
    });
  }

  /* ---------- 셰이더 ---------- */
  var VS = [
    'attribute float aPhase; attribute float aType; attribute vec3 aColor; attribute float aHL; attribute float aSize; attribute float aVis; attribute float aMag;',
    'uniform float uTime; uniform float uDrift; uniform float uScale; uniform float uAnyHL; uniform vec3 uAccent; uniform float uGlow; uniform float uItemGain; uniform float uItemSize; uniform float uMaxPt;',
    'varying vec3 vColor; varying float vAlpha; varying float vType;',
    'void main(){',
    '  vec3 p = position; float ph = aPhase * 6.2831;',
    '  p += uDrift * vec3(sin(uTime*(0.55+aPhase*0.45)+ph), sin(uTime*(0.5+aPhase*0.4)+ph*1.7), cos(uTime*(0.6+aPhase*0.35)+ph*2.3));',
    '  vec4 mv = modelViewMatrix * vec4(p, 1.0);',
    '  gl_Position = projectionMatrix * mv;',
    '  float h = clamp(aHL, 0.0, 1.0);',
    '  gl_PointSize = max(1.5, aSize * (1.0 + h * 0.55) * uScale / max(0.1, -mv.z)) * mix(1.0, 2.4, uGlow) * mix(uItemSize, 1.0, h);',
    '  gl_PointSize = min(gl_PointSize, uMaxPt * (1.0 + h));',
    '  float bright = mix(1.0, (0.55 + 2.8 * pow(aMag, 10.0)) * uItemGain + h * 1.6, uGlow);',
    '  vColor = mix(aColor, uAccent, h) * bright;',
    '  float base = mix(0.9, mix(0.16, 1.0, h), uAnyHL);',
    '  float fog = clamp(1.0 - (-mv.z - 70.0) / 260.0, 0.45, 1.0);',
    '  vAlpha = base * fog * aVis * mix(aMag, 1.0, h); vType = aType;',
    '}'
  ].join('\n');
  var FS = [
    'uniform float uGlow;',
    'varying vec3 vColor; varying float vAlpha; varying float vType;',
    'void main(){',
    '  if (vAlpha < 0.01) discard;',
    '  vec2 p0 = gl_PointCoord * 2.0 - 1.0; vec2 p = p0 * mix(1.0, 2.4, uGlow); float a = 0.0;',
    '  if (vType < 0.5) { a = 1.0 - smoothstep(0.36, 0.76, length(p)); }',
    '  else if (vType < 1.5) { vec2 q = abs(p); a = 1.0 - smoothstep(0.44, 0.56, max(q.x, q.y)); }',
    '  else if (vType < 2.5) { a = 1.0 - smoothstep(0.2, 0.5, length(p)); }',
    '  else if (vType < 3.5) { a = 1.0 - smoothstep(0.58, 0.72, abs(p.x) + abs(p.y)); }',
    '  else { float d = length(p); a = (1.0 - smoothstep(0.3, 0.4, d)) + smoothstep(0.62, 0.7, d) * (1.0 - smoothstep(0.78, 0.86, d)); }',
    '  a += uGlow * exp(-dot(p0, p0) * 5.0) * 0.32;',
    '  if (a < 0.02) discard;',
    '  gl_FragColor = vec4(vColor, a * vAlpha);',
    '}'
  ].join('\n');

  /* 행성: 가운데 별에서 빛을 받음. 화려한 시안은 띠무늬·대기 테두리 */
  var PVS = 'varying vec3 vN; varying vec3 vP; varying vec3 vO; void main(){ vO = normal; vec4 mv = modelViewMatrix * vec4(position, 1.0); vP = mv.xyz; vN = normalize(normalMatrix * normal); gl_Position = projectionMatrix * mv; }';
  var PFS = [
    'uniform vec3 uColor; uniform vec3 uLight; uniform sampler2D uNoise; uniform float uSeed; uniform float uBands; uniform float uGlow;',
    'varying vec3 vN; varying vec3 vP; varying vec3 vO;',
    'void main(){',
    '  vec3 N = normalize(vN); vec3 L = normalize(uLight - vP); vec3 V = normalize(-vP);',
    '  float lit = smoothstep(-0.2, 0.65, dot(N, L));',
    '  float limb = pow(max(dot(N, V), 0.0), 0.4);',
    '  vec3 o = normalize(vO); float lon = atan(o.z, o.x) / 6.2831; float lat = o.y * 0.5 + 0.5;',
    '  float b1 = texture2D(uNoise, vec2(lon * 2.0 + uSeed, lat * 0.45 + uSeed * 0.7)).r;',
    '  float b2 = texture2D(uNoise, vec2(lon * 5.0 - uSeed, lat * 3.5)).g;',
    '  vec3 surf = uColor * mix(1.0, (0.45 + 0.9 * b1) * (0.8 + 0.4 * b2), uBands);',
    '  vec3 col = surf * (mix(0.07, 0.02, uGlow) + mix(0.88, 1.15, uGlow) * lit) * mix(0.7, 1.0, limb);',
    '  float rim = pow(1.0 - max(dot(N, V), 0.0), 3.0);',
    '  col += uColor * rim * (0.1 + 1.3 * lit) * uGlow;',
    '  gl_FragColor = vec4(col, 1.0);',
    '}'
  ].join('\n');
  var AFS = [
    'uniform vec3 uColor; uniform vec3 uLight; varying vec3 vN; varying vec3 vP; varying vec3 vO;',
    'void main(){ vec3 N = normalize(vN); vec3 V = normalize(-vP); vec3 L = normalize(uLight - vP);',
    '  float e = pow(smoothstep(0.0, 0.6, -dot(N, V)), 2.0);',
    '  float lit = 0.12 + 0.88 * smoothstep(-0.3, 0.6, dot(N, L));',
    '  gl_FragColor = vec4(uColor * e * lit, 1.0); }'
  ].join('\n');

  /* 가운데 별의 코로나: 빛 번짐 + 천천히 흐르는 빛줄기 */
  var QVS = 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }';
  var CFS = [
    'uniform sampler2D uNoise; uniform float uTime; uniform vec3 uColor; varying vec2 vUv;',
    'void main(){ vec2 p = vUv * 2.0 - 1.0; float r = length(p); if (r > 1.0) discard;',
    '  float ang = atan(p.y, p.x) / 6.2831;',
    '  float rays = texture2D(uNoise, vec2(ang * 3.0, r * 0.35 - uTime * 0.004)).b;',
    '  float rays2 = texture2D(uNoise, vec2(ang * 7.0 + 0.3, r * 0.6 - uTime * 0.007)).r;',
    '  float core = exp(-r * 9.0) * 3.0 + exp(-r * 3.2) * 0.5;',
    '  float streak = pow(rays * 0.6 + rays2 * 0.4, 3.0) * exp(-r * 2.6) * 1.3;',
    '  float fade = 1.0 - smoothstep(0.75, 1.0, r);',
    '  gl_FragColor = vec4(uColor * (core + streak) * fade, 1.0); }'
  ].join('\n');

  /* 배경 별: 화면 크기 고정, 밝기·색 온도 제각각, 반짝임 없음 */
  var SVS = [
    'attribute float aMag; attribute vec3 aColor; uniform float uPR; uniform float uAmt; uniform float uHDR; varying vec3 vColor; varying float vA;',
    'void main(){ vec4 mv = modelViewMatrix * vec4(position, 1.0); gl_Position = projectionMatrix * mv;',
    '  gl_PointSize = (1.0 + 2.2 * aMag) * (1.0 + 0.5 * uHDR) * uPR;',
    '  vColor = aColor * mix(1.0, 0.35 + 7.0 * pow(aMag, 5.0), uHDR);',
    '  vA = (0.14 + 0.86 * aMag) * uAmt; }'
  ].join('\n');
  var SFS = 'varying vec3 vColor; varying float vA; void main(){ float d = length(gl_PointCoord * 2.0 - 1.0); float a = 1.0 - smoothstep(0.15, 1.0, d); if (a * vA < 0.01) discard; gl_FragColor = vec4(vColor, a * vA); }';
  // 첫 화면 비행의 지나가는 별: 가까울수록 커지고 밝아짐(상한 있음), 아주 멀거나 바로 코앞이면 옅어짐
  var IVS = [
    'attribute float aMag; attribute vec3 aColor; uniform float uPR; uniform float uFade; varying vec3 vColor; varying float vA;',
    'void main(){ vec4 mv = modelViewMatrix * vec4(position, 1.0); gl_Position = projectionMatrix * mv; float z = -mv.z;',
    '  gl_PointSize = clamp(1.2 + 1.8 * aMag + 120.0 / max(z, 1.0), 1.0, 5.0) * uPR;',
    '  vColor = aColor;',
    '  vA = (0.5 + 0.5 * aMag) * uFade * smoothstep(1500.0, 500.0, z) * smoothstep(3.0, 14.0, z) * (0.55 + 0.45 * smoothstep(500.0, 60.0, z)); }'
  ].join('\n');

  /* 성운 조각: 노이즈 질감을 입힌 큰 반투명 판 여러 장 (빛 = 더하기, 먼지 = 덮기) */
  var PUFF_VS = [
    'attribute vec3 iPos; attribute float iSize; attribute vec3 iColor; attribute float iAlpha; attribute vec2 iSeed; attribute float iRot;',
    'varying vec2 vUv; varying vec3 vColor; varying float vAlpha; varying vec2 vSeed; varying float vRot;',
    'void main(){ vec4 mv = modelViewMatrix * vec4(iPos, 1.0); mv.xy += position.xy * iSize; gl_Position = projectionMatrix * mv;',
    '  vUv = position.xy; vColor = iColor; vSeed = iSeed; vRot = iRot;',
    '  vAlpha = iAlpha * smoothstep(iSize * 0.3, iSize * 1.2, -mv.z); }'
  ].join('\n');
  var PUFF_FS = [
    'uniform sampler2D uNoise; uniform float uTime; uniform float uDim;',
    'varying vec2 vUv; varying vec3 vColor; varying float vAlpha; varying vec2 vSeed; varying float vRot;',
    'void main(){ float r = length(vUv); if (r > 1.0) discard;',
    '  float c = cos(vRot), s = sin(vRot); vec2 q = vec2(c * vUv.x - s * vUv.y, s * vUv.x + c * vUv.y);',
    '  float n1 = texture2D(uNoise, q * 0.32 + vSeed + vec2(uTime * 0.0025, 0.0)).r;',
    '  float n2 = texture2D(uNoise, q * 0.85 + vSeed.yx * 1.7 - vec2(0.0, uTime * 0.004)).g;',
    '  float n = n1 * 0.62 + n2 * 0.38;',
    '  float fall = pow(1.0 - smoothstep(0.0, 1.0, r), 1.5);',
    '  float a = smoothstep(0.32, 0.82, n) * fall * vAlpha * uDim;',
    '  if (a < 0.002) discard;',
    '  gl_FragColor = vec4(vColor, a); }'
  ].join('\n');

  /* 별 하나(대분류·소분류 별): 둥근 심 + 심 크기에 맞춘 부드러운 빛무리. 판 가장자리에서 정확히 0 */
  var STAR_FS = [
    'uniform vec3 uColor; uniform float uCore; uniform float uCoreGain; uniform float uHalo; uniform float uDim; varying vec2 vUv;',
    'void main(){ vec2 p = vUv * 2.0 - 1.0; float r = length(p); if (r > 1.0) discard;',
    '  float k = r / uCore;',
    '  float core = 1.0 - smoothstep(0.55, 1.0, k);',
    '  float halo = (exp(-k * k * 0.9) * 0.5 + exp(-k * 1.1) * 0.25) * (1.0 - smoothstep(0.5, 1.0, r));',
    '  vec3 col = mix(uColor, vec3(1.0), 0.72) * core * uCoreGain + uColor * halo * uHalo;',
    '  gl_FragColor = vec4(col * uDim, 1.0); }'
  ].join('\n');

  /* ---- A-2 태양계 전용 ---- */
  var SKY_VS = 'varying vec3 vD; void main(){ vD = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }';
  var SKY_FS = [
    'uniform sampler2D uNoise; uniform mat3 uBand; uniform float uGain; uniform float uAmt; varying vec3 vD;',
    'float tri(vec3 p, vec3 w){ return texture2D(uNoise, p.yz).r * w.x + texture2D(uNoise, p.zx).r * w.y + texture2D(uNoise, p.xy).r * w.z; }',
    'void main(){ vec3 d = normalize(vD); vec3 w = pow(abs(d), vec3(4.0)); w /= (w.x + w.y + w.z);',
    '  vec3 b = uBand * d; float lat = b.y;',
    '  float n = tri(d * 1.6, w), n2 = tri(d * 5.0 + vec3(0.3), w), n3 = tri(d * 14.0, w);',
    '  float wob = (n - 0.5) * 0.08;',
    '  float band = exp(-pow((lat + wob) / 0.12, 2.0)) * 0.45 + exp(-pow((lat + wob * 0.6) / 0.045, 2.0)) * 0.7;',
    '  float lane = 1.0 - 0.7 * exp(-pow((lat + wob * 0.8 - 0.008) / 0.012, 2.0)) * smoothstep(0.35, 0.65, n2);',
    '  float glowv = band * (0.7 + 0.45 * n2) * (0.85 + 0.3 * n3) * lane;',
    '  vec3 col = mix(vec3(0.72, 0.78, 0.94), vec3(1.0, 0.86, 0.68), smoothstep(0.3, 0.7, n));',
    '  gl_FragColor = vec4(col * glowv * uGain * uAmt, 1.0); }'
  ].join('\n');
  var TRI = 'float tri(vec3 p, vec3 w){ return texture2D(uNoise, p.yz).r * w.x + texture2D(uNoise, p.zx).r * w.y + texture2D(uNoise, p.xy).r * w.z; }';
  /* 해 표면(12/03 디테일): 쌀알 무늬(밝은 알갱이 + 어두운 골, 3D 세포 노이즈로 직접 계산해 확대해도 안 뭉개짐) · 더 큰 얼룩(중·초쌀알)
     · 흑점(어두운 본영 + 결 있는 반영, 해와 같이 돎) · 가장자리 쪽 흑점 둘레 백반 · 주연 감광(가장자리 어둡고 붉게).
     밝기는 ACES에서 하얗게 날아가지 않을 만큼만(빨강만 넘치고 초록·파랑으로 무늬가 보임). 화면에서 작으면 잔무늬를 줄여 지글거리지 않게 */
  var SUN_FS = [
    'uniform sampler2D uNoise; uniform float uTime; uniform float uGain; uniform float uCells; uniform float uHot;',
    'varying vec3 vN; varying vec3 vP; varying vec3 vO;', TRI,
    'vec3 h3(vec3 p){ p = vec3(dot(p, vec3(127.1, 311.7, 74.7)), dot(p, vec3(269.5, 183.3, 246.1)), dot(p, vec3(113.5, 271.9, 124.6))); return fract(sin(p) * 43758.5453); }',
    'vec3 cells(vec3 p, float tm){ vec3 i = floor(p), f = fract(p); float d1 = 9.0, d2 = 9.0, id = 0.0;',
    '  for (int z = -1; z <= 1; z++) for (int y = -1; y <= 1; y++) for (int x = -1; x <= 1; x++) {',
    '    vec3 g = vec3(float(x), float(y), float(z)), h = h3(i + g);',
    '    vec3 r = g + 0.5 + 0.38 * sin(tm + 6.2831 * h) - f; float d = dot(r, r);',
    '    if (d < d1) { d2 = d1; d1 = d; id = h.x; } else if (d < d2) { d2 = d; } }',
    '  return vec3(sqrt(d1), sqrt(d2), id); }',
    'float spot(vec3 o, vec3 c, float R, inout float pen, inout float fac){',
    '  vec3 s = normalize(c); float d = length(o - s);',
    '  fac = max(fac, exp(-pow(d / (R * 3.4), 2.0)));',
    '  if (d > R * 1.3) return 1.0;',
    '  vec3 t1 = normalize(cross(s, vec3(0.0, 1.0, 0.0))), t2 = cross(s, t1), q = o - s * dot(o, s);',
    '  float ang = atan(dot(q, t2), dot(q, t1)) / 6.2831;',
    '  float fil = texture2D(uNoise, vec2(ang * 11.0, d / R * 0.18)).r;',
    '  float p = 1.0 - smoothstep(R * 0.82, R * 1.04, d + (fil - 0.5) * R * 0.3);',
    '  float u = 1.0 - smoothstep(R * 0.36, R * 0.5, d + (fil - 0.5) * R * 0.14);',
    '  pen = max(pen, p);',
    '  return mix(1.0, mix(0.6 + 0.26 * fil, 0.12, u), p); }',
    'void main(){ vec3 N = normalize(vN), V = normalize(-vP); float mu = max(dot(N, V), 0.0);',
    '  vec3 o = normalize(vO); vec3 w = pow(abs(o), vec3(4.0)); w /= (w.x + w.y + w.z);',
    '  float GF = 90.0, det = 1.0 - smoothstep(0.12, 0.45, length(fwidth(o)) * GF);',
    '  float gran = 1.0;',
    '  if (det > 0.01 && uCells < 0.5) {',   // 절전: 세포 계산(27칸) 대신 가벼운 노이즈 무늬
    '    gran = mix(1.0, 0.8 + 0.36 * smoothstep(0.25, 0.8, tri(o * 18.0 - vec3(uTime * 0.006), w)), det);',
    '  } else if (det > 0.01) {',
    '    vec3 wp = vec3(tri(o * 4.0, w), tri(o * 4.0 + vec3(0.37), w), tri(o * 4.0 + vec3(0.71), w)) - 0.5;',   // 칸 경계를 휘게(벌집처럼 곧지 않게)
    '    vec3 c = cells(o * GF + wp * 2.2, uTime * 0.03);',
    '    float lane = smoothstep(0.0, 0.16, c.y - c.x);',          // 가늘고 옅은 골
    '    float g = (0.88 + 0.22 * c.z) * (1.0 - 0.22 * c.x * c.x) * mix(0.8, 1.0, lane);',
    '    gran = mix(1.0, g * 1.06, det); }',
    '  float mott = 0.86 + 0.2 * tri(o * 5.0 + vec3(uTime * 0.001), w) + 0.06 * tri(o * 1.6 - vec3(uTime * 0.0006), w);',
    '  float pen = 0.0, fac = 0.0, sp = 1.0;',
    '  sp *= spot(o, vec3(0.62, 0.30, 0.72), 0.075, pen, fac);',
    '  sp *= spot(o, vec3(0.71, 0.26, 0.65), 0.038, pen, fac);',
    '  sp *= spot(o, vec3(-0.55, -0.24, 0.80), 0.052, pen, fac);',
    '  sp *= spot(o, vec3(-0.32, 0.20, -0.93), 0.065, pen, fac);',
    '  sp *= spot(o, vec3(0.22, -0.30, -0.93), 0.034, pen, fac);',
    '  float ld = mix(0.2 + 0.98 * mu - 0.18 * mu * mu, 0.7 + 0.34 * mu, uHot * 0.75);',   // 작게 보일 땐 가장자리도 눈부시게(둘레 빛보다 어둡지 않게)
    '  float facul = fac * smoothstep(0.45, 0.8, tri(o * 9.0, w)) * pow(1.0 - mu, 1.3) * 0.8;',
    '  float I = ld * gran * mott * sp + facul;',
    '  vec3 col = mix(vec3(1.0, 0.11, 0.02), vec3(1.0, 0.30, 0.075), smoothstep(0.25, 1.05, I)) * I;',
    '  col = mix(col, vec3(1.0, 0.92, 0.82) * (1.7 + 0.6 * mu) * mix(1.0, sp, 0.3), uHot * 0.95);',   // uHot: 멀리서 작게 보일수록 1(사진처럼 하얗게 날아감), 확대하면 0(쌀알 무늬)
    '  col = mix(col, vec3(1.0, 0.16, 0.03) * I, pen * 0.4);',
    '  col += vec3(1.0, 0.16, 0.03) * pow(1.0 - mu, 8.0) * 0.35;',
    '  gl_FragColor = vec4(col * uGain, 1.0); }'
  ].join('\n');
  /* 해 둘레 빛: 가장자리에서 매끈하게 줄어드는 세 겹 + 아주 옅은 코로나 줄기. 판 끝에서 정확히 0 */
  var SUNGLOW_FS = [
    'uniform sampler2D uNoise; uniform float uTime; uniform float uR; uniform float uGain; varying vec2 vUv;',
    'void main(){ vec2 p = vUv * 2.0 - 1.0; float r = length(p); if (r > 1.0) discard;',
    '  float x = max(r - uR, 0.0) / (1.0 - uR);',
    '  float ang = atan(p.y, p.x) / 6.2831;',
    '  float st = texture2D(uNoise, vec2(ang * 3.0 + uTime * 0.0012, x * 0.25 - uTime * 0.002)).r;',
    '  float st2 = texture2D(uNoise, vec2(ang * 6.0 - uTime * 0.0008, x * 0.4)).g;',
    '  float streak = smoothstep(0.4, 0.9, st * 0.6 + st2 * 0.4) * exp(-x * 9.0) * 0.16;',
    '  float glow = exp(-x * 34.0) * 0.75 + exp(-x * 10.0) * 0.05 + exp(-x * 3.2) * 0.005;',   // 넓은 노을빛은 아주 옅게(카메라 사진처럼 둘레는 까만 우주)
    '  vec3 near = vec3(1.0, 0.84, 0.68), far = vec3(1.0, 0.66, 0.42);',
    '  vec3 col = mix(far, near, exp(-x * 9.0)) * (glow + streak);',
    '  col *= (1.0 - smoothstep(0.6, 1.0, r)) * smoothstep(uR * 0.9, uR * 1.01, r);',
    '  gl_FragColor = vec4(col * uGain, 1.0); }'
  ].join('\n');
  /* 행성 표면: 0 가스(위도 띠 + 소용돌이) · 1 암석(얼룩) · 2 얼음(옅고 매끈). 해 쪽 대기 테두리 */
  var SPFS = [
    'uniform vec3 uColor; uniform vec3 uLight; uniform sampler2D uNoise; uniform float uSeed; uniform float uType; uniform float uAmb;',
    'varying vec3 vN; varying vec3 vP; varying vec3 vO;', TRI,
    'void main(){ vec3 N = normalize(vN), L = normalize(uLight - vP), V = normalize(-vP);',
    '  vec3 o = normalize(vO); vec3 w = pow(abs(o), vec3(4.0)); w /= (w.x + w.y + w.z); float lat = o.y;',
    '  vec3 surf;',
    '  if (uType < 0.5) {',
    '    float warp = tri(o * 1.5 + vec3(uSeed), w) - 0.5;',
    '    float b = texture2D(uNoise, vec2(uSeed, lat * 1.3 + warp * 0.16)).r;',
    '    float f = texture2D(uNoise, vec2(uSeed * 3.0, lat * 5.5 + warp * 0.35)).g;',
    '    surf = uColor * (0.5 + 0.8 * b) * (0.84 + 0.32 * f);',
    '  } else if (uType < 1.5) {',
    '    float m = tri(o * 2.2 + vec3(uSeed), w), m2 = tri(o * 6.5 - vec3(uSeed), w);',
    '    surf = uColor * mix(0.42, 1.05, smoothstep(0.38, 0.62, m)) * (0.82 + 0.36 * m2);',
    '  } else {',
    '    float b = texture2D(uNoise, vec2(uSeed, lat * 0.8)).r;',
    '    surf = mix(uColor, vec3(0.88, 0.94, 1.0), 0.3) * (0.82 + 0.28 * b);',
    '  }',
    '  float nl = dot(N, L); float lit = smoothstep(-0.12, 0.55, nl);',
    '  float limb = mix(0.62, 1.0, pow(max(dot(N, V), 0.0), 0.5));',
    '  vec3 col = surf * (uAmb + 1.1 * lit) * limb;',
    '  float rim = pow(1.0 - max(dot(N, V), 0.0), 3.5);',
    '  col += mix(uColor, vec3(1.0), 0.35) * rim * smoothstep(-0.25, 0.5, nl) * 0.8;',
    '  gl_FragColor = vec4(col, 1.0); }'
  ].join('\n');
  /* 고리(가장 큰 행성 하나): 반지름 따라 짙고 옅은 띠, 해 쪽이 조금 밝음 */
  var RING_VS = 'varying vec2 vL; varying vec3 vP; void main(){ vL = position.xy; vec4 mv = modelViewMatrix * vec4(position, 1.0); vP = mv.xyz; gl_Position = projectionMatrix * mv; }';
  var RING_FS = [
    'uniform sampler2D uNoise; uniform vec3 uColor; uniform float uIn; uniform float uOut; uniform float uSeed; uniform vec3 uLight; uniform float uGain; varying vec2 vL; varying vec3 vP;',
    'void main(){ float t = (length(vL) - uIn) / (uOut - uIn); if (t < 0.0 || t > 1.0) discard;',
    '  float b = texture2D(uNoise, vec2(uSeed, t * 1.6)).r, f = texture2D(uNoise, vec2(uSeed + 0.5, t * 6.0)).g;',
    '  float dens = smoothstep(0.25, 0.75, b) * (0.6 + 0.4 * f) * smoothstep(0.0, 0.08, t) * (1.0 - smoothstep(0.86, 1.0, t));',
    '  dens *= 1.0 - 0.85 * (1.0 - smoothstep(0.0, 0.02, abs(t - 0.62)));',
    '  float a = dens * 0.75; if (a < 0.01) discard;',
    '  gl_FragColor = vec4(uColor * (0.55 + 0.45 * dens) * uGain, a); }'
  ].join('\n');
  /* 궤도 선: 행성이 지나간 뒤쪽이 밝게 남았다가 사라지는 꼬리 */
  var TRAIL_VS = 'attribute float aAng; varying float vAng; void main(){ vAng = aAng; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }';
  var TRAIL_FS = [
    'uniform float uAng; uniform vec3 uColor; uniform float uBase; uniform float uTrail; uniform float uLen; uniform float uDim; varying float vAng;',
    'void main(){ float d = mod(uAng - vAng, 6.28318);',
    '  float tr = exp(-d / uLen) * smoothstep(0.0, 0.05, d);',
    '  gl_FragColor = vec4(uColor * (uBase + uTrail * tr) * uDim, 1.0); }'
  ].join('\n');
  /* 황도면 먼지 빛: 해 가까이만 아주 옅게 (화면 전체가 뿌옇게 X) */
  var DISK_FS = [
    'uniform sampler2D uNoise; uniform float uR; uniform float uGain; varying vec2 vUv;',
    'void main(){ vec2 p = vUv * 2.0 - 1.0; float r = length(p); if (r > 1.0) discard; float rr = r * uR;',
    '  float lanes = 0.75 + 0.5 * texture2D(uNoise, vec2(atan(p.y, p.x) / 6.2831 * 3.0, r * 2.5)).r;',
    '  float g = (exp(-rr / 9.0) * 0.34 + exp(-rr / 30.0) * 0.07) * lanes * (1.0 - smoothstep(0.55, 1.0, r)) * smoothstep(2.5, 6.0, rr);',
    '  gl_FragColor = vec4(vec3(1.0, 0.72, 0.42) * g * uGain, 1.0); }'
  ].join('\n');

  /* 빛 번짐 (화려한 시안). 13탭 내려받기(첫 단계는 밝은 점 억제 + 부드러운 문턱) → 텐트 올리기 → 합치기.
     번짐을 자르지 않아서 네모 상자가 안 생김 */
  var BQ_VS = 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }';
  var DOWN_FS = [
    'uniform sampler2D tSrc; uniform vec2 uTexel; uniform float uFirst; uniform float uThreshold; uniform float uKnee; varying vec2 vUv;',
    'vec3 S(float x, float y){ return texture2D(tSrc, vUv + uTexel * vec2(x, y)).rgb; }',
    'float lum(vec3 c){ return dot(c, vec3(0.2126, 0.7152, 0.0722)); }',
    'void main(){',
    '  vec3 a = S(-2.0, -2.0), b = S(0.0, -2.0), c = S(2.0, -2.0), d = S(-1.0, -1.0), e = S(1.0, -1.0);',
    '  vec3 f = S(-2.0, 0.0), g = S(0.0, 0.0), h = S(2.0, 0.0), i = S(-1.0, 1.0), j = S(1.0, 1.0);',
    '  vec3 k = S(-2.0, 2.0), l = S(0.0, 2.0), m = S(2.0, 2.0);',
    '  vec3 g0 = (d + e + i + j) * 0.25, g1 = (a + b + f + g) * 0.25, g2 = (b + c + g + h) * 0.25, g3 = (f + g + k + l) * 0.25, g4 = (g + h + l + m) * 0.25;',
    '  float w0 = 0.5; vec4 w = vec4(0.125);',
    '  if (uFirst > 0.5) { w0 /= 1.0 + lum(g0) * 0.25; w /= vec4(1.0) + vec4(lum(g1), lum(g2), lum(g3), lum(g4)) * 0.25; }',
    '  vec3 col = (g0 * w0 + g1 * w.x + g2 * w.y + g3 * w.z + g4 * w.w) / (w0 + w.x + w.y + w.z + w.w);',
    '  if (uFirst > 0.5) {',
    '    float br = max(col.r, max(col.g, col.b));',
    '    float rq = clamp(br - uThreshold + uKnee, 0.0, 2.0 * uKnee); rq = rq * rq / (4.0 * uKnee + 1e-5);',
    '    col *= max(rq, br - uThreshold) / max(br, 1e-5);',
    '  }',
    '  gl_FragColor = vec4(col, 1.0); }'
  ].join('\n');
  var UP_FS = [
    'uniform sampler2D tSrc; uniform vec2 uTexel; varying vec2 vUv;',
    'vec3 S(float x, float y){ return texture2D(tSrc, vUv + uTexel * vec2(x, y)).rgb; }',
    'void main(){ vec3 c = S(0.0, 0.0) * 4.0 + (S(-1.0, 0.0) + S(1.0, 0.0) + S(0.0, -1.0) + S(0.0, 1.0)) * 2.0',
    '    + S(-1.0, -1.0) + S(1.0, -1.0) + S(-1.0, 1.0) + S(1.0, 1.0);',
    '  gl_FragColor = vec4(c / 16.0, 1.0); }'
  ].join('\n');
  var AP_BLADES = 7, AP_ROT = 0.3;   // 카메라 조리개: 날 7장(빛줄기 14개), 기울기. 아래 플레어 셰이더 문자열이 바로 쓰므로 먼저 선언
  /* 렌즈 플레어(12/03 '카메라로 찍은 것처럼'): ① 빛 갈라짐 = 조리개 회절 텍스처(getStarburst)를 해 위치에 — 아주 밝은 가운데는
     하얗게 날아가 해 원판 테두리를 덮고(공처럼 안 보이게), 가늘고 긴 줄기가 제각각 뻗음. 화면에 고정(카메라를 돌려도 줄기 방향 그대로)
     ② 잔상 = 렌즈 알 사이 반사로 생기는 조리개 모양(칠각형) 빛 조각: 해 → 화면 가운데 → 반대편 선 위에 크기·색(코팅 빛깔)·세기가
     제각각, 아주 옅게. 색마다 크기가 조금 달라 가장자리에 색 번짐. 해 위치·크기·보이는 정도(uSun, uFlare)는 매 프레임 JS가 계산 */
  var FLARE_GLSL = [
    'uniform vec3 uSun; uniform float uFlare; uniform float uAspect; uniform sampler2D tStar; uniform vec4 uStar; uniform float uGhost;',
    'float pgon(vec2 p){ float a = atan(p.y, p.x) - ' + AP_ROT.toFixed(3) + ', sg = ' + (2 * Math.PI / AP_BLADES).toFixed(6) + ';',
    '  a = mod(a + sg * 0.5, sg) - sg * 0.5; return length(p) * cos(a) / ' + Math.cos(Math.PI / AP_BLADES).toFixed(6) + '; }',   // 칠각형 '반지름'
    'vec3 ghost(vec2 q, vec2 c, float r, vec3 tint, float rim){',
    '  vec2 p = q - c; if (dot(p, p) > r * r * 1.7) return vec3(0.0);',
    '  float g = pgon(p), s = r * 0.1 + 0.0015; vec3 d = vec3(g) - r * vec3(1.03, 1.0, 0.97);',
    '  vec3 fill = 1.0 - smoothstep(-s, s, d);',
    '  vec3 edge = exp(-d * d / (s * s * 0.8)) * rim;',
    '  vec2 sd = normalize(c - uSun.xy * vec2(uAspect, 1.0) + 1e-5);',   // 해 쪽 가장자리가 조금 더 밝게(실제 잔상처럼 고르지 않게)
    '  float side = 0.75 + 0.25 * dot(normalize(p + 1e-5), -sd) * smoothstep(0.3 * r, r, g);',
    '  return tint * (fill * (0.4 + 0.6 * smoothstep(0.0, r, g)) + edge) * side; }',   // 가운데는 비고 테두리 쪽이 밝음
    'vec3 flare(vec2 uv){',
    '  vec2 asp = vec2(uAspect, 1.0), q = uv * asp, sc = uSun.xy * asp, dv = q - sc;',
    '  float R = uSun.z, sz = 1.0 - smoothstep(0.1, 0.32, R);',
    '  vec3 sb = texture2D(tStar, dv / (2.0 * uStar.x) + 0.5 + uStar.w, uStar.z).rgb; sb *= sb * sb * sb * sb;',
    '  vec3 col = sb * uStar.y * sz;',
    '  float rr = length(dv), ex = max(rr - R, 0.0), hot = 1.0 - smoothstep(0.06, 0.26, R);',   // 눈부심: 원판 테두리가 빛에 묻혀 공처럼 안 보이게
    '  col += vec3(1.0, 0.95, 0.88) * (exp(-ex / (0.003 + R * 0.12)) * 1.1 + exp(-ex / (0.015 + R * 0.5)) * 0.07) * hot;',
    '  vec2 cc = 0.5 * asp, ax = sc - cc;',   // 잔상: 화면 가운데 cc + ax * k (k=1 해, 0 가운데, 음수 반대편)
    '  vec3 gh = ghost(q, cc + ax * 0.7, 0.010, vec3(1.0, 0.72, 0.42), 0.3) * 0.32',
    '    + ghost(q, cc + ax * 0.42, 0.034, vec3(0.66, 1.0, 0.72), 0.6) * 0.055',
    '    + ghost(q, cc + ax * 0.16, 0.062, vec3(0.8, 0.72, 1.0), 0.8) * 0.024',
    '    + ghost(q, cc - ax * 0.12, 0.014, vec3(0.5, 0.85, 1.0), 0.4) * 0.16',
    '    + ghost(q, cc - ax * 0.25, 0.005, vec3(1.0, 0.95, 0.9), 0.0) * 0.5',
    '    + ghost(q, cc - ax * 0.36, 0.092, vec3(0.72, 1.0, 0.8), 1.0) * 0.016',
    '    + ghost(q, cc - ax * 0.56, 0.028, vec3(1.0, 0.66, 0.88), 0.5) * 0.065',
    '    + ghost(q, cc - ax * 0.82, 0.16, vec3(1.0, 0.8, 0.55), 1.2) * 0.009',
    '    + ghost(q, cc - ax * 1.06, 0.046, vec3(0.62, 0.78, 1.0), 0.6) * 0.045',
    '    + ghost(q, cc - ax * 1.36, 0.021, vec3(1.0, 0.75, 0.45), 0.3) * 0.09;',
    '  return (col + gh * 0.42 * uGhost) * uFlare; }'
  ].join('\n');
  /* 마무리: 장면 + 번짐 + 렌즈 플레어 → 필름 톤매핑(ACES) → 가장자리 살짝 어둡게 → 감마 → 아주 옅은 입자감(띠 무늬 방지) */
  var COMP_FS = [
    'uniform sampler2D tScene; uniform sampler2D tBloom; uniform float uBloom; uniform float uExposure; uniform float uTime; uniform vec2 uRes; uniform float uGrain; uniform float uVignette; varying vec2 vUv;',
    FLARE_GLSL,
    'vec3 aces(vec3 x){ return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0); }',
    'float hash(vec2 p){ return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }',
    'void main(){ vec3 c = texture2D(tScene, vUv).rgb + texture2D(tBloom, vUv).rgb * uBloom;',
    '  if (uFlare > 0.002) c += flare(vUv);',
    '  c = aces(c * uExposure);',
    '  vec2 q = vUv - 0.5; c *= 1.0 - uVignette * dot(q, q) * 2.2;',
    '  c = pow(c, vec3(1.0 / 2.2));',
    '  c += (hash(floor(vUv * uRes) + fract(uTime) * 91.7) - 0.5) * uGrain;',
    '  gl_FragColor = vec4(c, 1.0); }'
  ].join('\n');

  function makePost(renderer, scene, camera, Q, strength) {
    var isGL2 = !!(renderer.capabilities && renderer.capabilities.isWebGL2);
    var lin2 = { minFilter: T.LinearFilter, magFilter: T.LinearFilter, type: T.HalfFloatType };
    var sceneRT = new T.WebGLRenderTarget(2, 2, lin2);
    if (isGL2 && Q.msaa) sceneRT.samples = Q.msaa;
    var LV = Q.lv || 6, mips = [];
    for (var n = 0; n < LV; n++) mips.push(new T.WebGLRenderTarget(1, 1, Object.assign({ depthBuffer: false }, lin2)));
    var qs = new T.Scene(), qc = new T.OrthographicCamera(-1, 1, 1, -1, 0, 1), qg = new T.BufferGeometry();
    qg.setAttribute('position', new T.Float32BufferAttribute([-1, -1, 0, 3, -1, 0, -1, 3, 0], 3));
    qg.setAttribute('uv', new T.Float32BufferAttribute([0, 0, 2, 0, 0, 2], 2));
    var quad = new T.Mesh(qg); quad.frustumCulled = false; qs.add(quad);
    function sm(fs, u, blend) {
      return new T.ShaderMaterial({ vertexShader: BQ_VS, fragmentShader: fs, uniforms: u, depthTest: false, depthWrite: false, blending: blend || T.NoBlending });
    }
    var down = sm(DOWN_FS, { tSrc: { value: null }, uTexel: { value: new T.Vector2() }, uFirst: { value: 1 }, uThreshold: { value: 0.9 }, uKnee: { value: 0.6 } });
    var up = sm(UP_FS, { tSrc: { value: null }, uTexel: { value: new T.Vector2() } }, T.AdditiveBlending);
    var comp = sm(COMP_FS, { tScene: { value: null }, tBloom: { value: null }, uBloom: { value: 0 }, uExposure: { value: 1.05 }, uTime: { value: 0 },
      uRes: { value: new T.Vector2(1, 1) }, uGrain: { value: 0.02 }, uVignette: { value: 0.32 },
      uSun: { value: new T.Vector3(0.5, 0.5, 0.05) }, uFlare: { value: 0 }, uAspect: { value: 1 },
      tStar: { value: null }, uStar: { value: new T.Vector4(0.6, 0, 0, 0) }, uGhost: { value: 1 } });
    var SN = 512, rtH = 1;
    setTimeout(function () { comp.uniforms.tStar.value = getStarburst(SN); comp.uniforms.uStar.value.w = 0.5 / SN; }, 0);   // 첫 화면을 막지 않게 한 박자 뒤에(≈0.2초, 한 번만)
    function pass(mat, target) { quad.material = mat; renderer.setRenderTarget(target); renderer.render(qs, qc); }
    var api = {
      strength: strength,
      setSize: function (w, h) {
        w = Math.max(1, Math.round(w)); h = Math.max(1, Math.round(h));
        sceneRT.setSize(w, h);
        var mw = w, mh = h;
        mips.forEach(function (rt) { mw = Math.max(1, mw >> 1); mh = Math.max(1, mh >> 1); rt.setSize(mw, mh); });
        comp.uniforms.uRes.value.set(w, h); comp.uniforms.uAspect.value = w / h; rtH = h;
      },
      flare: function (x, y, r, amt) {
        var cu = comp.uniforms, st = cu.uStar.value, ready = !!cu.tStar.value;
        cu.uSun.value.set(x, y, r); cu.uFlare.value = amt;
        // 빛 갈라짐 크기를 해 크기에 맞춤(12/03 사용자: 중간 확대 때처럼 — 큰 눈부심 + 짧고 부드러운 줄기, 멀리서도 줄기가 길지 않게).
        // 텍스처 반 폭 = 해 반지름 × 3.4(화면 높이 0.14~0.5배), 흐림은 밉맵 단계를 bias로(텍스처 칸 기준 1.6~2.1단계)
        var small = clamp((0.14 - r) / 0.1, 0, 1);   // 0 = 중간 확대 이상, 1 = 기본 시점쯤
        st.x = clamp(r * 3.4, 0.14, 0.5); st.y = ready ? 1700 * (1 + 1.8 * small) : 0;   // 12/03 사용자: 줄기를 더 줄이자 → 짧게·옅게
        st.z = Math.log2(2 * st.x * rtH / SN) + 1.6 + 0.5 * small;
      },
      render: function (t) {
        var ac = renderer.autoClear; renderer.autoClear = false;
        renderer.setRenderTarget(sceneRT); renderer.clear(); renderer.render(scene, camera);
        if (api.strength > 0.001) {
          var src = sceneRT.texture, sw = sceneRT.width, sh = sceneRT.height, i;
          for (i = 0; i < LV; i++) {
            down.uniforms.tSrc.value = src; down.uniforms.uTexel.value.set(1 / sw, 1 / sh); down.uniforms.uFirst.value = i === 0 ? 1 : 0;
            pass(down, mips[i]);
            src = mips[i].texture; sw = mips[i].width; sh = mips[i].height;
          }
          for (i = LV - 1; i > 0; i--) {
            up.uniforms.tSrc.value = mips[i].texture; up.uniforms.uTexel.value.set(1 / mips[i].width, 1 / mips[i].height);
            pass(up, mips[i - 1]);
          }
        }
        comp.uniforms.tScene.value = sceneRT.texture; comp.uniforms.tBloom.value = mips[0].texture;
        comp.uniforms.uBloom.value = api.strength > 0.001 ? api.strength * 1.6 / LV : 0;
        comp.uniforms.uTime.value = t;
        pass(comp, null);
        renderer.autoClear = ac;
      },
      dispose: function () {
        sceneRT.dispose(); mips.forEach(function (rt) { rt.dispose(); });
        qg.dispose(); down.dispose(); up.dispose(); comp.dispose();
      }
    };
    return api;
  }

  /* ---------- 공용 부품 ---------- */
  var noiseTex = null;
  function getNoise() {
    if (noiseTex) return noiseTex;
    var S = 256;
    function fbm(seed, oct) {
      var out = new Float32Array(S * S), amp = 0.5, i;
      for (var o = 0; o < oct; o++) {
        var P = 4 << o, r = rng(seed + o * 101), g = new Float32Array(P * P);
        for (i = 0; i < P * P; i++) g[i] = r();
        for (var y = 0; y < S; y++) {
          var fy = y / S * P, y0 = Math.floor(fy), ty = fy - y0; ty = ty * ty * (3 - 2 * ty);
          var y1 = (y0 + 1) % P;
          for (var x = 0; x < S; x++) {
            var fx = x / S * P, x0 = Math.floor(fx), tx = fx - x0; tx = tx * tx * (3 - 2 * tx);
            var x1 = (x0 + 1) % P;
            var a = g[y0 * P + x0], b = g[y0 * P + x1], c = g[y1 * P + x0], d = g[y1 * P + x1];
            out[y * S + x] += amp * (a + (b - a) * tx + (c - a) * ty + (a - b - c + d) * tx * ty);
          }
        }
        amp *= 0.5;
      }
      var lo = 1e9, hi = -1e9;
      for (i = 0; i < S * S; i++) { lo = Math.min(lo, out[i]); hi = Math.max(hi, out[i]); }
      for (i = 0; i < S * S; i++) out[i] = (out[i] - lo) / (hi - lo || 1);
      return out;
    }
    var n1 = fbm(1, 6), n2 = fbm(77, 5), n3 = fbm(303, 4), data = new Uint8Array(S * S * 4);
    for (var i = 0; i < S * S; i++) {
      data[i * 4] = n1[i] * 255; data[i * 4 + 1] = n2[i] * 255;
      data[i * 4 + 2] = (1 - Math.abs(n3[i] * 2 - 1)) * 255; data[i * 4 + 3] = 255;
    }
    noiseTex = new T.DataTexture(data, S, S, T.RGBAFormat);
    noiseTex.wrapS = noiseTex.wrapT = T.RepeatWrapping;
    noiseTex.magFilter = T.LinearFilter; noiseTex.minFilter = T.LinearFilter;
    noiseTex.needsUpdate = true;
    return noiseTex;
  }

  /* 해 빛 갈라짐(12/03 '카메라로 찍은 것처럼'): 렌즈 조리개(날 7장 칠각형 + 먼지·가는 긁힘) 모양을 푸리에 변환하면
     실제 카메라가 만드는 회절 빛줄기가 그대로 나옴(날카로운 큰 줄기 14개 + 제각각인 잔줄기). 파장마다 무늬 크기가 조금씩 달라
     끝으로 갈수록 무지갯빛. 처음 한 번만 계산(512칸 ≈ 0.1초)해 텍스처로 씀. 밝기 범위가 아주 넓어 8비트에 v^(1/5)로 담고
     셰이더에서 5제곱으로 되돌림. 잔상(렌즈 반사)도 같은 칠각형 모양(AP_*)을 씀 */
  var starTex = {};
  function fftLine(re, im, n, rev, cs, sn) {
    var i, j, t;
    for (i = 0; i < n; i++) { j = rev[i]; if (j > i) { t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; } }
    for (var size = 2; size <= n; size <<= 1) {
      var half = size >> 1, step = n / size;
      for (var s = 0; s < n; s += size) for (var k = 0; k < half; k++) {
        var a = s + k, b = a + half, c = cs[k * step], d = -sn[k * step];
        var tr = re[b] * c - im[b] * d, ti = re[b] * d + im[b] * c;
        re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
      }
    }
  }
  function getStarburst(N) {
    if (starTex[N]) return starTex[N];
    var r = rng(9173), n2 = N * N, h = N / 2, u = N / 512, rad = N * 0.28, i, k, x, y;
    var re = new Float64Array(n2), im = new Float64Array(n2);
    // 조리개: 칠각형(날 각도 살짝 고르지 않게), 가장자리 반 칸 부드럽게(계단 무늬 → 가짜 십자 줄 방지)
    var ap = rad * Math.cos(Math.PI / AP_BLADES), ex = [], ey = [];
    for (k = 0; k < AP_BLADES; k++) { var e = AP_ROT + 2 * Math.PI * k / AP_BLADES + (r() - 0.5) * 0.08; ex.push(Math.cos(e)); ey.push(Math.sin(e)); }
    for (y = 0; y < N; y++) for (x = 0; x < N; x++) {
      var px = x + 0.5 - h, py = y + 0.5 - h, d = -1e9;
      for (k = 0; k < AP_BLADES; k++) d = Math.max(d, px * ex[k] + py * ey[k]);
      re[y * N + x] = clamp(ap - d + 0.5, 0, 1);
    }
    var x0 = Math.floor(h - rad - 2), x1 = Math.ceil(h + rad + 2);
    for (i = 0; i < 16; i++) {   // 먼지 점 → 사방으로 옅은 무지갯빛 얼룩
      var cx = (r() * 2 - 1) * rad, cy = (r() * 2 - 1) * rad, rr = (0.6 + r() * 1.6) * u;
      for (y = x0; y < x1; y++) for (x = x0; x < x1; x++) {
        var dx = x + 0.5 - h - cx, dy = y + 0.5 - h - cy;
        if (dx * dx + dy * dy < rr * rr) re[y * N + x] = 0;
      }
    }
    for (i = 0; i < 5; i++) {   // 가는 긁힘·머리카락 → 제각각인 가는 잔줄기
      var an = r() * Math.PI, sx = Math.sin(an), sy = -Math.cos(an), lx = Math.cos(an), ly = Math.sin(an);
      var ox = (r() * 2 - 1) * rad * 0.6, oy = (r() * 2 - 1) * rad * 0.6, hw = (0.4 + r() * 0.8) * u, hl = rad * (0.3 + r() * 0.7), keep = r() * 0.6;
      for (y = x0; y < x1; y++) for (x = x0; x < x1; x++) {
        var qx = x + 0.5 - h - ox, qy = y + 0.5 - h - oy;
        if (Math.abs(qx * sx + qy * sy) < hw && Math.abs(qx * lx + qy * ly) < hl) re[y * N + x] *= keep;
      }
    }
    // 2차원 FFT(가로줄 → 세로줄)
    var rev = new Uint32Array(N), bits = Math.round(Math.log2(N)), cs = new Float64Array(h), sn = new Float64Array(h);
    for (i = 0; i < N; i++) { var b = 0; for (k = 0; k < bits; k++) b |= ((i >> k) & 1) << (bits - 1 - k); rev[i] = b; }
    for (i = 0; i < h; i++) { cs[i] = Math.cos(2 * Math.PI * i / N); sn[i] = Math.sin(2 * Math.PI * i / N); }
    var lr = new Float64Array(N), li = new Float64Array(N);
    for (y = 0; y < N; y++) {
      for (x = 0; x < N; x++) { lr[x] = re[y * N + x]; li[x] = im[y * N + x]; }
      fftLine(lr, li, N, rev, cs, sn);
      for (x = 0; x < N; x++) { re[y * N + x] = lr[x]; im[y * N + x] = li[x]; }
    }
    for (x = 0; x < N; x++) {
      for (y = 0; y < N; y++) { lr[y] = re[y * N + x]; li[y] = im[y * N + x]; }
      fftLine(lr, li, N, rev, cs, sn);
      for (y = 0; y < N; y++) { re[y * N + x] = lr[y]; im[y * N + x] = li[y]; }
    }
    var P = new Float32Array(n2);   // 세기 = |F|², 가운데로 옮김
    for (y = 0; y < N; y++) for (x = 0; x < N; x++) {
      var j = ((y + h) % N) * N + ((x + h) % N);
      P[y * N + x] = re[j] * re[j] + im[j] * im[j];
    }
    for (var pass = 0; pass < 2; pass++) {   // [1 2 1] 흐림 두 번: 해는 점이 아니라 원판이라 줄기의 잔물결(사다리 무늬)이 실제론 뭉개짐
      var B = new Float32Array(n2);
      for (y = 0; y < N; y++) for (x = 1; x < N - 1; x++) B[y * N + x] = (P[y * N + x - 1] + 2 * P[y * N + x] + P[y * N + x + 1]) * 0.25;
      for (y = 1; y < N - 1; y++) for (x = 0; x < N; x++) P[y * N + x] = (B[(y - 1) * N + x] + 2 * B[y * N + x] + B[(y + 1) * N + x]) * 0.25;
    }
    // 파장별로 크기를 바꿔 더함(빨강일수록 크게) → 줄기 끝 무지갯빛
    var out = new Float32Array(n2 * 3), ws = [0, 0, 0], WL = 16;
    function g(l, c, w) { return Math.exp(-((l - c) / w) * ((l - c) / w)); }
    for (var l = 0; l < WL; l++) {
      var lam = 410 + 280 * l / (WL - 1), inv = 550 / lam, i2 = inv * inv;
      var wr = g(lam, 600, 40) + 0.25 * g(lam, 440, 20), wg = g(lam, 545, 42), wb = g(lam, 455, 30);
      ws[0] += wr; ws[1] += wg; ws[2] += wb;
      for (y = 0; y < N; y++) {
        var Y = clamp((y - h) * inv + h, 0, N - 1.001), yi = Math.floor(Y), ty = Y - yi;
        for (x = 0; x < N; x++) {
          var X = clamp((x - h) * inv + h, 0, N - 1.001), xi = Math.floor(X), tx = X - xi, o = yi * N + xi;
          var v = ((P[o] * (1 - tx) + P[o + 1] * tx) * (1 - ty) + (P[o + N] * (1 - tx) + P[o + N + 1] * tx) * ty) * i2, q = (y * N + x) * 3;
          out[q] += v * wr; out[q + 1] += v * wg; out[q + 2] += v * wb;
        }
      }
    }
    var mx = 0;
    for (y = 0; y < N; y++) for (x = 0; x < N; x++) {   // 텍스처 끝으로 갈수록 0(사각 경계 안 보이게)
      var rr2 = Math.sqrt((x - h) * (x - h) + (y - h) * (y - h)) / h, f = clamp((1 - rr2) / 0.5, 0, 1); f *= f;
      for (k = 0; k < 3; k++) { var q2 = (y * N + x) * 3 + k; out[q2] *= f / ws[k]; mx = Math.max(mx, out[q2]); }
    }
    var data = new Uint8Array(n2 * 4);
    for (i = 0; i < n2; i++) {
      for (k = 0; k < 3; k++) data[i * 4 + k] = Math.round(Math.pow(out[i * 3 + k] / mx, 0.2) * 255);
      data[i * 4 + 3] = 255;
    }
    var t = new T.DataTexture(data, N, N, T.RGBAFormat);
    t.magFilter = T.LinearFilter; t.minFilter = T.LinearMipmapLinearFilter; t.generateMipmaps = true;
    t.wrapS = t.wrapT = T.ClampToEdgeWrapping; t.needsUpdate = true;
    return (starTex[N] = t);
  }

  function buildStars(count, uniforms, glow, qp, mw, bandQ) {
    mw = mw || 1;
    var r = rng(4242), p = new Float32Array(count * 3), col = new Float32Array(count * 3), mag = new Float32Array(count);
    var band = bandQ || new T.Quaternion().setFromEuler(new T.Euler(1.05, 0.4, 0.2));
    var temps = ['#A9BEFF', '#D6E0FF', '#F4F5FA', '#FFEBD2', '#FFC995'];
    var c = new T.Color();
    for (var i = 0; i < count; i++) {
      var v;
      if (r() < (mw > 1 ? 0.55 : 0.38)) {
        var lon = r() * Math.PI * 2, lat = gauss(r) * (mw > 1 ? 0.085 : 0.12);
        v = new T.Vector3(Math.cos(lat) * Math.cos(lon), Math.sin(lat), Math.cos(lat) * Math.sin(lon)).applyQuaternion(band);
        mag[i] = Math.pow(r(), 4) * 0.8;
      } else {
        v = new T.Vector3(gauss(r), gauss(r), gauss(r)).normalize();
        mag[i] = Math.pow(r(), 3.2);
      }
      var R = 650 + r() * 250;
      p[i * 3] = v.x * R; p[i * 3 + 1] = v.y * R; p[i * 3 + 2] = v.z * R;
      var tp = r();
      c.set(temps[tp < 0.12 ? 0 : tp < 0.45 ? 1 : tp < 0.85 ? 2 : tp < 0.96 ? 3 : 4]);
      if (glow) c.convertSRGBToLinear();
      col[i * 3] = c.r; col[i * 3 + 1] = c.g; col[i * 3 + 2] = c.b;
    }
    var g = new T.BufferGeometry();
    g.setAttribute('position', new T.BufferAttribute(p, 3));
    g.setAttribute('aColor', new T.BufferAttribute(col, 3));
    g.setAttribute('aMag', new T.BufferAttribute(mag, 1));
    g.boundingSphere = new T.Sphere(new T.Vector3(), 1000);
    var s = new T.Points(g, new T.ShaderMaterial({ vertexShader: SVS, fragmentShader: SFS, uniforms: uniforms, transparent: true, depthWrite: false,
      blending: glow ? T.AdditiveBlending : T.NormalBlending }));
    s.frustumCulled = false; s.renderOrder = -10;
    if (glow && bandQ) {
      var bandInv = new T.Matrix3().setFromMatrix4(new T.Matrix4().makeRotationFromQuaternion(band.clone().invert()));
      var sky = new T.Mesh(new T.SphereGeometry(950, 64, 32), new T.ShaderMaterial({ vertexShader: SKY_VS, fragmentShader: SKY_FS, side: T.BackSide,
        transparent: true, depthWrite: false, blending: T.AdditiveBlending,
        uniforms: { uNoise: { value: getNoise() }, uBand: { value: bandInv }, uGain: { value: 0.07 }, uAmt: uniforms.uAmt } }));
      sky.renderOrder = -11; sky.frustumCulled = false; s.add(sky);
    } else if (glow) {
      // 은하수 띠: 아주 옅은 빛 구름 + 가운데 먼지 (빛 번짐 없이도 깊이가 생김)
      var emit = [], dust = [], rr = rng(31);
      var nE = Math.round(80 * qp * mw), nDu = Math.round(46 * qp * mw);
      for (var e = 0; e < nE; e++) {
        var lo = rr() * Math.PI * 2, la = gauss(rr) * 0.07;
        var pv = new T.Vector3(Math.cos(la) * Math.cos(lo), Math.sin(la), Math.cos(la) * Math.sin(lo)).applyQuaternion(band).multiplyScalar(720);
        emit.push({ p: pv, size: (60 + 80 * rr()) / Math.sqrt(mw), color: lin(rr() < 0.7 ? '#B8C3DE' : '#E3C9A8').multiplyScalar((0.018 + 0.03 * rr()) * Math.sqrt(mw)), alpha: 0.8, rot: rr() * 6.28, seed: [rr(), rr()] });
      }
      for (var d = 0; d < nDu; d++) {
        var lo2 = rr() * Math.PI * 2, la2 = gauss(rr) * 0.02;
        var pd = new T.Vector3(Math.cos(la2) * Math.cos(lo2), Math.sin(la2), Math.cos(la2) * Math.sin(lo2)).applyQuaternion(band).multiplyScalar(700);
        dust.push({ p: pd, size: 30 + 50 * rr(), color: new T.Color(0.003, 0.0025, 0.002), alpha: 0.55, rot: rr() * 6.28, seed: [rr(), rr()] });
      }
      s.add(makePuffs(emit, 'emit', uniforms));
      s.add(makePuffs(dust, 'dust', uniforms));
    }
    return s;
  }

  function makePuffs(list, mode, shared) {
    var n = list.length;
    var g = new T.InstancedBufferGeometry();
    g.setAttribute('position', new T.BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0]), 3));
    g.setIndex([0, 1, 2, 0, 2, 3]);
    var iPos = new Float32Array(n * 3), iSize = new Float32Array(n), iColor = new Float32Array(n * 3),
      iAlpha = new Float32Array(n), iSeed = new Float32Array(n * 2), iRot = new Float32Array(n);
    list.forEach(function (q, k) {
      iPos[k * 3] = q.p.x; iPos[k * 3 + 1] = q.p.y; iPos[k * 3 + 2] = q.p.z;
      iSize[k] = q.size; iColor[k * 3] = q.color.r; iColor[k * 3 + 1] = q.color.g; iColor[k * 3 + 2] = q.color.b;
      iAlpha[k] = q.alpha; iSeed[k * 2] = q.seed[0]; iSeed[k * 2 + 1] = q.seed[1]; iRot[k] = q.rot;
    });
    g.setAttribute('iPos', new T.InstancedBufferAttribute(iPos, 3));
    g.setAttribute('iSize', new T.InstancedBufferAttribute(iSize, 1));
    g.setAttribute('iColor', new T.InstancedBufferAttribute(iColor, 3));
    g.setAttribute('iAlpha', new T.InstancedBufferAttribute(iAlpha, 1));
    g.setAttribute('iSeed', new T.InstancedBufferAttribute(iSeed, 2));
    g.setAttribute('iRot', new T.InstancedBufferAttribute(iRot, 1));
    g.instanceCount = n;
    var mat = new T.ShaderMaterial({
      vertexShader: PUFF_VS, fragmentShader: PUFF_FS,
      uniforms: { uNoise: { value: getNoise() }, uTime: shared.uTime || { value: 0 }, uDim: mode === 'dust' ? { value: 1 } : (shared.uPuffDim || { value: 1 }) },
      transparent: true, depthWrite: false, blending: mode === 'dust' ? T.NormalBlending : T.AdditiveBlending
    });
    var mesh = new T.Mesh(g, mat);
    mesh.frustumCulled = false; mesh.renderOrder = mode === 'dust' ? 3 : 2;
    return mesh;
  }

  function lineMat(opacity, color) {
    return new T.LineBasicMaterial({ color: color == null ? LINE : color, transparent: true, opacity: opacity, depthWrite: false });
  }
  function circlePoints(radius, seg, plane) {
    var pts = [];
    for (var i = 0; i < seg; i++) {
      var a = i / seg * Math.PI * 2, c = Math.cos(a) * radius, s = Math.sin(a) * radius;
      pts.push(plane === 'xz' ? new T.Vector3(c, 0, s) : new T.Vector3(c, s, 0));
    }
    return pts;
  }
  function loop(pts, mat) { return new T.LineLoop(new T.BufferGeometry().setFromPoints(pts), mat); }
  function segs(arr, mat) {
    var g = new T.BufferGeometry();
    g.setAttribute('position', new T.Float32BufferAttribute(arr, 3));
    var o = new T.LineSegments(g, mat); o.frustumCulled = false; return o;
  }
  function dynSegs(count, mat) {
    var g = new T.BufferGeometry();
    g.setAttribute('position', new T.BufferAttribute(new Float32Array(Math.max(1, count) * 6), 3));
    g.setDrawRange(0, count * 2);
    var o = new T.LineSegments(g, mat); o.frustumCulled = false; return o;
  }
  function vxyz(v, a, o) { a[o] = v.x; a[o + 1] = v.y; a[o + 2] = v.z; }
  function breathe(o, mode, base) { o.userData.breath = mode; o.userData.base = base; return o; }

  function makeLabel(text, o) {
    o = o || {};
    var cvs = document.createElement('canvas');
    var sp = new T.Sprite(new T.SpriteMaterial({ transparent: true, depthTest: false, depthWrite: false, opacity: o.opacity == null ? 0.88 : o.opacity }));
    sp.renderOrder = 10;
    sp.center.set(o.align === 'left' ? 0 : o.align === 'right' ? 1 : 0.5, 0.5);
    sp.userData.baseOpacity = sp.material.opacity;
    if (o.layer) sp.layers.set(o.layer);
    function draw() {
      var px = 44, ctx = cvs.getContext('2d');
      var font = (o.weight || 500) + ' ' + px + 'px ' + (o.font || (o.mono ? FONT_MONO : FONT_SANS));
      ctx.font = font;
      var w = Math.ceil(ctx.measureText(text).width) + 24;
      cvs.width = w; cvs.height = Math.round(px * 1.5);
      ctx.font = font; ctx.fillStyle = o.color || TEXT1; ctx.textBaseline = 'middle';
      ctx.fillText(text, 12, cvs.height / 2 + 2);
      if (sp.material.map) sp.material.map.dispose();
      var tex = new T.CanvasTexture(cvs); tex.minFilter = T.LinearFilter; tex.generateMipmaps = false;
      sp.material.map = tex; sp.material.needsUpdate = true;
      var h = o.h || 2.4;
      sp.scale.set(h * cvs.width / cvs.height, h, 1);
    }
    draw();
    sp.userData.redraw = draw;
    return sp;
  }

  /* ---------- 장면 ---------- */
  function mount(canvas, stage, opts) {
    if (!T) throw new Error('three.js를 불러오지 못했어요');
    var V = Object.assign({}, VARIANTS[opts.variant] || VARIANTS.orbit);
    // 이름표 글꼴·굵기·크기: 앱이 정함(labelFont, labelWeights [보통, 강조], labelScale)
    var LF = opts.labelFont || null, LW = opts.labelWeights || null, LS = opts.labelScale || 1;
    function mkLabel(text, o) {
      o = Object.assign({}, o);
      if (LF && !o.mono) o.font = LF;
      if (LW) o.weight = (o.weight || 500) >= 600 ? LW[1] : LW[0];
      o.h = (o.h || 2.4) * LS;
      return makeLabel(text, o);
    }
    var glow = V.look === 'glow', layout = V.layout, isOrbit = layout === 'orbit', isSolar = layout === 'solar';
    var tuned = isSolar || layout === 'stars';   // 최종 두 모양: 자료 점 크기 상한·은하수·가까운 이름만
    var hasStars = layout !== 'strata' && layout !== 'sphere';
    var Q = QUALITY[opts.quality] || (glow ? QUALITY['보통'] : QUALITY['높음']);
    var reduced = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    var LBL = glow ? 1 : 0;   // 화려한 시안은 이름표를 빛 번짐 뒤에 따로 그림
    var cfg = {
      rev: opts.rev || 240, drift: opts.drift == null ? 0.5 : opts.drift, tint: opts.tint !== false,
      stars: hasStars ? (opts.stars == null ? (glow ? 0.8 : 0.7) : opts.stars) : 0,
      orbit: (isOrbit || isSolar) && opts.orbit !== false,
      planets: isOrbit && (glow || opts.planets !== false),
      bloom: opts.bloom == null ? 0.85 : opts.bloom
    };

    var renderer;
    try {
      renderer = new T.WebGLRenderer({ canvas: canvas, antialias: !glow, alpha: false, powerPreference: glow ? 'high-performance' : 'low-power' });
    } catch (e) { throw new Error('이 브라우저에서 WebGL을 쓸 수 없어요'); }
    var bg = glow ? lin('#03060D') : new T.Color(0x050A14);
    renderer.setClearColor(bg, 1);

    var scene = new T.Scene();
    var camera = new T.PerspectiveCamera(38, 1, 0.5, 2000);
    var pivot = new T.Group(), tilt = new T.Group(), spinner = new T.Group(), content = new T.Group();
    scene.add(pivot); pivot.add(tilt); tilt.add(spinner); spinner.add(content);
    tilt.rotation.z = V.tilt;
    var raycaster = new T.Raycaster();
    raycaster.layers.enableAll();

    var uniforms = {
      uTime: { value: 0 }, uDrift: { value: 0 }, uScale: { value: 800 }, uAnyHL: { value: 0 },
      uAccent: { value: glow ? lin(ACCENT).multiplyScalar(1.3) : new T.Color(ACCENT) }, uGlow: { value: glow ? 1 : 0 },
      uPuffDim: { value: 1 }, uStarDim: { value: 1 }, uItemGain: { value: 1 }, uItemSize: { value: 1 }, uMaxPt: { value: 1e4 }
    };

    /* 빛 번짐 파이프라인 */
    var post = glow ? makePost(renderer, scene, camera, Q, cfg.bloom) : null;

    /* 배경 별 */
    var starUniforms = { uPR: { value: 1 }, uAmt: { value: cfg.stars }, uHDR: { value: glow ? 1 : 0 }, uTime: uniforms.uTime };
    var starField = null;
    if (hasStars) {
      var bandQ = null;
      if (tuned) {   // 은하수가 뒤 위쪽을 비스듬히 지나가게
        var unPitch = new T.Quaternion().setFromAxisAngle(new T.Vector3(1, 0, 0), -V.pitch * 0.5);
        var bd = new T.Vector3(-0.55, 0.32, -0.8).normalize().applyQuaternion(unPitch), be = new T.Vector3(0.7, 0.06, -0.7).normalize().applyQuaternion(unPitch);
        bandQ = new T.Quaternion().setFromUnitVectors(new T.Vector3(0, 1, 0), bd.clone().cross(be).normalize());
      }
      starField = buildStars(glow ? Math.round((tuned ? 9000 : 7000) * Q.qp) : 2400, starUniforms, glow, Q.qp, tuned ? 3.2 : 1, bandQ);
      starField.visible = cfg.stars > 0.01; scene.add(starField);
    }

    var M = buildModel(opts.data, opts.density);
    if (layout === 'strata') layoutStrata(M);
    else if (layout === 'sphere') layoutSphere(M);
    else if (layout === 'galaxy') layoutGalaxy(M);
    else if (layout === 'stars') layoutStars(M);
    else if (layout === 'solar') { layoutSolar(M); V.dist = Math.max(110, solarFitDist((M.geo.Rmax + M.geo.extent) / 2, V.pitch)); V.maxDist = V.dist * 1.8; }
    else if (layout === 'nebula') layoutOrbit(M, 50, 7.5);
    else layoutOrbit(M, 46, 11.5);
    var N = M.items.length, CAP = N + 48;   // CAP: 다시 그리지 않고 새 자료를 더할 여유 자리(absorb)

    /* 자료 점 */
    var pos = new Float32Array(CAP * 3), aColor = new Float32Array(CAP * 3), aHL = new Float32Array(CAP),
      aVis = new Float32Array(CAP), aSize = new Float32Array(CAP), aType = new Float32Array(CAP), aPhase = new Float32Array(CAP), aMag = new Float32Array(CAP);
    M.items.forEach(function (it, i) {
      pos[i * 3] = it.posA.x; pos[i * 3 + 1] = it.posA.y; pos[i * 3 + 2] = it.posA.z;
      aVis[i] = 1; aSize[i] = TYPE_SIZE[it.type] * (it.synthetic ? 0.85 : 1); aType[i] = it.type; aPhase[i] = it.phase;
      aMag[i] = it.synthetic ? it.mag * 0.85 : it.mag;
    });
    function pointGeom(p, col, hl, vis, size, type, phase, mag) {
      var g = new T.BufferGeometry();
      g.setAttribute('position', new T.BufferAttribute(p, 3));
      g.setAttribute('aColor', new T.BufferAttribute(col, 3));
      g.setAttribute('aHL', new T.BufferAttribute(hl, 1));
      g.setAttribute('aVis', new T.BufferAttribute(vis, 1));
      g.setAttribute('aSize', new T.BufferAttribute(size, 1));
      g.setAttribute('aType', new T.BufferAttribute(type, 1));
      g.setAttribute('aPhase', new T.BufferAttribute(phase, 1));
      g.setAttribute('aMag', new T.BufferAttribute(mag, 1));
      g.boundingSphere = new T.Sphere(new T.Vector3(), 400);
      return g;
    }
    var geom = pointGeom(pos, aColor, aHL, aVis, aSize, aType, aPhase, aMag);
    geom.setDrawRange(0, N);
    var pmat = new T.ShaderMaterial({ vertexShader: VS, fragmentShader: FS, uniforms: uniforms, transparent: true, depthWrite: false,
      blending: glow ? T.AdditiveBlending : T.NormalBlending });
    var points = new T.Points(geom, pmat);
    points.frustumCulled = false; points.renderOrder = 5;
    content.add(points);

    function hue(ci) { return M.cats[ci] ? M.cats[ci].color : ci; }   // 분류마다 정해진 색 번호(지워도 다른 분류 색이 밀리지 않게)
    function catTint(ci) { return glow ? COSMIC[hue(ci) % COSMIC.length] : cfg.tint ? TINTS[hue(ci) % TINTS.length] : NEUTRAL; }
    var WHITE = glow ? lin('#F4F6FB') : new T.Color('#F4F6FB'), DIM = glow ? lin('#5E6A80') : new T.Color('#5E6A80');
    function applyColors() {
      var c = new T.Color();
      M.items.forEach(function (it, i) {
        c.set(catTint(it.cat));
        if (glow) { c.convertSRGBToLinear(); c.lerp(WHITE, tuned ? 0.1 + it.whiten * 0.7 : 0.3 + it.whiten * 1.6); }
        else if (isOrbit || isSolar || layout === 'stars') c.lerp(WHITE, it.whiten);
        if (it.synthetic) c.lerp(DIM, 0.35);
        aColor[i * 3] = c.r; aColor[i * 3 + 1] = c.g; aColor[i * 3 + 2] = c.b;
      });
      geom.attributes.aColor.needsUpdate = true;
    }
    applyColors();

    /* 장식·선 */
    var decor = new T.Group(); content.add(decor);
    var catTargets = [], subTargets = [];   // subTargets: 카테고리에 들어간 뒤 누를 수 있는 소분류(이름표·위성·작은 별)
    var catLabels = [], subLabels = [], breathers = [], billboards = [], timeOnly = [];
    var memberLines = null, memberMat = lineMat(0.05), memberBase = 0;
    // 묶음 선(곡 카드↔메모): 은하에서는 팔을 가로질러 긁힌 자국처럼 보여서 끔
    var bundleLines = null, bundleMat = lineMat(layout === 'galaxy' ? 0 : layout === 'solar' ? 0.07 : glow ? 0.12 : 0.2);
    var planetLight = { value: new T.Vector3() };
    var planets = [], moons = [], catRings = [], catSubLines = null, corona = null;
    var revF = 1, moonF = 1;   // 태양계: 공전 속도 배율 (대분류를 보고 있으면 0으로)

    if (layout === 'strata') buildStrataDecor();
    else if (layout === 'sphere') buildSphereDecor();
    else if (layout === 'nebula') buildNebulaDecor();
    else if (layout === 'galaxy') buildGalaxyDecor();
    else if (layout === 'stars') buildStarsDecor();
    else if (layout === 'solar') buildSolarDecor();
    else buildOrbitDecor();

    function pickSphere(c, i, radius) {
      var m = new T.Mesh(new T.SphereGeometry(radius, 12, 8), new T.MeshBasicMaterial());
      m.visible = false; m.position.copy(c.center); m.userData.cat = i;
      decor.add(m); catTargets.push(m);
    }
    function subLabelsFor(c) {
      c.subs.forEach(function (s) {
        s.label = mkLabel(s.name, { h: isSolar ? 0.8 : tuned ? 1.0 : 1.35, color: TEXT2, weight: 400, opacity: 0.8, layer: LBL });
        decor.add(s.label); subLabels.push(s.label);
        s.label.userData.sub = s.gid; subTargets.push(s.label);
      });
    }

    function starSprite(col, coreR, spread, coreGain, halo) {
      var size = coreR * spread * 2;
      var m = new T.Mesh(new T.PlaneGeometry(size, size), new T.ShaderMaterial({
        vertexShader: QVS, fragmentShader: STAR_FS, transparent: true, depthWrite: false, blending: T.AdditiveBlending,
        uniforms: { uColor: { value: col }, uCore: { value: 1 / spread }, uCoreGain: { value: coreGain }, uHalo: { value: halo }, uDim: uniforms.uStarDim } }));
      m.renderOrder = 4;
      return m;
    }
    function gapSeg(arr, a, b, ga, gb) {
      var d = b.clone().sub(a), L = d.length();
      if (L <= ga + gb) return;
      d.divideScalar(L);
      var p = a.clone().addScaledVector(d, ga), q = b.clone().addScaledVector(d, -gb);
      arr.push(p.x, p.y, p.z, q.x, q.y, q.z);
    }
    function makePlanet(body, col, i, bands) {
      var pm = new T.ShaderMaterial({ vertexShader: PVS, fragmentShader: PFS, uniforms: {
        uColor: { value: col }, uLight: planetLight, uNoise: { value: getNoise() }, uSeed: { value: i * 0.137 },
        uBands: { value: bands }, uGlow: { value: glow ? 1 : 0 } } });
      var planet = new T.Mesh(new T.SphereGeometry(body, 48, 24), pm);
      if (glow && body > 0.8) {
        planet.add(new T.Mesh(new T.SphereGeometry(body * 1.22, 48, 24), new T.ShaderMaterial({
          vertexShader: PVS, fragmentShader: AFS, side: T.BackSide, transparent: true, depthWrite: false, blending: T.AdditiveBlending,
          uniforms: { uColor: { value: col.clone().multiplyScalar(1.3) }, uLight: planetLight } })));
      }
      return planet;
    }

    /* A-1 별: 큰 별(대분류) — 작은 별(소분류)을 별자리 선으로 잇고, 둘레 별 무리가 자료 */
    function buildStarsDecor() {
      if (glow) addSun(1.6, false); else addCenter(1.15);
      uniforms.uItemGain.value = glow ? 0.45 : 1; uniforms.uItemSize.value = 0.7;
      var bearing = [], cons = [], WHITE_S = new T.Color(1, 1, 1);
      M.cats.forEach(function (c, i) {
        var col = glow ? lin(COSMIC[hue(i) % COSMIC.length]) : new T.Color(catTint(i));
        var coreR = 0.5 + 0.16 * Math.log10(c.items.length + 1);
        var st = breathe(starSprite(col, coreR, 5, glow ? 2.4 : 1.0, glow ? 0.5 : 1.0), 'scale', 1);
        st.position.copy(c.center); st.userData.cat = i; c.sprite = st;
        decor.add(st); billboards.push(st); breathers.push(st);
        gapSeg(bearing, new T.Vector3(), c.center, 5.2, coreR * 3);
        c.subs.forEach(function (s) {
          var sc = col.clone().lerp(WHITE_S, 0.3);
          var ss = starSprite(sc, 0.3, 4.5, glow ? 1.7 : 0.9, glow ? 0.3 : 0.75);
          ss.position.copy(s.center); decor.add(ss); billboards.push(ss); s.sprite = ss;
          var sh = new T.Mesh(new T.SphereGeometry(1.6, 10, 8), new T.MeshBasicMaterial());
          sh.visible = false; sh.position.copy(s.center); sh.userData.sub = s.gid; decor.add(sh); subTargets.push(sh);
          gapSeg(cons, c.center, s.center, coreR * 2.6, 1.0);
        });
        var lb = mkLabel(c.name, { h: 2.6, weight: 600, layer: LBL });
        lb.position.copy(c.center).add(new T.Vector3(0, coreR * 3 + 1.8, 0)); lb.userData.cat = i;
        decor.add(lb); catLabels.push(lb); catTargets.push(lb);
        pickSphere(c, i, 5.5);
        subLabelsFor(c);
      });
      decor.add(segs(bearing, lineMat(glow ? 0.05 : 0.06)));
      decor.add(segs(cons, lineMat(glow ? 0.15 : 0.2)));
      memberMat.opacity = memberBase = 0;
      placeSubDecor();
    }

    /* A-2 궤도 맞춤: 한 평면의 동심원 궤도 + 행성마다 기울어진 적도면의 위성 궤도 */
    var sunMesh, sunHalo, belt;   // 값은 위의 buildSolarDecor()가 넣음 — 여기서 '= null'을 주면 만든 해·띠를 지워 자전이 멈춰 있었음(12/03 고침)
    function trailLine(radius, col, base, trail, len) {
      var n = 256, p = new Float32Array((n + 1) * 3), a = new Float32Array(n + 1);
      for (var k = 0; k <= n; k++) { var t = k / n * Math.PI * 2; p[k * 3] = Math.cos(t) * radius; p[k * 3 + 2] = Math.sin(t) * radius; a[k] = t; }
      var g = new T.BufferGeometry();
      g.setAttribute('position', new T.BufferAttribute(p, 3)); g.setAttribute('aAng', new T.BufferAttribute(a, 1));
      var o = new T.Line(g, new T.ShaderMaterial({ vertexShader: TRAIL_VS, fragmentShader: TRAIL_FS, transparent: true, depthWrite: false, blending: T.AdditiveBlending,
        uniforms: { uAng: { value: 0 }, uColor: { value: col }, uBase: { value: base }, uTrail: { value: trail }, uLen: { value: len }, uDim: uniforms.uStarDim } }));
      o.frustumCulled = false;
      return o;
    }
    function solarBody(radius, col, seed, type, amb) {
      var m = new T.Mesh(new T.SphereGeometry(radius, 64, 32), new T.ShaderMaterial({ vertexShader: PVS, fragmentShader: SPFS, uniforms: {
        uColor: { value: col }, uLight: planetLight, uNoise: { value: getNoise() }, uSeed: { value: seed }, uType: { value: type }, uAmb: { value: amb } } }));
      if (glow && radius > 0.6) {
        m.add(new T.Mesh(new T.SphereGeometry(radius * 1.1, 48, 24), new T.ShaderMaterial({
          vertexShader: PVS, fragmentShader: AFS, side: T.BackSide, transparent: true, depthWrite: false, blending: T.AdditiveBlending,
          uniforms: { uColor: { value: col.clone().lerp(new T.Color(1, 1, 1), 0.2).multiplyScalar(1.1) }, uLight: planetLight } })));
      }
      return m;
    }
    /* 렌즈 플레어: 해가 화면 어디에 얼마나 크게 보이는지 + 행성에 가려진 정도. 갑자기 켜지고 꺼지지 않게 천천히 따라감 */
    var flareAmt = 0, _sw = new T.Vector3(), _sv = new T.Vector3(), _sp = new T.Vector3(), _pc = new T.Vector3(), _rd = new T.Vector3(), _cr = new T.Vector3(), _cu = new T.Vector3();
    function updateFlare(dt) {
      sunMesh.getWorldPosition(_sw);
      var Rw = sunMesh.geometry.parameters.radius * sunMesh.matrixWorld.getMaxScaleOnAxis();
      _sv.copy(_sw).applyMatrix4(camera.matrixWorldInverse);
      var goal = 0, x = 0.5, y = 0.5, r = 0.05;
      if (_sv.z < -Rw) {
        var depth = -_sv.z, th = Math.tan(camera.fov * Math.PI / 360);
        _sp.copy(_sw).project(camera); x = _sp.x * 0.5 + 0.5; y = _sp.y * 0.5 + 0.5;
        r = Rw / (depth * th) * 0.5;
        var edge = Math.min(x * camera.aspect, (1 - x) * camera.aspect, y, 1 - y);   // 세로 길이 단위
        goal = clamp((edge + r * 0.5) / (r + 0.06), 0, 1) * (1 - clamp((r - 0.3) / 0.2, 0, 1));   // 화면 밖·해가 화면을 거의 채움 → 끔
        if (goal > 0) {   // 해 가운데와 둘레 네 점 중 행성에 안 가린 비율
          var cp = camera.getWorldPosition(_cw), seen = 0;
          _cr.setFromMatrixColumn(camera.matrixWorld, 0); _cu.setFromMatrixColumn(camera.matrixWorld, 1);
          for (var k = 0; k < 5; k++) {
            var ox = k === 1 ? 0.6 : k === 2 ? -0.6 : 0, oy = k === 3 ? 0.6 : k === 4 ? -0.6 : 0;
            _rd.copy(_sw).addScaledVector(_cr, ox * Rw).addScaledVector(_cu, oy * Rw).sub(cp);
            var len = _rd.length(); _rd.divideScalar(len);
            var hit = planets.some(function (p) {
              if (!p.visible) return false;
              p.getWorldPosition(_pc); var pr = p.geometry.parameters.radius * p.matrixWorld.getMaxScaleOnAxis();
              _pc.sub(cp); var tc = _pc.dot(_rd);
              return tc > 0 && tc < len && _pc.lengthSq() - tc * tc < pr * pr;
            });
            if (!hit) seen++;
          }
          goal *= seen / 5;
        }
      }
      var hk = clamp((r - 0.06) / 0.2, 0, 1);
      var hot = 1 - hk * hk * (3 - 2 * hk);
      sunMesh.material.uniforms.uHot.value = hot;   // 해가 작게 보일수록 가운데를 하얗게
      if (sunHalo) sunHalo.material.uniforms.uGain.value = 1.5 * (0.2 + 0.8 * hot);   // 크게 확대하면 필터 끼운 해 사진처럼 둘레 빛을 줄임
      flareAmt += (goal - flareAmt) * (1 - Math.exp(-dt * 10));
      post.flare(x, y, r, flareAmt);
    }
    function addSun(R, withDisk) {
      R = R || 3.8; var k = glow ? 1 : 0;
      sunMesh = new T.Mesh(new T.SphereGeometry(R, 96, 48), new T.ShaderMaterial({ vertexShader: PVS, fragmentShader: SUN_FS,
        extensions: { derivatives: true },   // fwidth: 화면에서 작을 땐 쌀알 무늬를 줄임
        uniforms: { uNoise: { value: getNoise() }, uTime: uniforms.uTime, uGain: { value: glow ? 1.6 : 1.45 }, uCells: { value: Q.qp >= 0.8 ? 1 : 0 }, uHot: { value: 0 } } }));
      decor.add(sunMesh);
      var uR = 0.11, span = R / uR;
      var halo = new T.Mesh(new T.PlaneGeometry(span * 2, span * 2), new T.ShaderMaterial({ vertexShader: QVS, fragmentShader: SUNGLOW_FS,
        transparent: true, depthWrite: false, blending: T.AdditiveBlending,
        uniforms: { uNoise: { value: getNoise() }, uTime: uniforms.uTime, uR: { value: uR }, uGain: { value: glow ? 1.5 : 0.85 } } }));
      halo.renderOrder = 1; decor.add(halo); billboards.push(halo); sunHalo = halo;
      var DR = withDisk === false ? 0 : M.geo.extent;
      var disk = new T.Mesh(new T.PlaneGeometry(DR * 2, DR * 2), new T.ShaderMaterial({ vertexShader: QVS, fragmentShader: DISK_FS,
        transparent: true, depthWrite: false, blending: T.AdditiveBlending, side: T.DoubleSide,
        uniforms: { uNoise: { value: getNoise() }, uR: { value: DR }, uGain: { value: glow ? 0.12 : 0.25 } } }));
      disk.rotation.x = -Math.PI / 2; disk.renderOrder = 0; if (DR > 0) decor.add(disk);
      if (!glow) {   // 차분한 모습에만 나침반 고리
        var cr = R * 1.55, compass = new T.Group(), tk = [];
        compass.add(loop(circlePoints(cr, 128), lineMat(0.3)));
        for (var q = 0; q < 4; q++) { var an = q * Math.PI / 2; tk.push(Math.cos(an) * cr, Math.sin(an) * cr, 0, Math.cos(an) * (cr + 1.4), Math.sin(an) * (cr + 1.4), 0); }
        compass.add(segs(tk, lineMat(0.3)));
        decor.add(compass); billboards.push(compass);
      }
      return k;
    }
    function buildSolarDecor() {
      addSun();
      uniforms.uItemGain.value = glow ? 0.38 : 1; uniforms.uItemSize.value = 0.62;
      var WH = glow ? lin('#FFFFFF') : new T.Color('#FFFFFF');
      M.cats.forEach(function (c, i) {
        var col = glow ? lin(COSMIC[hue(i) % COSMIC.length]) : new T.Color(catTint(i));
        var tcol = col.clone().lerp(WH, 0.35);
        c.trail = trailLine(c.orbitR, tcol, glow ? 0.05 : 0.1, glow ? 0.7 : 0.45, 0.75);
        c.trail.userData.cat = i; decor.add(c.trail);
        var sys = new T.Group(); sys.quaternion.copy(c.q); c.sys = sys; decor.add(sys);
        var planet = solarBody(c.body, col, 0.13 + i * 0.217, c.ptype, glow ? 0.012 : 0.06);
        planet.userData.cat = i; sys.add(planet); planets.push(planet);
        var hit = new T.Mesh(new T.SphereGeometry(c.sysR * 0.85, 12, 8), new T.MeshBasicMaterial());   // 누르기 쉽게 행성계 전체를 넓게
        hit.visible = false; hit.userData.cat = i; sys.add(hit); catTargets.push(hit);
        if (c.ring) {
          var rcol = col.clone().lerp(glow ? lin('#E9DCC4') : new T.Color('#E9DCC4'), 0.6);
          var rm = new T.Mesh(new T.RingGeometry(c.ring.a, c.ring.b, 192, 1), new T.ShaderMaterial({ vertexShader: RING_VS, fragmentShader: RING_FS,
            transparent: true, depthWrite: false, side: T.DoubleSide,
            uniforms: { uNoise: { value: getNoise() }, uColor: { value: rcol }, uIn: { value: c.ring.a }, uOut: { value: c.ring.b }, uSeed: { value: 0.37 },
              uLight: planetLight, uGain: { value: glow ? 0.9 : 0.85 } } }));
          rm.rotation.x = -Math.PI / 2; rm.renderOrder = 3; sys.add(rm);
        }
        var moonCol = col.clone().lerp(glow ? lin('#B9BDC6') : new T.Color('#B9BDC6'), 0.7);
        c.subs.forEach(function (s, j) {
          s.trail = trailLine(s.band, moonCol.clone().lerp(WH, 0.2), glow ? 0.018 : 0.05, glow ? 0.4 : 0.32, 1.5);
          sys.add(s.trail);
          var moon = solarBody(0.16 + 0.035 * Math.cbrt(s.items.length), moonCol, 0.71 + i * 0.3 + j * 0.11, 1, glow ? 0.03 : 0.08);
          decor.add(moon); s.moon = moon; moons.push(moon);
          var mh = new T.Mesh(new T.SphereGeometry(0.9, 10, 8), new T.MeshBasicMaterial());   // 위성을 누르기 쉽게
          mh.visible = false; mh.userData.sub = s.gid; moon.add(mh); subTargets.push(mh);
        });
        var lb = mkLabel(c.name, { h: 2.3, weight: 600, layer: LBL });
        lb.userData.cat = i;
        decor.add(lb); catLabels.push(lb);
        catTargets.push(planet, lb);
        subLabelsFor(c);
      });
      if (M.belt) {   // 소행성대: 자료가 아닌 장식. 어둡고 작은 알갱이
        var nB = Math.round(2600 * Q.qp), rb = rng(404), k = 0;
        var bp = new Float32Array(nB * 3), bc = new Float32Array(nB * 3), bs = new Float32Array(nB), bph = new Float32Array(nB),
          bm = new Float32Array(nB), bz = new Float32Array(nB), bv = new Float32Array(nB), bt = new Float32Array(nB);
        var rock = glow ? lin('#A89884') : new T.Color('#8A8579');
        for (k = 0; k < nB; k++) {
          var rad = M.belt.a + (M.belt.b - M.belt.a) * clamp(0.5 + gauss(rb) * 0.2, 0, 1), th = rb() * Math.PI * 2;
          bp[k * 3] = Math.cos(th) * rad; bp[k * 3 + 1] = gauss(rb) * 0.22; bp[k * 3 + 2] = Math.sin(th) * rad;
          var sh = 0.3 + 0.35 * rb(); bc[k * 3] = rock.r * sh; bc[k * 3 + 1] = rock.g * sh; bc[k * 3 + 2] = rock.b * sh;
          bs[k] = 0.25 + 0.25 * rb(); bph[k] = rb(); bm[k] = 0.55 + 0.25 * rb(); bv[k] = 1; bt[k] = 2;
        }
        belt = new T.Points(pointGeom(bp, bc, bz, bv, bs, bt, bph, bm), pmat);
        belt.frustumCulled = false; belt.renderOrder = 4; decor.add(belt);
        M.belt.rel = (M.belt.a + M.belt.b) / 2 / M.geo.Rmax;
      }
      memberMat.opacity = memberBase = 0;
      placeSolarDecor();
      placeSubDecor();
    }
    function placeSolarDecor() {
      M.cats.forEach(function (c, i) {
        c.sys.position.copy(c.center);
        c.trail.material.uniforms.uAng.value = c.ang;
        catLabels[i].position.copy(c.center).add(new T.Vector3(0, c.body + (c.ring ? 1.6 : 2.0), 0));
      });
      M.subs.forEach(function (s) {
        if (s.moon) s.moon.position.copy(s.center);
        if (s.trail) s.trail.material.uniforms.uAng.value = s.ang;
      });
    }

    function addCenter(k) {
      // 가운데: 작은 별 + 나침반 고리 (k = 크기 배율)
      k = k || 1;
      if (glow) {
        decor.add(new T.Mesh(new T.SphereGeometry(1.5 * k, 32, 16), new T.MeshBasicMaterial({ color: new T.Color(7.0, 5.8, 4.4) })));
        corona = new T.Mesh(new T.PlaneGeometry(22 * k, 22 * k), new T.ShaderMaterial({
          vertexShader: QVS, fragmentShader: CFS, transparent: true, depthWrite: false, blending: T.AdditiveBlending,
          uniforms: { uNoise: { value: getNoise() }, uTime: uniforms.uTime, uColor: { value: new T.Color(1.5, 1.08, 0.7) } }
        }));
        corona.renderOrder = 1; decor.add(corona); billboards.push(corona);
      } else {
        decor.add(new T.Mesh(new T.SphereGeometry(0.85 * k, 24, 12), new T.MeshBasicMaterial({ color: 0xFFF1DC })));
        if (!isOrbit) {
          var halo = breathe(starSprite(new T.Color('#FFE2B8'), 0.85 * k, 6, 0, 0.9), 'scale', 1);
          decor.add(halo); billboards.push(halo); breathers.push(halo);
        }
      }
      var cr = (glow ? 4.4 : 2.6) * k, compass = new T.Group(), tk = [];
      compass.add(loop(circlePoints(cr, 96), lineMat(glow ? 0.3 : 0.38)));
      for (var q = 0; q < 4; q++) {
        var ang = q * Math.PI / 2;
        tk.push(Math.cos(ang) * cr, Math.sin(ang) * cr, 0, Math.cos(ang) * (cr + k), Math.sin(ang) * (cr + k), 0);
      }
      compass.add(segs(tk, lineMat(glow ? 0.3 : 0.38)));
      decor.add(compass); billboards.push(compass);
    }

    function buildOrbitDecor() {
      var arr = [];
      M.cats.forEach(function (c) { arr.push(0, 0, 0, c.center.x, c.center.y, c.center.z); });
      decor.add(segs(arr, lineMat(glow ? 0.045 : 0.06)));
      addCenter(1);
      // 행성(대분류) → 위성(소분류) 선: 위성이 돌면 같이 움직임
      var nCS = 0;
      M.cats.forEach(function (c) { nCS += c.subs.length; });
      catSubLines = dynSegs(nCS, lineMat(glow ? 0.06 : 0.08)); decor.add(catSubLines);
      M.cats.forEach(function (c, i) {
        c.body = (1.3 + 0.9 * Math.log10(c.items.length + 1)) * (glow ? 1.15 : 1);
        var col = glow ? lin(COSMIC[hue(i) % COSMIC.length]) : new T.Color(catTint(i));
        var pm = new T.ShaderMaterial({ vertexShader: PVS, fragmentShader: PFS, uniforms: {
          uColor: { value: col }, uLight: planetLight, uNoise: { value: getNoise() }, uSeed: { value: i * 0.137 },
          uBands: { value: glow ? 1 : 0 }, uGlow: { value: glow ? 1 : 0 } } });
        var planet = new T.Mesh(new T.SphereGeometry(c.body, 48, 24), pm);
        planet.position.copy(c.center); planet.rotation.z = 0.25 * (i % 3 - 1); planet.userData.cat = i;
        if (glow) {
          var atm = new T.Mesh(new T.SphereGeometry(c.body * 1.22, 48, 24), new T.ShaderMaterial({
            vertexShader: PVS, fragmentShader: AFS, side: T.BackSide, transparent: true, depthWrite: false, blending: T.AdditiveBlending,
            uniforms: { uColor: { value: col.clone().multiplyScalar(1.3) }, uLight: planetLight } }));
          planet.add(atm);
        }
        decor.add(planet); planets.push(planet);
        var ring = breathe(loop(circlePoints(7.2, 96), lineMat(0.42)), 'scale', 1);
        ring.position.copy(c.center); ring.userData.cat = i;
        decor.add(ring); billboards.push(ring); breathers.push(ring); catRings.push(ring);
        if (c.orbit) {
          var op = [];
          for (var k = 0; k < 160; k++) {
            var a = k / 160 * Math.PI * 2;
            op.push(c.orbit.c.clone().addScaledVector(c.orbit.t1, Math.cos(a) * c.orbit.rs).addScaledVector(c.orbit.t2, Math.sin(a) * c.orbit.rs));
          }
          var orb = breathe(loop(op, lineMat(glow ? 0.15 : 0.2)), 'opacity', glow ? 0.15 : 0.2);
          decor.add(orb); breathers.push(orb);
        }
        var lb = mkLabel(c.name, { h: 2.6, weight: 600, layer: LBL });
        lb.userData.cat = i;
        decor.add(lb); catLabels.push(lb);
        catTargets.push(planet, ring, lb);
        c.subs.forEach(function (s) {
          if (c.subs.length > 1) {
            s.ring = loop(circlePoints(s.radius + 0.9, 64), lineMat(glow ? 0.09 : 0.13));
            decor.add(s.ring); billboards.push(s.ring);
          }
        });
        subLabelsFor(c);
      });
      memberMat.opacity = memberBase = glow ? 0.03 : 0.045;
      applyPlanets();
      placeSubDecor();
    }

    function buildNebulaDecor() {
      var r = rng(515), emit = [], dust = [], qp = Q.qp;
      M.cats.forEach(function (c, i) {
        var base = lin(COSMIC[hue(i) % COSMIC.length]), alt = lin(COSMIC[(hue(i) + 2) % COSMIC.length]);
        var nE = Math.round(34 * qp), nD = Math.round(14 * qp), k;
        for (k = 0; k < nE; k++) {
          var off = new T.Vector3(gauss(r), gauss(r) * 0.8, gauss(r)).multiplyScalar(6.0);
          emit.push({ p: c.center.clone().add(off), size: 7 + 9 * r(), color: base.clone().lerp(alt, r() * 0.35).multiplyScalar(0.10 + 0.2 * r()),
            alpha: 0.55 + 0.4 * r(), rot: r() * 6.28, seed: [r(), r()] });
        }
        var dd = new T.Vector3(gauss(r), gauss(r), gauss(r)).normalize();
        for (k = 0; k < nD; k++) {
          var off2 = dd.clone().multiplyScalar(4 + 5 * r()).add(new T.Vector3(gauss(r), gauss(r), gauss(r)).multiplyScalar(3.5));
          dust.push({ p: c.center.clone().add(off2), size: 6 + 8 * r(), color: new T.Color(0.006, 0.004, 0.003), alpha: 0.5 + 0.35 * r(), rot: r() * 6.28, seed: [r(), r()] });
        }
        c.subs.forEach(function (s) {
          for (var m = 0; m < 3; m++) {
            emit.push({ p: s.center.clone().add(ball(r, 1.5)), size: 2.5 + 3 * r(),
              color: base.clone().lerp(new T.Color(1, 1, 1), 0.35).multiplyScalar(0.26 + 0.2 * r()), alpha: 0.8, rot: r() * 6.28, seed: [r(), r()] });
          }
        });
        var lb = mkLabel(c.name, { h: 2.8, weight: 600, layer: LBL });
        lb.position.copy(c.center).add(new T.Vector3(0, 13, 0)); lb.userData.cat = i;
        decor.add(lb); catLabels.push(lb); catTargets.push(lb);
        pickSphere(c, i, 9);
        subLabelsFor(c);
      });
      decor.add(makePuffs(emit, 'emit', uniforms));
      decor.add(makePuffs(dust, 'dust', uniforms));
      memberMat.opacity = memberBase = 0;
      placeSubDecor();
    }

    function buildGalaxyDecor() {
      var r = rng(808), G = M.geo, emit = [], dust = [], qp = Q.qp, nC = M.cats.length;
      // 장식 별: 가운데 부풀어 오른 곳(오래된 노란 별) + 팔(젊은 푸른 별)
      var nB = Math.round(3200 * qp), nDk = Math.round(7000 * qp), total = nB + nDk, k = 0;
      var dp = new Float32Array(total * 3), dc = new Float32Array(total * 3), dsz = new Float32Array(total),
        dph = new Float32Array(total), dm = new Float32Array(total), dz = new Float32Array(total), dv = new Float32Array(total), dt0 = new Float32Array(total);
      var oldC = [lin('#FFE3B8'), lin('#FFD49A'), lin('#FFF2DE')], youngC = [lin('#BFD3FF'), lin('#E6EEFF'), lin('#9FBBFF')];
      function put(x, y, z, col, size, mag) {
        dp[k * 3] = x; dp[k * 3 + 1] = y; dp[k * 3 + 2] = z;
        dc[k * 3] = col.r * 0.8; dc[k * 3 + 1] = col.g * 0.8; dc[k * 3 + 2] = col.b * 0.8;
        dsz[k] = size; dph[k] = r(); dm[k] = mag; dv[k] = 1; k++;
      }
      for (var b = 0; b < nB; b++) put(gauss(r) * 6.5, gauss(r) * 2.2, gauss(r) * 6.5, oldC[Math.floor(r() * 3)], 0.3 + 0.3 * r(), 0.6 + 0.26 * Math.pow(r(), 3));
      for (var d = 0; d < nDk; d++) {
        var rr = G.r0 * 0.6 + (-Math.log(1 - r() * 0.97)) * 16;
        if (rr > G.R1 + 8) rr = G.R1 * r();
        var arm = Math.floor(r() * nC), inArm = r() < 0.72;
        var th = G.armTheta(arm, Math.max(rr, 1)) + (inArm ? gauss(r) * 0.2 : r() * 6.283);
        put(rr * Math.cos(th), gauss(r) * (0.45 + 0.02 * rr), rr * Math.sin(th), inArm ? youngC[Math.floor(r() * 3)] : oldC[Math.floor(r() * 3)], 0.26 + 0.3 * r(), 0.7 + 0.3 * Math.pow(r(), 4));
      }
      var dg = pointGeom(dp, dc, dz, dv, dsz, dz, dph, dm);
      var dpts = new T.Points(dg, pmat); dpts.frustumCulled = false; dpts.renderOrder = 4;
      decor.add(dpts);
      // 가운데 빛
      emit.push({ p: new T.Vector3(), size: 30, color: lin('#FFD9A8').multiplyScalar(0.6), alpha: 0.9, rot: 0, seed: [0.1, 0.2] });
      emit.push({ p: new T.Vector3(), size: 12, color: lin('#FFE9CC').multiplyScalar(1.1), alpha: 1.0, rot: 1, seed: [0.5, 0.3] });
      M.cats.forEach(function (c, i) {
        var base = lin(COSMIC[hue(i) % COSMIC.length]);
        for (var rr2 = G.r0 + 2; rr2 < G.R1; rr2 += 3.2 / qp) {
          var p = G.armPoint(i, rr2).add(new T.Vector3(gauss(r) * 1.2, gauss(r) * 0.4, gauss(r) * 1.2));
          emit.push({ p: p, size: 7 + 5 * r(), color: lin('#9FB7E8').lerp(base, 0.35).multiplyScalar(0.06 + 0.06 * r()), alpha: 0.6, rot: r() * 6.28, seed: [r(), r()] });
          dust.push({ p: G.armPoint(i, rr2, -0.14).add(new T.Vector3(0, gauss(r) * 0.2, 0)), size: 3.5 + 3 * r(), color: new T.Color(0.005, 0.0035, 0.0025),
            alpha: 0.5 + 0.3 * r(), rot: r() * 6.28, seed: [r(), r()] });
        }
        c.subs.forEach(function (s) {
          emit.push({ p: s.center.clone(), size: 3 + 2.5 * r(), color: lin('#E8A08C').lerp(base, 0.3).multiplyScalar(0.32), alpha: 0.85, rot: r() * 6.28, seed: [r(), r()] });
        });
        var lb = mkLabel(c.name, { h: 2.6, weight: 600, layer: LBL });
        lb.position.copy(G.armPoint(i, G.R1 + 6)).add(new T.Vector3(0, 1.5, 0)); lb.userData.cat = i;
        decor.add(lb); catLabels.push(lb); catTargets.push(lb);
        pickSphere(c, i, 6);
        subLabelsFor(c);
      });
      decor.add(makePuffs(emit, 'emit', uniforms));
      decor.add(makePuffs(dust, 'dust', uniforms));
      memberMat.opacity = memberBase = 0;
      placeSubDecor();
    }

    function buildStrataDecor() {
      var G = M.geo, W = G.W, D = G.D;
      var spine = [-W / 2 - 4, M.cats[0].center.y + 3, -D / 2, -W / 2 - 4, M.cats[M.cats.length - 1].center.y - 3, -D / 2];
      decor.add(segs(spine, lineMat(0.18)));
      M.cats.forEach(function (c, i) {
        var y = c.center.y;
        var rect = loop([new T.Vector3(-W / 2, y, -D / 2), new T.Vector3(W / 2, y, -D / 2), new T.Vector3(W / 2, y, D / 2), new T.Vector3(-W / 2, y, D / 2)], lineMat(0.22));
        rect.userData.cat = i; decor.add(rect); breathers.push(breathe(rect, 'opacity', 0.22));
        decor.add(segs([-W / 2 - 4, y, -D / 2, -W / 2, y, -D / 2], lineMat(0.22)));
        var dots = [];
        for (var x = -W / 2 + 4; x < W / 2; x += 4) for (var z = -D / 2 + 4; z < D / 2; z += 4) dots.push(x, y, z);
        var dg = new T.BufferGeometry(); dg.setAttribute('position', new T.Float32BufferAttribute(dots, 3));
        decor.add(new T.Points(dg, new T.PointsMaterial({ color: 0x7D8AA3, size: 1.4, sizeAttenuation: false, transparent: true, opacity: 0.16, depthWrite: false })));
        var lb = mkLabel(c.name, { h: 2.4, weight: 600, align: 'right' });
        lb.position.set(-W / 2 - 5.5, y, -D / 2); lb.userData.cat = i;
        decor.add(lb); catLabels.push(lb); catTargets.push(lb);
        c.subs.forEach(function (s) {
          var hw = 1.4;
          decor.add(loop([new T.Vector3(s.center.x - hw, y, -hw), new T.Vector3(s.center.x + hw, y, -hw), new T.Vector3(s.center.x + hw, y, hw), new T.Vector3(s.center.x - hw, y, hw)], lineMat(0.3)));
          var sl = mkLabel(s.name, { h: 1.3, color: TEXT2, weight: 400, opacity: 0.8 });
          sl.position.set(s.center.x, y + 0.2, D / 2 + 2.6); decor.add(sl); subLabels.push(sl);
        });
      });
      var by = M.cats[M.cats.length - 1].center.y - 0.2;
      var t1 = mkLabel('최근', { h: 1.6, color: TEXT2, mono: true, align: 'left', opacity: 0 });
      t1.position.set(W / 2 + 2, by, D / 2 - 1.5); decor.add(t1); timeOnly.push(t1);
      var t2 = mkLabel('오래전', { h: 1.6, color: TEXT2, mono: true, align: 'left', opacity: 0 });
      t2.position.set(W / 2 + 2, by, -D / 2 + 1.5); decor.add(t2); timeOnly.push(t2);
      var axis = segs([W / 2 + 1, by, D / 2 - 1.5, W / 2 + 1, by, -D / 2 + 1.5], lineMat(0)); decor.add(axis); timeOnly.push(axis);
      memberMat.opacity = memberBase = 0;
    }

    function buildSphereDecor() {
      var R = M.geo.R, i, k;
      var grat = lineMat(0.06);
      for (i = 0; i < 6; i++) {
        var m = loop(circlePoints(R, 128, 'xy'), grat); m.rotation.y = i * Math.PI / 6; decor.add(m);
      }
      [-60, -30, 30, 60].forEach(function (deg) {
        var lat = deg * Math.PI / 180;
        var p = loop(circlePoints(R * Math.cos(lat), 128, 'xz'), grat); p.position.y = R * Math.sin(lat); decor.add(p);
      });
      decor.add(loop(circlePoints(R, 160, 'xz'), lineMat(0.14)));
      decor.add(segs([0, -R * 1.38, 0, 0, R * 1.38, 0], lineMat(0.16)));
      var ringR = R * 1.18;
      var ring = loop(circlePoints(ringR, 180, 'xz'), lineMat(0.32)); decor.add(ring); breathers.push(breathe(ring, 'opacity', 0.3));
      var ticks = [];
      for (k = 0; k < 72; k++) {
        var ang = k / 72 * Math.PI * 2, len = k % 6 === 0 ? 1.8 : 0.7;
        ticks.push(ringR * Math.sin(ang), 0, ringR * Math.cos(ang), (ringR + len) * Math.sin(ang), 0, (ringR + len) * Math.cos(ang));
      }
      decor.add(segs(ticks, lineMat(0.24)));
      var bounds = [];
      M.cats.forEach(function (c, ci) {
        for (k = 0; k < 40; k++) {
          var l1 = -1.2 + 2.4 * k / 40, l2 = -1.2 + 2.4 * (k + 1) / 40;
          var p1 = sph(R * 1.002, l1, c.lon0), p2 = sph(R * 1.002, l2, c.lon0);
          bounds.push(p1.x, p1.y, p1.z, p2.x, p2.y, p2.z);
        }
        var lb = mkLabel(c.name, { h: 2.5, weight: 600 });
        lb.position.copy(sph(R * 1.34, 0.05, c.lonC)); lb.userData.cat = ci;
        decor.add(lb); catLabels.push(lb); catTargets.push(lb);
        c.subs.forEach(function (s) {
          var sl = mkLabel(s.name, { h: 1.3, color: TEXT2, weight: 400, opacity: 0.8 });
          sl.position.copy(sph(R * 1.05, 1.06, s.lonC)); decor.add(sl); subLabels.push(sl);
        });
      });
      decor.add(segs(bounds, lineMat(0.16)));
      memberMat.opacity = memberBase = 0;
    }

    function applyPlanets() {
      M.cats.forEach(function (c, i) {
        if (!planets[i]) return;
        planets[i].visible = cfg.planets;
        catRings[i].visible = !cfg.planets;
        catLabels[i].position.copy(c.center).add(new T.Vector3(0, cfg.planets ? c.body + 2.4 : 9.2, 0));
      });
    }
    function placeSubDecor() {
      M.subs.forEach(function (s) {
        if (s.ring) s.ring.position.copy(s.center);
        if (s.label) s.label.position.copy(s.center).add(new T.Vector3(0, s.labelLift != null ? s.labelLift : (s.radius || 2) + 2.2, 0));
      });
      if (catSubLines) {
        var a = catSubLines.geometry.attributes.position.array, o = 0;
        M.cats.forEach(function (c) { c.subs.forEach(function (s) { vxyz(c.center, a, o); vxyz(s.center, a, o + 3); o += 6; }); });
        catSubLines.geometry.attributes.position.needsUpdate = true;
      }
    }
    function orbitApply() {
      M.subs.forEach(function (s) {
        if (!s.orb) return;
        s.center.copy(s.orb.c).addScaledVector(s.orb.t1, Math.cos(s.orb.a) * s.orb.rs).addScaledVector(s.orb.t2, Math.sin(s.orb.a) * s.orb.rs);
      });
      M.items.forEach(function (it) { if (it.offA) it.posA.copy(M.subs[it.sub].center).add(it.offA); });
    }

    /* 소속 선·묶음 선·검색 선·관련 선 */
    var searchMat = lineMat(0.6, glow ? lin(ACCENT).multiplyScalar(1.4).getHex() : new T.Color(ACCENT).getHex());
    if (glow) searchMat.color = lin(ACCENT).multiplyScalar(1.4);
    var relMat = new T.LineDashedMaterial({ color: LINE, transparent: true, opacity: 0.6, dashSize: 0.6, gapSize: 0.45, depthWrite: false });
    var searchLines = null, relLines = null, searchOrder = [];
    function P(i) { return [pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]]; }
    function ixyz(i, a, o) { a[o] = pos[i * 3]; a[o + 1] = pos[i * 3 + 1]; a[o + 2] = pos[i * 3 + 2]; }
    if (memberMat.opacity > 0) { memberLines = dynSegs(CAP, memberMat); memberLines.geometry.setDrawRange(0, N * 2); content.add(memberLines); }
    if (M.bundles.length && bundleMat.opacity > 0) { bundleLines = dynSegs(M.bundles.length, bundleMat); content.add(bundleLines); }
    function updateLines() {
      var a, k;
      if (memberLines) {
        a = memberLines.geometry.attributes.position.array;
        for (k = 0; k < N; k++) { vxyz(M.subs[M.items[k].sub].center, a, k * 6); ixyz(k, a, k * 6 + 3); }
        memberLines.geometry.attributes.position.needsUpdate = true;
      }
      if (bundleLines) {
        a = bundleLines.geometry.attributes.position.array;
        M.bundles.forEach(function (pr, j) { ixyz(pr[0], a, j * 6); ixyz(pr[1], a, j * 6 + 3); });
        bundleLines.geometry.attributes.position.needsUpdate = true;
      }
      if (searchLines) {
        a = searchLines.geometry.attributes.position.array;
        for (k = 1; k < searchOrder.length; k++) { ixyz(searchOrder[k - 1], a, (k - 1) * 6); ixyz(searchOrder[k], a, (k - 1) * 6 + 3); }
        searchLines.geometry.attributes.position.needsUpdate = true;
      }
      if (relLines) {
        a = relLines.geometry.attributes.position.array;
        M.items[selected].related.forEach(function (j, m) { ixyz(selected, a, m * 6); ixyz(j, a, m * 6 + 3); });
        relLines.geometry.attributes.position.needsUpdate = true;
        relLines.computeLineDistances();
      }
    }
    function rebuildLines() {
      if (searchLines) { content.remove(searchLines); searchLines.geometry.dispose(); searchLines = null; }
      if (searchOrder.length > 1) { searchLines = dynSegs(searchOrder.length - 1, searchMat); searchLines.renderOrder = 6; content.add(searchLines); }
      if (relLines) { content.remove(relLines); relLines.geometry.dispose(); relLines = null; }
      if (selected != null && M.items[selected].related.length) { relLines = dynSegs(M.items[selected].related.length, relMat); content.add(relLines); }
      updateLines();
    }

    /* 상태 */
    var cam = { yaw: V.yaw, pitch: V.pitch, dist: V.dist, target: new T.Vector3() };
    if (opts.view) { cam.yaw = opts.view.yaw; cam.pitch = opts.view.pitch; cam.dist = clamp(opts.view.dist, V.minDist, V.maxDist); }
    var anim = null, mixAnim = null, mix = 0, timeView = false, focused = false;
    // 보고 있는 것(행성·위성·자료)의 기준점: { get: 지금 그 점(content 좌표), off: 화면 쪽 비켜 둔 만큼 }.
    // 이게 있으면 끌어 돌리는 동안에도 그 점을 계속 바라봄 → 장면은 태양 기준으로 돌아도 화면에선 그 행성을 중심으로 돎(12/03)
    var anchor = null;
    var catFirst = !!opts.catFirst, focusedCat = -1, itemView = null, subView = null;   // catFirst: 전체 화면에선 카테고리만, 들어간 뒤에 자료
    var selected = null, searchSet = null, flash = new Float32Array(CAP);
    var typeOn = [true, true, true, true, true];
    var lastInteract = -1e9, spinF = 1, t = 0, lastT = 0, frameNo = 0, raf = 0, disposed = false, firstDrawn = false;
    // 12/04 사용자: 지도가 가만히 1분이면 그리기를 쉼(사파리 CPU 반 코어 → 거의 0). 마우스를 올리거나·만지거나·앱이 부르면 바로 다시
    var SLEEP_MS = window.SC_SLEEP_MS || 60000, wakeAt = performance.now();   // SC_SLEEP_MS: 캡처 확인용으로만 짧게
    function wake() { wakeAt = performance.now(); }
    var hoverReq = null, hovered = -1, hoverCat = -1;
    var newcomer = null, nextNew = 14, background = !!opts.background, skipped = 0, selfSpin = 0;
    var W = 1, H = 1, _cw = new T.Vector3(), _lw = new T.Vector3(), labelsOn = opts.labels !== false;

    function setPositions(m) {
      M.items.forEach(function (it, i) {
        pos[i * 3] = it.posA.x + (it.posB.x - it.posA.x) * m;
        pos[i * 3 + 1] = it.posA.y + (it.posB.y - it.posA.y) * m;
        pos[i * 3 + 2] = it.posA.z + (it.posB.z - it.posA.z) * m;
      });
      geom.attributes.position.needsUpdate = true;
    }
    function updateHL() {
      var any = 0;
      for (var i = 0; i < N; i++) {
        var h = 0;
        if (searchSet && searchSet[i]) h = 1;
        if (i === selected) h = 1;
        if (flash[i] > h) h = flash[i];
        aHL[i] = h;
      }
      if (searchSet) any = 1; else if (selected != null) any = 0.45;
      uniforms.uAnyHL.value = any;
      uniforms.uPuffDim.value = 1 - 0.5 * any;
      uniforms.uStarDim.value = 1 - 0.45 * any;
      geom.attributes.aHL.needsUpdate = true;
    }
    function updateVis() {
      M.items.forEach(function (it, i) { aVis[i] = typeOn[it.type] ? 1 : 0; });
      geom.attributes.aVis.needsUpdate = true;
    }

    /* 크기 */
    function resize() {
      wake();
      W = Math.max(1, stage.clientWidth); H = Math.max(1, stage.clientHeight);
      var pr = Math.min(window.devicePixelRatio || 1, Q.pr);
      renderer.setPixelRatio(pr); renderer.setSize(W, H, false);
      camera.aspect = W / H; camera.updateProjectionMatrix();
      uniforms.uScale.value = H / (2 * Math.tan(camera.fov * Math.PI / 360)) * pr;
      if (tuned) uniforms.uMaxPt.value = (glow ? 30 : 14) * pr;
      starUniforms.uPR.value = pr;
      if (post) post.setSize(W * pr, H * pr);
    }
    var ro = window.ResizeObserver ? new ResizeObserver(resize) : null;
    if (ro) ro.observe(stage); else window.addEventListener('resize', resize);
    resize();

    /* 카메라 */
    function applyCamera() {
      pivot.rotation.x = cam.pitch;
      spinner.rotation.y = cam.yaw;
      camera.position.set(cam.target.x, cam.target.y, cam.target.z + cam.dist);
      camera.lookAt(cam.target);
      if (starField) starField.rotation.set(cam.pitch * 0.5, cam.yaw * 0.12, 0);
    }
    function worldAt(local, yaw, pitch) {   // content 좌표의 점이 (yaw, pitch)로 돌렸을 때 어디 있나(장면 전체를 다시 계산하지 않음)
      var sy = spinner.rotation.y, sp = pivot.rotation.x;
      spinner.rotation.y = yaw; pivot.rotation.x = pitch; content.updateWorldMatrix(true, false);
      var w = content.localToWorld(local.clone());
      spinner.rotation.y = sy; pivot.rotation.x = sp; content.updateWorldMatrix(true, false);
      return w;
    }
    function animateTo(to, dur, get) {   // get: 도착한 뒤 기준점으로 삼을 점(없으면 기준점 없음)
      zoomGoal = null; anchor = null;
      anim = { from: { yaw: cam.yaw, pitch: cam.pitch, dist: cam.dist, target: cam.target.clone() }, to: to, t0: t, dur: reduced ? 0.2 : dur };
      if (get) anim.anchor = { get: get, off: to.target.clone().sub(worldAt(get(), to.yaw, to.pitch)) };
      anim.to.yaw = anim.from.yaw + wrapAngle(to.yaw - anim.from.yaw);
    }
    function anchorTarget(a, yaw, pitch) { return worldAt(a.get(), yaw, pitch).add(a.off); }
    function catViewFor(ci) {
      var c = M.cats[ci];
      var p = c.center.clone();
      var yaw = Math.atan2(-p.x, p.z);
      var pitch = V.pitch;
      if (isSolar) { yaw += 1.0; pitch = V.pitch + 0.14; }
      if (layout === 'stars') yaw += 0.55;   // 가운데 별이 바로 뒤에 겹치지 않게
      if (layout === 'orbit' || layout === 'nebula' || layout === 'stars') {
        var z1 = Math.sqrt(p.x * p.x + p.z * p.z);
        pitch = clamp(Math.atan2(p.y, z1), -1.3, 1.3);
      }
      var sy = spinner.rotation.y, sp = pivot.rotation.x;
      spinner.rotation.y = yaw; pivot.rotation.x = pitch; scene.updateMatrixWorld(true);
      var wp = content.localToWorld(p.clone());
      spinner.rotation.y = sy; pivot.rotation.x = sp; scene.updateMatrixWorld(true);
      return { yaw: yaw, pitch: pitch, dist: V.focusDist, target: wp };
    }
    function catPoint(ci) { return function () { return M.cats[ci].center; }; }
    function focusCat(ci) {
      if (!M.cats[ci]) return;
      touch();
      focused = true; focusedCat = ci; itemView = null; subView = null;
      if (isSolar) revF = 0;
      animateTo(catViewFor(ci), 1.3, catPoint(ci));
    }
    /* 자료 하나: 화면 한쪽(기본 왼쪽)에 두고 다가감. 반대쪽엔 상세가 뜸. 보는 동안 움직임 멈춤 */
    function focusItem(i, base) {
      touch(); itemView = { i: i };
      if (isSolar) { revF = 0; moonF = 0; }
      base = base || { yaw: cam.yaw, pitch: cam.pitch };
      var sy = spinner.rotation.y, sp = pivot.rotation.x;
      spinner.rotation.y = base.yaw; pivot.rotation.x = base.pitch; scene.updateMatrixWorld(true);
      var wp = content.localToWorld(new T.Vector3(pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]));
      spinner.rotation.y = sy; pivot.rotation.x = sp; scene.updateMatrixWorld(true);
      var d = isSolar ? 22 : 26;
      var halfW = d * Math.tan(camera.fov * Math.PI / 360) * camera.aspect;
      var sx = typeof opts.itemScreenX === 'function' ? opts.itemScreenX() : (opts.itemScreenX != null ? opts.itemScreenX : -0.33);
      animateTo({ yaw: base.yaw, pitch: base.pitch, dist: d, target: wp.add(new T.Vector3(-sx * halfW, 0, 0)) }, 1.3,
        function () { return new T.Vector3(pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]); });
    }
    function sideView(world, d, base) {   // world 점을 화면 한쪽(서랍 반대편)에 두는 시점
      var halfW = d * Math.tan(camera.fov * Math.PI / 360) * camera.aspect;
      var sx = typeof opts.itemScreenX === 'function' ? opts.itemScreenX() : (opts.itemScreenX != null ? opts.itemScreenX : -0.33);
      return { yaw: base.yaw, pitch: base.pitch, dist: d, target: world.add(new T.Vector3(-sx * halfW, 0, 0)) };
    }
    function focusSub(g, silent) {
      var sb = M.subs[g]; if (!sb) return;
      touch(); subView = { g: g }; itemView = null;
      if (selected != null) { selected = null; updateHL(); rebuildLines(); }
      if (isSolar) { revF = 0; moonF = 0; }
      if (!focused || focusedCat !== sb.cat) { focused = true; focusedCat = sb.cat; }
      var base = focused && !anim ? { yaw: cam.yaw, pitch: cam.pitch } : catViewFor(sb.cat);
      var sy = spinner.rotation.y, sp = pivot.rotation.x;
      spinner.rotation.y = base.yaw; pivot.rotation.x = base.pitch; scene.updateMatrixWorld(true);
      var wp = content.localToWorld(sb.center.clone());
      spinner.rotation.y = sy; pivot.rotation.x = sp; scene.updateMatrixWorld(true);
      animateTo(sideView(wp, isSolar ? 16 : 20, base), 1.3, function () { return sb.center; });
      if (!silent && opts.onSubSelect) {
        var c = M.cats[sb.cat];
        opts.onSubSelect({ ref: sb.ref, name: sb.name, cat: c.name, count: sb.items.length });
      }
    }
    function quietDeselect() { if (selected != null) { selected = null; updateHL(); rebuildLines(); } }
    function backToCat() {
      itemView = null; subView = null;
      quietDeselect();
      if (focusedCat >= 0) { touch(); animateTo(catViewFor(focusedCat), 1.15, catPoint(focusedCat)); }
    }
    function unfocusItem() {
      if (!itemView) return;
      itemView = null;
      quietDeselect();
      if (subView) { focusSub(subView.g, true); return; }   // 소분류에서 왔으면 소분류로
      if (focusedCat >= 0) { touch(); animateTo(catViewFor(focusedCat), 1.15, catPoint(focusedCat)); }
    }
    function reset() {
      touch(); focused = false; focusedCat = -1; itemView = null; subView = null;
      animateTo({ yaw: cam.yaw, pitch: V.pitch, dist: V.dist, target: new T.Vector3() }, 1.3);
    }
    function touch() { lastInteract = t; spinF = 0; wake(); }

    /* 고르기 */
    function info(i) {
      var it = M.items[i], c = M.cats[it.cat], s = M.subs[it.sub];
      return {
        id: i, ref: it.ref, title: it.title, typeLabel: TYPE_LABEL[it.type], dateStr: it.dateStr,
        path: c.name + (c.subs.length > 1 || s.name !== '모음' ? ' › ' + s.name : ''),
        tags: s.tags, synthetic: it.synthetic,
        related: it.related.map(function (j) { return { id: j, title: M.items[j].title, typeLabel: TYPE_LABEL[M.items[j].type] }; })
      };
    }
    function select(i) {
      selected = (i == null || i < 0) ? null : i;
      updateHL(); rebuildLines();
      if (opts.onSelect) opts.onSelect(selected == null ? null : info(selected));
    }

    /* 검색 */
    function search(q) {
      q = norm(q);
      searchOrder = [];
      if (!q) { searchSet = null; updateHL(); rebuildLines(); return 0; }
      searchSet = new Uint8Array(N);
      var hits = [];
      M.items.forEach(function (it, i) {
        if (!typeOn[it.type]) return;
        var hay = norm(it.title + ' ' + M.cats[it.cat].name + ' ' + M.subs[it.sub].name + ' ' + M.subs[it.sub].tags.join(' ') + ' ' + TYPE_LABEL[it.type]);
        if (hay.indexOf(q) >= 0) hits.push(i);
      });
      return applyHits(hits);
    }
    /* 찾은 자료를 강조하고 가까운 순서로 별자리 선을 이음 */
    function applyHits(hits) {
      searchOrder = [];
      if (!hits || !hits.length) { searchSet = null; updateHL(); rebuildLines(); return 0; }
      searchSet = new Uint8Array(N);
      hits.forEach(function (i) { searchSet[i] = 1; });
      var rest = hits.filter(function (i) { return !M.items[i].synthetic; }).slice(0, 40);
      if (rest.length) {
        rest.sort(function (a, b) { return M.items[a].days - M.items[b].days; });
        var cur = rest.shift(); searchOrder.push(cur);
        while (rest.length) {
          var best = 0, bd = 1e9, pc = P(cur);
          for (var k = 0; k < rest.length; k++) {
            var pk = P(rest[k]), d = (pk[0] - pc[0]) * (pk[0] - pc[0]) + (pk[1] - pc[1]) * (pk[1] - pc[1]) + (pk[2] - pc[2]) * (pk[2] - pc[2]);
            if (d < bd) { bd = d; best = k; }
          }
          cur = rest.splice(best, 1)[0]; searchOrder.push(cur);
        }
      }
      updateHL(); rebuildLines();
      return hits.length;
    }

    /* 입력 */
    var drag = null;
    function onDown(e) {
      canvas.focus({ preventScroll: true });
      try { canvas.setPointerCapture(e.pointerId); } catch (_) {}
      drag = { x: e.clientX, y: e.clientY, sx: e.clientX, sy: e.clientY, pan: e.shiftKey || e.button === 2, moved: false };
      if (anim && anim.anchor) anchor = anim.anchor;   // 날아가는 중에 잡아도 그 대상을 중심으로
      anim = null; zoomGoal = null; touch();
      canvas.style.cursor = 'grabbing';
    }
    function onMove(e) {
      wake();
      var rect = canvas.getBoundingClientRect();
      if (drag) {
        var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        drag.x = e.clientX; drag.y = e.clientY;
        if (Math.abs(e.clientX - drag.sx) + Math.abs(e.clientY - drag.sy) > 4) drag.moved = true;
        if (drag.pan) {
          var k = cam.dist * 0.0011, tg = anchor ? anchor.off : cam.target;   // 기준점이 있으면 비켜 둔 만큼을 옮김
          tg.x -= dx * k; tg.y += dy * k;
        } else {
          cam.yaw += dx * 0.005;
          cam.pitch = clamp(cam.pitch + dy * 0.004, -1.3, 1.3);
        }
        touch();
        if (hovered >= 0 && opts.onHover) { hovered = -1; opts.onHover(null); }
        return;
      }
      hoverReq = { x: e.clientX - rect.left, y: e.clientY - rect.top };
    }
    function onUp(e) {
      if (drag && !drag.moved) click(e);
      drag = null;
      canvas.style.cursor = hovered >= 0 || hoverCat !== -1 ? 'pointer' : '';   // 누를 수 있는 것 위에서만 손가락, 평소엔 화살표
    }
    function onLeave() { wake(); hoverReq = null; if (hovered >= 0 && opts.onHover) opts.onHover(null); hovered = -1; hoverCat = -1; }
    var zoomGoal = null;   // 확대·축소 목표 거리(매 장면 조금씩 다가감)
    function zoomBy(f) {
      zoomGoal = clamp((zoomGoal != null ? zoomGoal : cam.dist) * f, V.minDist, V.maxDist);
      if (reduced) { cam.dist = zoomGoal; zoomGoal = null; }
      anim = null; touch();
    }
    function onWheel(e) {
      e.preventDefault();
      zoomBy(Math.exp(e.deltaY * 0.0012));
    }
    function onKey(e) {
      if (e.key === 'Escape') { select(null); reset(); e.preventDefault(); }
      else if (e.key === '+' || e.key === '=') zoomBy(0.88);
      else if (e.key === '-') zoomBy(1 / 0.88);
      else if (e.key === 'ArrowLeft') { cam.yaw -= 0.12; touch(); e.preventDefault(); }
      else if (e.key === 'ArrowRight') { cam.yaw += 0.12; touch(); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { cam.pitch = clamp(cam.pitch - 0.08, -1.3, 1.3); touch(); e.preventDefault(); }
      else if (e.key === 'ArrowDown') { cam.pitch = clamp(cam.pitch + 0.08, -1.3, 1.3); touch(); e.preventDefault(); }
    }
    function onDbl() { select(null); reset(); }
    function onCtx(e) { e.preventDefault(); }
    canvas.addEventListener('pointerdown', onDown);
    canvas.addEventListener('pointermove', onMove);
    canvas.addEventListener('pointerup', onUp);
    canvas.addEventListener('pointercancel', onUp);
    canvas.addEventListener('pointerleave', onLeave);
    canvas.addEventListener('wheel', onWheel, { passive: false });
    canvas.addEventListener('keydown', onKey);
    canvas.addEventListener('dblclick', onDbl);
    canvas.addEventListener('contextmenu', onCtx);

    function pick(x, y) {
      var ndc = new T.Vector2(x / W * 2 - 1, -(y / H) * 2 + 1);
      raycaster.setFromCamera(ndc, camera);
      raycaster.params.Points.threshold = 0.55 * cam.dist / 100;
      var subHit = null;
      if (catFirst && focused) {
        var sh = raycaster.intersectObjects(subTargets, false);
        for (var q = 0; q < sh.length; q++) {
          var o = sh[q].object, g = o.userData.sub;
          if (g == null || M.subs[g].cat !== focusedCat) continue;
          if (o.isSprite) { if (o.visible && o.material.opacity > 0.1) return { sub: g }; }   // 보이는 이름표는 가장 먼저
          else if (subHit == null) subHit = g;
        }
      }
      var hits = catFirst && !focused ? [] : raycaster.intersectObject(points, false), best = -1, bd = 1e9;
      for (var k = 0; k < hits.length; k++) {
        var i = hits[k].index;
        if (aVis[i] < 0.5) continue;
        if (catFirst && M.items[i].cat !== focusedCat) continue;   // 들어간 카테고리의 자료만
        if (searchSet && !searchSet[i] && i !== selected) continue;
        var d = hits[k].distanceToRay + hits[k].distance * 0.002;
        if (d < bd) { bd = d; best = i; }
      }
      if (best >= 0) return { item: best };
      if (subHit != null) return { sub: subHit };
      var ch = raycaster.intersectObjects(catTargets, false);
      for (k = 0; k < ch.length; k++) if (ch[k].object.userData.cat != null) return { cat: ch[k].object.userData.cat };
      return {};
    }
    function click(e) {
      var rect = canvas.getBoundingClientRect();
      var h = pick(e.clientX - rect.left, e.clientY - rect.top);
      if (h.item != null) { select(h.item); if (catFirst) focusItem(h.item); }
      else if (h.sub != null) focusSub(h.sub);
      else if (h.cat != null) { if (!(catFirst && h.cat === focusedCat && !itemView)) { if (selected != null) select(null); focusCat(h.cat); } }
      else if (catFirst && (itemView || subView)) { backToCat(); if (opts.onBack) opts.onBack(); }
      else select(null);
    }

    /* 새 자료 날아 들어오기 */
    var ngeom = pointGeom(new Float32Array(3), new Float32Array([1, 1, 1]), new Float32Array([1]), new Float32Array([0]),
      new Float32Array([1.3]), new Float32Array([0]), new Float32Array([0]), new Float32Array([1]));
    var npts = new T.Points(ngeom, pmat); npts.frustumCulled = false; npts.renderOrder = 7;
    content.add(npts);
    var nrand = rng(99);
    function startNewcomer(forced) {
      var tries = 0, i;
      if (forced != null) i = forced;
      else do { i = Math.floor(nrand() * M.real); tries++; } while ((!typeOn[M.items[i].type]) && tries < 20);
      if (newcomer) { aVis[newcomer.i] = typeOn[M.items[newcomer.i].type] ? 1 : 0; }
      if (forced != null) { aVis[i] = 0; geom.attributes.aVis.needsUpdate = true; }   // 날아오는 동안 제자리는 비워 둠
      if (newcomer && newcomer.trail) fadeTrail(newcomer.trail);
      var end = new T.Vector3(pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]);
      ngeom.attributes.aType.array[0] = M.items[i].type; ngeom.attributes.aType.needsUpdate = true;
      if (forced == null || reduced) {   // 예시 화면(또는 움직임 줄이기): 짧게 곧장
        var dir = end.clone(); if (dir.lengthSq() < 1) dir.set(0, 0, 1); dir.normalize();
        var start = end.clone().addScaledVector(dir, 34).add(new T.Vector3(0, 14, 0));
        newcomer = { i: i, start: start, end: end, t0: t, dur: reduced ? 0.4 : 1.9 };
        return;
      }
      // 실제로 넣은 자료: 궤도 바깥에서 자기 행성으로 날아와 둘레를 세 바퀴 돌고, 다른 자료처럼 위성 무리로 들어감(사용자 요청 12/02)
      var ci = M.items[i].cat, c = M.cats[ci], C = c.center;
      var outR = (M.geo && M.geo.Rmax ? M.geo.Rmax : C.length() + 30) * 1.2 + 26;
      var d = new T.Vector3(C.x, 0, C.z); if (d.lengthSq() < 1) d.set(0, 0, 1); d.normalize();
      var st = d.clone().multiplyScalar(outR).addScaledVector(new T.Vector3(-d.z, 0, d.x), outR * 0.4).add(new T.Vector3(0, outR * 0.25, 0));
      var r1 = Math.max(1.2, end.distanceTo(C)), r0 = Math.max(r1 * 1.7, isSolar ? (c.body || 1) * 3.4 : 7);
      var qq = isSolar && c.q ? c.q.clone() : new T.Quaternion();
      var rel = st.clone().sub(C).applyQuaternion(qq.clone().invert());
      newcomer = { i: i, live: true, ci: ci, start: st, q: qq, r0: r0, r1: r1, th0: Math.atan2(rel.z, rel.x), t0: t, dur: 7,
                   trail: makeTrail(new T.Color(catTint(ci))) };
    }
    var NT = 56, _np = new T.Vector3(), _na = new T.Vector3();
    function makeTrail(col) {   // 지나온 길: 앞은 밝고 뒤로 갈수록 사라지는 가는 꼬리(더하기 섞기라 까만 쪽은 안 보임)
      var g = new T.BufferGeometry(), cs = new Float32Array(NT * 3);
      for (var q = 0; q < NT; q++) {
        var f = Math.pow(1 - q / (NT - 1), 1.6), w = Math.max(0, 1 - q / 6) * 0.5;
        cs[q * 3] = (col.r * (1 - w) + w) * f; cs[q * 3 + 1] = (col.g * (1 - w) + w) * f; cs[q * 3 + 2] = (col.b * (1 - w) + w) * f;
      }
      g.setAttribute('position', new T.BufferAttribute(new Float32Array(NT * 3), 3));
      g.setAttribute('color', new T.BufferAttribute(cs, 3));
      var m = new T.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.85, depthWrite: false, blending: T.AdditiveBlending });
      var l = new T.Line(g, m); l.frustumCulled = false; l.renderOrder = 7; l.visible = false;
      content.add(l);
      return { line: l, n: 0 };
    }
    function pushTrail(tr, p) {
      var a = tr.line.geometry.attributes.position.array;
      if (!tr.n) { for (var q = 0; q < NT; q++) { a[q * 3] = p.x; a[q * 3 + 1] = p.y; a[q * 3 + 2] = p.z; } tr.line.visible = true; }
      else { a.copyWithin(3, 0, (NT - 1) * 3); a[0] = p.x; a[1] = p.y; a[2] = p.z; }
      tr.n++; tr.line.geometry.attributes.position.needsUpdate = true;
    }
    function fadeTrail(tr) {
      var m = tr.line.material, o = m.opacity;
      addFx(0.8, function (k) { m.opacity = o * (1 - k); }, function () { content.remove(tr.line); tr.line.geometry.dispose(); m.dispose(); });
    }
    function trap(u, a) {   // 처음·끝만 부드럽게 빨라지고 느려지는 진행(가운데는 같은 빠르기)
      var v = 1 / (1 - a);
      if (u < a) return 0.5 * v * u * u / a;
      if (u < 1 - a) return v * (u - a / 2);
      return 1 - 0.5 * v * (1 - u) * (1 - u) / a;
    }
    function orbitPt(nc, th, r, out) {
      out.set(Math.cos(th) * r, Math.sin(th * 1.5) * r * 0.06, Math.sin(th) * r).applyQuaternion(nc.q);
      return out.add(M.cats[nc.ci].center);
    }
    var K1 = 0.27, K2 = 0.86, TURNS = 3;
    function newcomerAt(nc, k) {
      if (k < K1) {   // 다가오기: 살짝 휘어서
        var u = easeInOut(k / K1);
        orbitPt(nc, nc.th0, nc.r0, _na);
        _np.copy(nc.start).lerp(_na, u);
        _np.y += Math.sin(Math.PI * u) * nc.r0 * 0.8;
        return _np;
      }
      if (k < K2) {   // 세 바퀴: 돌수록 안쪽으로
        var w = (k - K1) / (K2 - K1), th = nc.th0 + trap(w, 0.18) * TURNS * Math.PI * 2;
        return orbitPt(nc, th, nc.r0 + (nc.r1 - nc.r0) * easeInOut(w), _np);
      }
      var e = easeInOut((k - K2) / (1 - K2)), i = nc.i;   // 자리 잡기: 위성 무리 속 제자리로
      orbitPt(nc, nc.th0 + TURNS * Math.PI * 2, nc.r1, _np);
      _na.set(pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]);
      return _np.lerp(_na, e);
    }

    function renderFrame() {
      if (post) {
        post.render(t);
        renderer.autoClear = false;
        camera.layers.set(1); renderer.render(scene, camera); camera.layers.set(0);
        renderer.autoClear = true;
      } else {
        camera.layers.enableAll();
        renderer.render(scene, camera);
      }
    }

    /* 첫 화면 비행(12/04 사용자: 탭 처음 열 때 별이 무수히 많은 우주를 빠르게 지나 이 태양계로, three.js 3D).
       → 사용자 '훨씬 더 멀리서 느리게 가다가 빨라지다가 가까워지면서 느려지게'(약 4초).
       카메라 길(z축)을 둘러싼 별 기둥을 만들고, 기본 시점 거리의 25배에서 천천히 출발 → 가운데서 가장 빠르게 → 살며시 도착.
       방향·기울기는 뒤쪽 절반에서 기본 시점으로(태양계가 보이기 시작할 때).
       하늘 별은 그동안 카메라와 같이 움직임(먼 하늘), 도착하면 제자리. 끝나면 별 기둥은 지움.
       at: 진행을 그 자리(0~1)에 멈춤(화면 캡처 확인용) */
    var intro = null;
    function startIntro(o) {
      var dur = o.dur || 4, to = { yaw: cam.yaw, pitch: cam.pitch, dist: cam.dist };
      var far = to.dist * 25, z0 = to.dist + 12, z1 = far + 1300;   // 도착 바로 앞까지 별(느려지는 동안에도 천천히 스쳐 감)
      var n = Math.min(60000, Math.round(4.5 * (z1 - z0) * Q.qp)), r = rng(9090), c = new T.Color();   // 길이에 맞춘 밀도
      var p = new Float32Array(n * 3), col = new Float32Array(n * 3), mag = new Float32Array(n);
      var temps = ['#A9BEFF', '#D6E0FF', '#F4F5FA', '#FFEBD2', '#FFC995'];
      for (var i = 0; i < n; i++) {
        var a = r() * Math.PI * 2, rad = 6 + 240 * Math.sqrt(r());   // 카메라 길 둘레에 고르게(가까이 지나가는 별이 많게)
        p[i * 3] = Math.cos(a) * rad; p[i * 3 + 1] = Math.sin(a) * rad; p[i * 3 + 2] = z0 + r() * (z1 - z0);
        mag[i] = Math.pow(r(), 2.6);
        var tp = r();
        c.set(temps[tp < 0.12 ? 0 : tp < 0.45 ? 1 : tp < 0.85 ? 2 : tp < 0.96 ? 3 : 4]);
        if (glow) c.convertSRGBToLinear();
        col[i * 3] = c.r; col[i * 3 + 1] = c.g; col[i * 3 + 2] = c.b;
      }
      var g = new T.BufferGeometry();
      g.setAttribute('position', new T.BufferAttribute(p, 3));
      g.setAttribute('aColor', new T.BufferAttribute(col, 3));
      g.setAttribute('aMag', new T.BufferAttribute(mag, 1));
      var fade = { value: 0 };
      var pts = new T.Points(g, new T.ShaderMaterial({ vertexShader: IVS, fragmentShader: SFS, uniforms: { uPR: starUniforms.uPR, uFade: fade },
        transparent: true, depthWrite: false, blending: glow ? T.AdditiveBlending : T.NormalBlending }));
      pts.frustumCulled = false; pts.renderOrder = -9;
      scene.add(pts);
      camera.near = 2; camera.far = z1 + 200; camera.updateProjectionMatrix();   // 먼 거리 깊이 정밀도(코앞 별은 어차피 옅어짐)
      intro = { pts: pts, fade: fade, dur: dur, t0: t, at: o.at, told: false, to: to,
                from: { yaw: to.yaw - 0.35, pitch: to.pitch * 0.45, dist: far } };
      introStep();
    }
    function introStep() {
      var I = intro;
      if (anim) { endIntro(); return; }   // 다른 움직임(분류 보기 등)이 시작되면 거기서 넘겨줌
      if (I.at != null) I.t0 = t - I.at * I.dur;
      var k = clamp((t - I.t0) / I.dur, 0, 1), s = easeInOut(clamp((k - 0.45) / 0.55, 0, 1));
      cam.dist = I.to.dist + (I.from.dist - I.to.dist) * (1 - easeInOut(k));   // 천천히 출발 → 가운데서 가장 빠르게 → 살며시 도착
      cam.yaw = I.from.yaw + (I.to.yaw - I.from.yaw) * s;
      cam.pitch = I.from.pitch + (I.to.pitch - I.from.pitch) * s;
      I.fade.value = clamp((t - I.t0) / 0.35, 0, 1);
      if (starField) starField.position.z = cam.dist - I.to.dist;
      if (!I.told && k >= 1 - 0.7 / I.dur) { I.told = true; if (opts.onIntroEnd) opts.onIntroEnd(); }   // 도착 0.7초 전부터 화면 글자를 띄움
      if (k >= 1 && I.at == null) endIntro();
    }
    function endIntro() {
      var I = intro;
      intro = null;
      scene.remove(I.pts); I.pts.geometry.dispose(); I.pts.material.dispose();
      camera.near = 0.5; camera.far = 2000; camera.updateProjectionMatrix();
      if (starField) starField.position.z = 0;
      if (!I.told && opts.onIntroEnd) opts.onIntroEnd();
    }

    /* 그리기 루프 */
    function frame(now) {
      if (disposed) return;
      raf = requestAnimationFrame(frame);
      if (document.hidden) { lastT = now; return; }
      var dt = lastT ? Math.min(0.1, (now - lastT) / 1000) : 0.016;
      lastT = now;
      var idle = t - lastInteract > 60;
      frameNo++;
      var busy = intro || anim || mixAnim || newcomer || fx.length || drag || zoomGoal != null;
      if (busy) wakeAt = now;
      else if (firstDrawn && now - wakeAt > SLEEP_MS) { frameNo--; return; }   // 쉬는 중: 그리지 않음(lastT는 위에서 갱신돼 깨어날 때 튀지 않음)
      var every = busy ? 1 : background ? (idle ? 4 : 2) : (idle ? 2 : 1);   // 배경 30fps(가만히 15), 지도 탭 60fps(가만히 30)
      if (every > 1 && frameNo % every) { skipped += dt; return; }
      dt = Math.min(0.4, dt + skipped); skipped = 0;
      t += dt;
      if (!firstDrawn && opts.follow) adopt(opts.follow(), true);   // 다시 그릴 때: 예전 지도의 바로 지금 모습에서 이어서

      if (anim) {
        var k = clamp((t - anim.t0) / anim.dur, 0, 1), e = (anim.ease || easeGlide)(k);
        cam.yaw = anim.from.yaw + (anim.to.yaw - anim.from.yaw) * e;
        cam.pitch = anim.from.pitch + (anim.to.pitch - anim.from.pitch) * e;
        cam.dist = anim.from.dist + (anim.to.dist - anim.from.dist) * e;
        if (anim.anchor) anim.to.target = anchorTarget(anim.anchor, anim.to.yaw, anim.to.pitch);   // 가는 동안 공전해도 그 자리로
        cam.target.lerpVectors(anim.from.target, anim.to.target, e);
        if (k >= 1) { anchor = anim.anchor || null; anim = null; }
      } else if (zoomGoal != null) {
        cam.dist += (zoomGoal - cam.dist) * (1 - Math.exp(-dt * 7));
        if (Math.abs(zoomGoal - cam.dist) < 0.01) { cam.dist = zoomGoal; zoomGoal = null; }
      }
      if (!intro && !anim && !drag && !focused && !reduced) {
        var since = t - lastInteract;
        spinF = since < 5 ? 0 : clamp((since - 5) / 1.5, 0, 1);
        cam.yaw += dt * Math.PI * 2 / cfg.rev * easeInOut(spinF);
      }
      if (intro) introStep();   // 끌기·휠보다 먼저: 날아오는 동안엔 카메라를 비행이 잡음
      if (!anim && anchor) cam.target.copy(anchorTarget(anchor, cam.yaw, cam.pitch));
      applyCamera();

      // 위성(소분류)이 행성 둘레를 천천히 돎
      var moved = false;
      if (isSolar) {
        // 행성은 각자 궤도로 공전 (안쪽일수록 빠름), 대분류를 보고 있으면 그 사이 멈춤
        var on = cfg.orbit && !reduced, ease = Math.min(1, dt * 1.2), two = Math.PI * 2;
        revF += ((on && !focused ? 1 : 0) - revF) * ease;
        moonF += ((on && !itemView && !subView ? 1 : 0) - moonF) * ease;
        M.cats.forEach(function (c) { c.ang += dt * revF * two / (cfg.rev * 5 * c.rel); });
        M.subs.forEach(function (s) { s.ang += dt * moonF * two / (cfg.rev * 0.5 * s.rel); });
        if (belt) belt.rotation.y -= dt * revF * two / (cfg.rev * 5 * M.belt.rel);
        if (sunMesh) sunMesh.rotation.y += dt * 0.015;
        solarPlace(M); placeSolarDecor(); moved = true;
      } else if (cfg.orbit && !reduced) {
        var spd = Math.PI * 2 / (cfg.rev * 2.5);
        M.subs.forEach(function (s) { if (s.orb) s.orb.a += dt * spd / s.orb.k; });
        orbitApply(); moved = true;
      }
      if (mixAnim) {
        var mk = clamp((t - mixAnim.t0) / mixAnim.dur, 0, 1);
        mix = mixAnim.from + (mixAnim.to - mixAnim.from) * easeInOut(mk);
        timeOnly.forEach(function (o) {
          if (o.isSprite) o.material.opacity = 0.85 * mix; else o.material.opacity = 0.3 * mix;
        });
        if (mk >= 1) mixAnim = null;
        moved = true;
      }
      if (moved) {
        setPositions(mix); placeSubDecor(); updateLines();
        if (memberLines) memberMat.opacity = memberBase * (1 - mix);
      }
      if (fx.length) runFx();

      uniforms.uTime.value = reduced ? 0 : t;
      uniforms.uDrift.value = reduced ? 0 : cfg.drift * 0.32;
      var br = reduced ? 0 : Math.sin(t * Math.PI * 2 / 8);
      breathers.forEach(function (o) {
        if (o.userData.breath === 'scale') o.scale.setScalar((o.userData.grow == null ? 1 : Math.max(1e-4, o.userData.grow)) * (1 + 0.012 * br));
        else o.material.opacity = o.userData.base + 0.04 * br;
      });
      if (!reduced && (glow || isSolar)) { selfSpin += dt * 0.05; planets.concat(moons).forEach(function (p) { p.rotation.y += dt * 0.05; }); }

      scene.updateMatrixWorld();
      camera.updateMatrixWorld();
      if (planets.length) planetLight.value.setFromMatrixPosition(content.matrixWorld).applyMatrix4(camera.matrixWorldInverse);
      var qi = content.getWorldQuaternion(new T.Quaternion()).invert();
      billboards.forEach(function (o) { o.quaternion.copy(qi); });
      if (post && sunMesh) updateFlare(dt);

      catLabels.forEach(function (l) { l.visible = labelsOn && !itemView && !subView; });
      if (!labelsOn) subLabels.forEach(function (l) { l.visible = false; });
      else if (itemView || subView) {   // 자료·소분류를 보는 동안: 그 소분류 이름만
        var keep = M.subs[itemView ? M.items[itemView.i].sub : subView.g].label;
        subLabels.forEach(function (l) { l.visible = l === keep; if (l === keep) l.material.opacity = 0.75; });
      } else if (tuned) {   // 카메라에서 가까운 소분류 이름만
        var cpos = camera.getWorldPosition(_cw), near = isSolar ? 48 : 62;
        subLabels.forEach(function (l) {
          var o2 = clamp((near - l.getWorldPosition(_lw).distanceTo(cpos)) / 16, 0, 1) * 0.85;
          l.material.opacity = o2; l.visible = o2 > 0.02;
        });
      } else {
        var so = clamp((105 - cam.dist) / 35, 0, 1) * 0.8;
        subLabels.forEach(function (l) { l.material.opacity = so; l.visible = so > 0.02; });
      }

      if (!reduced && !newcomer && t > nextNew && !focused && !opts.data.live) startNewcomer();   // 실제 앱(live)에선 가짜 새 자료 없음
      if (newcomer) {
        var nk = clamp((t - newcomer.t0) / newcomer.dur, 0, 1);
        var np = newcomer.live ? newcomerAt(newcomer, nk) : newcomer.start.clone().lerp(newcomer.end, easeOut(nk));
        if (newcomer.trail) pushTrail(newcomer.trail, np);
        var na = ngeom.attributes.position.array; na[0] = np.x; na[1] = np.y; na[2] = np.z;
        ngeom.attributes.position.needsUpdate = true;
        ngeom.attributes.aVis.array[0] = 1; ngeom.attributes.aVis.needsUpdate = true;
        if (nk >= 1) {
          flash[newcomer.i] = 1;
          aVis[newcomer.i] = typeOn[M.items[newcomer.i].type] ? 1 : 0; geom.attributes.aVis.needsUpdate = true;
          ngeom.attributes.aVis.array[0] = 0; ngeom.attributes.aVis.needsUpdate = true;
          if (newcomer.live) ripple(subCenter(M.items[newcomer.i].sub), 0.3, 2.8, newcomer.ci, 1.2, 0);   // 들어가며 가는 고리 하나
          if (newcomer.trail) fadeTrail(newcomer.trail);
          if (opts.onNew) opts.onNew(info(newcomer.i));
          newcomer = null; nextNew = t + 26;
        }
      }
      var anyFlash = false;
      for (var f = 0; f < N; f++) if (flash[f] > 0) { flash[f] = Math.max(0, flash[f] - dt / 2.6); anyFlash = true; }
      if (anyFlash) updateHL();

      renderFrame();
      if (!firstDrawn) { firstDrawn = true; if (opts.onFirstFrame) setTimeout(opts.onFirstFrame, 0); }   // 다시 그릴 때: 이제 예전 화면을 치워도 됨

      if (hoverReq && !drag) {
        var h = pick(hoverReq.x, hoverReq.y), hr = hoverReq; hoverReq = null;
        var hi = h.item != null ? h.item : -1, hc = h.cat != null ? h.cat : (h.sub != null ? -2 : -1);
        if (hi !== hovered) {
          hovered = hi;
          if (opts.onHover) opts.onHover(hi >= 0 ? info(hi) : null, hr.x, hr.y, W, H);
        }
        hoverCat = hc;
        catLabels.forEach(function (l) { l.material.opacity = l.userData.cat === hc ? 1 : l.userData.baseOpacity; });
        canvas.style.cursor = hi >= 0 || hc !== -1 ? 'pointer' : '';
      }
    }
    if (opts.intro && !reduced && !opts.view && !opts.follow) startIntro(opts.intro);
    raf = requestAnimationFrame(frame);

    if (document.fonts && document.fonts.load) {
      Promise.all([
        document.fonts.load('600 44px "IBM Plex Sans KR"', '업무개발'),
        document.fonts.load('400 44px "IBM Plex Sans KR"', '브랜드'),
        document.fonts.load('400 44px "IBM Plex Mono"', '0'),
        LF ? document.fonts.load('300 44px ' + LF, '업무개발브랜드') : Promise.resolve(),
        LF ? document.fonts.load('500 44px ' + LF, '업무개발브랜드') : Promise.resolve()
      ]).then(function () {
        if (disposed) return;
        catLabels.concat(subLabels, timeOnly).forEach(function (l) { if (l.userData.redraw) l.userData.redraw(); });
      }).catch(function () {});
    }

    /* ---------- 분류가 생기고 없어질 때 ----------
       새 분류: 행성이 살짝 튀듯 자라나고 가는 고리가 퍼짐. 지운 분류: 고리가 오므라들며 행성이 사그라들고, 안의 자료 점은 옮겨 갈 곳으로 빨려 들어감.
       나머지 행성은 예전 자리(궤도·각도)에서 새 궤도로 미끄러지듯 옮겨 감(순간이동 X). 움직임 줄이기 설정이면 바로 바뀜. */
    var fx = [];
    function addFx(dur, step, done, delay) {
      var f = { t0: t + (delay || 0), dur: reduced ? 1e-3 : dur, step: step, done: done };
      fx.push(f); return f;   // 배경 회전은 그대로(예전엔 여기서 멈춰서 새 자료가 들어올 때 뚝 섰음)
    }
    function runFx() {
      for (var q = fx.length - 1; q >= 0; q--) {
        var f = fx[q];
        if (t < f.t0) continue;
        var k = clamp((t - f.t0) / f.dur, 0, 1);
        f.step(k);
        if (k >= 1) { fx.splice(q, 1); if (f.done) f.done(); }
      }
    }
    function easeOutBack(x) { var c1 = 1.25, c3 = c1 + 1; return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2); }
    function catIdx(id) { for (var q = 0; q < M.cats.length; q++) if (M.cats[q].id === id) return q; return -1; }
    function subIdx(ref) { for (var q = 0; q < M.subs.length; q++) if (M.subs[q].ref === ref) return q; return -1; }
    function catR(i) { var c = M.cats[i]; return isSolar ? (c.sysR || 5) : 6; }
    function ripple(getC, r0, r1, ci, dur, delay, inward) {   // 가는 고리 하나(빛 번짐 없이)
      if (reduced) return;
      var col = glow ? lin(COSMIC[hue(ci) % COSMIC.length]) : new T.Color(catTint(ci));
      var mat = new T.LineBasicMaterial({ color: col, transparent: true, opacity: 0, depthWrite: false });
      var ring = new T.LineLoop(new T.BufferGeometry().setFromPoints(circlePoints(1, 160, isSolar ? 'xz' : 'xy')), mat);
      ring.renderOrder = 8; ring.frustumCulled = false; ring.scale.setScalar(1e-3);
      if (!isSolar) billboards.push(ring);
      decor.add(ring);
      addFx(dur, function (k) {
        var e = inward ? easeInOut(k) : easeOut(k);
        ring.position.copy(getC()); ring.scale.setScalar(Math.max(1e-3, r0 + (r1 - r0) * e));
        mat.opacity = (inward ? Math.sin(Math.PI * Math.min(1, k * 1.15)) : Math.pow(1 - k, 1.4)) * 0.55;
      }, function () {
        decor.remove(ring); ring.geometry.dispose(); mat.dispose();
        var bi = billboards.indexOf(ring); if (bi >= 0) billboards.splice(bi, 1);
      }, delay);
    }
    function setGrow(o, g) { o.userData.grow = g; if (o.userData.breath !== 'scale') o.scale.setScalar(Math.max(1e-4, g)); }
    function trailFade(tr) {
      if (!tr || !tr.material.uniforms) return function () {};
      var u = tr.material.uniforms, b = u.uBase.value, tt = u.uTrail.value;
      return function (a) { u.uBase.value = b * a; u.uTrail.value = tt * a; };
    }
    function grow(objs, labels, trails, dir, dur, delay) {   // dir 1: 자라남, -1: 사그라듦
      var lo = labels.map(function (l) { return l.userData.baseOpacity != null ? l.userData.baseOpacity : l.material.opacity; });
      var tf = trails.map(trailFade);
      function step(k) {
        var g = dir > 0 ? easeOutBack(k) : 1 - easeInOut(k), a = dir > 0 ? clamp((k - 0.3) / 0.7, 0, 1) : 1 - clamp(k / 0.6, 0, 1);
        objs.forEach(function (o) { setGrow(o, g); });
        labels.forEach(function (l, q) { l.material.opacity = lo[q] * a; });
        tf.forEach(function (f) { f(dir > 0 ? clamp(k * 1.5, 0, 1) : 1 - k); });
      }
      if (dir > 0) step(0);   // 첫 장면부터 작게
      return addFx(dur, step, function () { if (dir > 0) objs.forEach(function (o) { delete o.userData.grow; if (o.userData.breath !== 'scale') o.scale.setScalar(1); }); }, delay);
    }
    function catObjs(i) {
      var c = M.cats[i], o = [], tr = [c.trail];
      if (isSolar) { if (c.sys) o.push(c.sys); c.subs.forEach(function (sb) { if (sb.moon) o.push(sb.moon); }); }
      else { if (c.sprite) o.push(c.sprite); c.subs.forEach(function (sb) { if (sb.sprite) o.push(sb.sprite); if (sb.ring) o.push(sb.ring); }); }
      return { objs: o, labels: catLabels[i] ? [catLabels[i]] : [], trails: tr.filter(Boolean) };
    }
    function subObjs(g) {
      var sb = M.subs[g], o = [];
      if (sb.moon) o.push(sb.moon); if (sb.sprite) o.push(sb.sprite); if (sb.ring) o.push(sb.ring);
      return { objs: o, labels: [], trails: sb.trail ? [sb.trail] : [] };
    }
    function subCenter(g) { return function () { return M.subs[g].center; }; }
    function catCenter(i) { return function () { return M.cats[i].center; }; }
    function moveItems(list, getFrom, getTo, dur, delay, done) {   // 자료 점을 from(i) → to(i)로
      if (!list.length) { if (done) done(); return; }
      addFx(dur, function (k) {
        var e = easeInOut(k);
        list.forEach(function (i) {
          var a = getFrom(i), b = getTo(i);
          pos[i * 3] = a.x + (b.x - a.x) * e; pos[i * 3 + 1] = a.y + (b.y - a.y) * e; pos[i * 3 + 2] = a.z + (b.z - a.z) * e;
        });
        geom.attributes.position.needsUpdate = true;
      }, function () { setPositions(mix); if (done) done(); }, delay);
    }

    // 다시 그린 지도: 예전 지도의 시계·회전·카메라를 그대로 이어 받음(새 자료가 들어와 다시 그릴 때 뚝 끊기지 않게, 12/02)
    function adopt(sv, live) {
      if (!sv || !sv.clock) return;
      var dT = sv.clock.t - t;
      t = sv.clock.t; lastInteract = sv.clock.lastInteract; spinF = sv.clock.spinF; nextNew += dT;
      if (live) {   // 만드는 동안 이미 잡아 둔 움직임은 같은 만큼 미룸(새 자료는 보이는 첫 장면부터 날아옴)
        if (newcomer) newcomer.t0 += dT;
        if (anim) anim.t0 += dT;
        if (mixAnim) mixAnim.t0 += dT;
        fx.forEach(function (f) { f.t0 += dT; });
      }
      if (sv.clock.revF != null && !focused) { revF = sv.clock.revF; moonF = sv.clock.moonF; }
      if (sv.view && !anim && !drag && !focused && !sv.view.focused) { cam.yaw = sv.view.yaw; cam.pitch = sv.view.pitch; cam.dist = clamp(sv.view.dist, V.minDist, V.maxDist); }
      if (sv.rot) {
        if (belt) belt.rotation.y = sv.rot.belt;
        if (sunMesh) sunMesh.rotation.y = sv.rot.sun;
        var dS = sv.rot.self - selfSpin; selfSpin = sv.rot.self;
        planets.concat(moons).forEach(function (p) { p.rotation.y += dS; });
      }
      if (live && sv.solar === isSolar) {
        M.cats.forEach(function (c) { var p0 = sv.cats && sv.cats[c.id]; if (p0) c.ang = p0.ang; });
        M.subs.forEach(function (sb) {
          if (sb.ref == null) return;
          if (sv.subs && sv.subs[sb.ref] != null) sb.ang = sv.subs[sb.ref];
          if (sb.orb && sv.orbs && sv.orbs[sb.ref] != null) sb.orb.a = sv.orbs[sb.ref];
        });
      }
      if (live) applyCamera();
    }
    var pv = opts.prev;
    adopt(pv, false);
    if (pv && pv.orbs && !isSolar) M.subs.forEach(function (sb) { if (sb.orb && sb.ref != null && pv.orbs[sb.ref] != null) sb.orb.a = pv.orbs[sb.ref]; });
    if (pv && pv.solar && isSolar) {
      M.cats.forEach(function (c) {
        var p0 = pv.cats && pv.cats[c.id];
        if (!p0) return;
        c.ang = p0.ang;
        if (!reduced && Math.abs(p0.orbitR - c.orbitR) > 0.01) { c.morph = { r0: p0.orbitR, r1: c.orbitR }; c.orbitR = p0.orbitR; }
      });
      M.subs.forEach(function (sb) { if (sb.ref != null && pv.subs && pv.subs[sb.ref] != null) sb.ang = pv.subs[sb.ref]; });
      var beltFrom = belt && pv.belt && !reduced ? pv.belt / ((M.belt.a + M.belt.b) / 2) : null;
      M.cats.forEach(function (c) { if (c.morph) c.trail.scale.setScalar(c.orbitR / c.morph.r1); });
      if (beltFrom) belt.scale.setScalar(beltFrom);
      solarPlace(M); placeSolarDecor(); setPositions(mix); placeSubDecor();
      if (M.cats.some(function (c) { return c.morph; }) || beltFrom) {
        addFx(1.7, function (k) {
          var e = easeInOut(k);
          M.cats.forEach(function (c) {
            if (!c.morph) return;
            c.orbitR = c.morph.r0 + (c.morph.r1 - c.morph.r0) * e; c.trail.scale.setScalar(c.orbitR / c.morph.r1);
          });
          if (beltFrom) belt.scale.setScalar(beltFrom + (1 - beltFrom) * e);
        }, function () {
          M.cats.forEach(function (c) { if (c.morph) { c.orbitR = c.morph.r1; c.trail.scale.setScalar(1); c.morph = null; } });
          if (belt) belt.scale.setScalar(1);
        });
      }
    }
    // 새로 생긴 분류
    if (opts.enter) {
      var en = opts.enter, ei;
      if (en.cat != null && (ei = catIdx(en.cat)) >= 0) {
        var co = catObjs(ei);
        grow(co.objs, co.labels, co.trails, 1, 1.25, 0.1);
        var cb = isSolar ? M.cats[ei].body : 1.2;
        ripple(catCenter(ei), cb * 1.3, catR(ei) * 2.6, ei, 1.6, 0.15);
        ripple(catCenter(ei), cb * 1.3, catR(ei) * 3.6, ei, 2.0, 0.45);
      } else if (en.sub != null && (ei = subIdx(en.sub)) >= 0) {
        var so = subObjs(ei);
        grow(so.objs, so.labels, so.trails, 1, 1.0, 0.1);
        ripple(subCenter(ei), 0.4, 3.2, M.subs[ei].cat, 1.4, 0.15);
      }
    }
    // 지운 분류에서 옮겨 온 자료: 들어온 곳(행성·위성 가운데)에서 제자리로 퍼짐
    if (opts.arrive && opts.arrive.items && opts.arrive.items.length && !reduced) {
      var want = {}, al = [];
      opts.arrive.items.forEach(function (r0) { want[r0] = 1; });
      for (var ai = 0; ai < N; ai++) if (want[M.items[ai].ref]) al.push(ai);
      var fromCat = opts.arrive.from === 'cat';
      moveItems(al, function (i) { return fromCat ? M.cats[M.items[i].cat].center : M.subs[M.items[i].sub].center; },
        function (i) { return M.items[i].posA; }, 1.1, 0.05);
    }

    rebuildLines();
    var cats = M.cats.map(function (c) { return { idx: c.idx, name: c.name, count: c.items.length, tint: catTint(c.idx) }; });

    /* 다시 그리지 않고 받아들이기(12/02 '새 자료가 들어올 때 뚝 끊김'): 분류 구조가 같으면 새 자료는 점만 더하고
       제목만 고침. 지도를 통째로 새로 만들면 0.5초쯤 화면이 멈춰서 회전이 끊겼음.
       분류가 생기거나 없어짐·자료를 옮기거나 지움·여유 자리 부족이면 false → 부르는 쪽이 이어서 다시 그림. */
    function absorb(data) {
      if (!data || !data.categories || M.real !== M.items.length || !(isSolar || layout === 'stars')) return false;
      var D = buildModel(data, opts.density);
      if (D.items.length !== D.real || D.cats.length !== M.cats.length) return false;
      for (var ci = 0; ci < D.cats.length; ci++) {
        var ca = M.cats[ci], cb = D.cats[ci];
        if (ca.id !== cb.id || ca.name !== cb.name || ca.subs.length !== cb.subs.length) return false;
        for (var j = 0; j < ca.subs.length; j++) if (ca.subs[j].ref !== cb.subs[j].ref || ca.subs[j].name !== cb.subs[j].name) return false;
      }
      var have = {}, seen = 0, fresh = [], k;
      for (k = 0; k < N; k++) { if (M.items[k].ref == null) return false; have[M.items[k].ref] = k; }
      for (k = 0; k < D.items.length; k++) {
        var src = D.items[k], i0 = have[src.ref];
        if (src.ref == null) return false;
        if (i0 == null) { fresh.push(src); continue; }
        if (M.items[i0].sub !== src.sub || M.items[i0].type !== src.type) return false;   // 옮긴 자료
        seen++;
      }
      if (seen !== N || N + fresh.length > CAP) return false;   // 지운 자료·자리 부족
      for (k = 0; k < D.items.length; k++) { var i1 = have[D.items[k].ref]; if (i1 != null) M.items[i1].title = D.items[k].title; }
      if (!fresh.length) return true;
      fresh.forEach(function (src) {
        var i = N, it = { id: i, title: src.title, type: src.type, cat: src.cat, sub: src.sub, days: src.days, synthetic: false, ref: src.ref,
          recency: clamp(1 - src.days / M.maxDays, 0, 1), dateStr: src.dateStr, phase: src.phase, mag: src.mag, whiten: src.whiten, related: [] };
        M.items.push(it); M.subs[it.sub].items.push(i); M.cats[it.cat].items.push(i); M.real++;
        var ri = rng(hstr('i' + it.ref));
        if (isSolar) solarItem(M, it, ri); else starsPlace(M, it, ri);
        aVis[i] = typeOn[it.type] ? 1 : 0; aSize[i] = TYPE_SIZE[it.type]; aType[i] = it.type; aPhase[i] = it.phase; aMag[i] = it.mag;
        aHL[i] = 0; flash[i] = 0;
        N++;
      });
      if (isSolar) solarPlace(M);
      geom.setDrawRange(0, N);
      if (memberLines) memberLines.geometry.setDrawRange(0, N * 2);
      ['aVis', 'aSize', 'aType', 'aPhase', 'aMag'].forEach(function (a) { geom.attributes[a].needsUpdate = true; });
      applyColors(); setPositions(mix); updateLines(); updateHL();
      cats.forEach(function (c) { c.count = M.cats[c.idx].items.length; });
      api.total = N; api.real = M.real;
      return true;
    }

    var api = {
      cats: cats, total: N, real: M.real, bloomOn: !!post, _M: M,
      absorb: absorb,
      search: search,
      select: function (id) { select(id); },
      highlightRefs: function (refs) {
        var want = {}, hits = [];
        (refs || []).forEach(function (r) { want[r] = 1; });
        for (var k = 0; k < N; k++) if (want[M.items[k].ref]) hits.push(k);
        return applyHits(hits);
      },
      flyIn: function (ref) {
        for (var k = 0; k < N; k++) if (M.items[k].ref === ref) { startNewcomer(k); return true; }
        return false;
      },
      setLabels: function (on) { labelsOn = !!on; },
      setBackground: function (on) { background = !!on; },
      snapshot: function () {   // 다시 그리기 전 자리(새 지도가 여기서 이어서 움직임)
        var cs = {}, ss = {};
        M.cats.forEach(function (c) { if (c.id != null) cs[c.id] = { orbitR: c.morph ? c.morph.r1 : c.orbitR, ang: c.ang }; });
        var os = {};
        M.subs.forEach(function (sb) { if (sb.ref != null) { ss[sb.ref] = sb.ang; if (sb.orb) os[sb.ref] = sb.orb.a; } });
        return { solar: isSolar, cats: cs, subs: ss, orbs: os, belt: M.belt ? (M.belt.a + M.belt.b) / 2 : null,
                 clock: { t: t, lastInteract: lastInteract, spinF: spinF, revF: revF, moonF: moonF },
                 view: intro ? { yaw: intro.to.yaw, pitch: intro.to.pitch, dist: intro.to.dist, focused: false }   // 날아오는 중이면 도착할 자리
                       : { yaw: cam.yaw, pitch: cam.pitch, dist: cam.dist, focused: focused },
                 rot: { belt: belt ? belt.rotation.y : 0, sun: sunMesh ? sunMesh.rotation.y : 0, self: selfSpin } };
      },
      vanish: function (what, dest) {   // 지운 분류가 사그라드는 동안 기다렸다가 끝나면 알려 줌
        return new Promise(function (resolve) {
          if (reduced) { resolve(); return; }
          var dur = 1.3, camDur = 2.4, gi, di, done = function () { setTimeout(resolve, 60); };
          quietDeselect(); focused = false; focusedCat = -1; itemView = null; subView = null; touch();
          animateTo({ yaw: cam.yaw + 0.3, pitch: V.pitch, dist: V.dist, target: new T.Vector3() }, camDur);
          anim.ease = easeInOut;
          if (what && what.cat != null && (gi = catIdx(what.cat)) >= 0) {
            var co = catObjs(gi);
            grow(co.objs, co.labels, co.trails, -1, dur);
            ripple(catCenter(gi), catR(gi) * 2.4, 0.2, gi, dur, 0, true);
            di = dest && dest.cat != null ? catIdx(dest.cat) : -1;
            var to = di >= 0 ? catCenter(di) : function () { return new T.Vector3(); };
            moveItems(M.cats[gi].items.slice(), function (i) { return M.items[i].posA; }, function () { return to(); }, dur * 0.95, 0.1);
            addFx(Math.max(dur, camDur), function () {}, done);   // 카메라가 다 물러난 뒤 다시 그림
          } else if (what && what.sub != null && (gi = subIdx(what.sub)) >= 0) {
            var so = subObjs(gi);
            grow(so.objs, so.labels, so.trails, -1, dur * 0.85);
            ripple(subCenter(gi), 3, 0.15, M.subs[gi].cat, dur * 0.85, 0, true);
            di = dest && dest.sub != null ? subIdx(dest.sub) : -1;
            var tos = di >= 0 ? subCenter(di) : catCenter(M.subs[gi].cat);
            moveItems(M.subs[gi].items.slice(), function (i) { return M.items[i].posA; }, function () { return tos(); }, dur * 0.85, 0.1);
            addFx(Math.max(dur, camDur), function () {}, done);
          } else resolve();
        });
      },
      showRef: function (ref) {   // '지도에서': 그 카테고리로 들어가 자료를 한쪽에 두고 보여 줌
        for (var k = 0; k < N; k++) if (M.items[k].ref === ref) {
          var cv = subView && focusedCat === M.items[k].cat ? { yaw: cam.yaw, pitch: cam.pitch } : catViewFor(M.items[k].cat);
          focused = true; focusedCat = M.items[k].cat; if (isSolar) revF = 0;
          select(k); focusItem(k, cv); return true;
        }
        return false;
      },
      unfocusItem: unfocusItem,
      backToCat: backToCat,
      focusSubRef: function (ref) { for (var g = 0; g < M.subs.length; g++) if (M.subs[g].ref === ref) { focusSub(g, true); return true; } return false; },
      isFocused: function () { return focused; },
      view: function () { var v = intro ? intro.to : cam; return { yaw: v.yaw, pitch: v.pitch, dist: v.dist }; },
      selectRef: function (ref) { for (var k = 0; k < N; k++) if (M.items[k].ref === ref) { select(k); return true; } return false; },
      focusCategory: focusCat,
      reset: function () { select(null); reset(); },
      setTimeView: function (on) {
        timeView = !!on; touch();
        mixAnim = { from: mix, to: timeView ? 1 : 0, t0: t, dur: reduced ? 0.2 : 0.8 };
      },
      setTypes: function (arr) {
        typeOn = [0, 1, 2, 3, 4].map(function (k) { return arr.indexOf(k) >= 0; });
        updateVis();
        if (selected != null && !typeOn[M.items[selected].type]) select(null);
      },
      setOptions: function (o) {
        if (o.rev) cfg.rev = o.rev;
        if (o.drift != null) cfg.drift = o.drift;
        if (o.tint != null && o.tint !== cfg.tint && !glow) {
          cfg.tint = o.tint; applyColors();
          cats.forEach(function (c) { c.tint = catTint(c.idx); });
          planets.forEach(function (p, i) { p.material.uniforms.uColor.value.set(catTint(i)); });
        }
        if (o.stars != null && starField) {
          cfg.stars = o.stars; starUniforms.uAmt.value = o.stars; starField.visible = o.stars > 0.01;
        }
        if (o.orbit != null) cfg.orbit = (isOrbit || isSolar) && !!o.orbit;
        if (o.planets != null && isOrbit && !glow && !!o.planets !== cfg.planets) { cfg.planets = !!o.planets; applyPlanets(); }
        if (o.bloom != null && post) { cfg.bloom = o.bloom; post.strength = o.bloom; }
      },
      dispose: function () {
        disposed = true;
        cancelAnimationFrame(raf);
        if (ro) ro.disconnect(); else window.removeEventListener('resize', resize);
        canvas.removeEventListener('pointerdown', onDown);
        canvas.removeEventListener('pointermove', onMove);
        canvas.removeEventListener('pointerup', onUp);
        canvas.removeEventListener('pointercancel', onUp);
        canvas.removeEventListener('pointerleave', onLeave);
        canvas.removeEventListener('wheel', onWheel);
        canvas.removeEventListener('keydown', onKey);
        canvas.removeEventListener('dblclick', onDbl);
        canvas.removeEventListener('contextmenu', onCtx);
        scene.traverse(function (o) {
          if (o.geometry) o.geometry.dispose();
          if (o.material) { if (o.material.map) o.material.map.dispose(); o.material.dispose(); }
        });
        if (post) post.dispose();
        renderer.dispose();
      }
    };
    Object.keys(api).forEach(function (k) {
      var f = api[k];
      if (typeof f !== 'function' || k === 'view' || k === 'snapshot' || k === 'dispose') return;
      api[k] = function () { wake(); return f.apply(this, arguments); };
    });
    return api;
  }

  window.StarcompassScene = { mount: mount, TYPE_LABEL: TYPE_LABEL };
})();
