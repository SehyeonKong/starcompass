/* 스타컴퍼스: 배경의 3D 지도 + 탭(넣기·검색·지도·달력·확인) */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var body = document.body;
  var prefs = JSON.parse(body.dataset.prefs || '{}');
  var view = { shape: prefs.shape || 'solar', look: 'rich' };   // 화려하게 고정(11/26 사용자)
  var QUALITY = { high: '높음', normal: '보통', saver: '절전' };
  var URL_RE = /^https?:\/\/\S+$/i;
  /* ---------- 움직임: 사라질 때도 천천히(.leaving 움직임이 끝나면 숨김, 12/02 사용자 요청) ---------- */
  function appear(el) { clearTimeout(el._leaveT); el.classList.remove('leaving'); el.hidden = false; }
  function vanish(el, then) {
    if (el.hidden || el.classList.contains('leaving')) return;
    el.classList.add('leaving');
    var ms = (parseFloat(getComputedStyle(el).animationDuration) || 0) * 1000;   // animationend는 안 올 때가 있어 시간으로
    el._leaveT = setTimeout(function () { el.hidden = true; el.classList.remove('leaving'); if (then) then(); }, ms);
  }
  function leaving(el) { return el.hidden || el.classList.contains('leaving'); }
  var calVersion = null, curSub = null, ctrl = null, graphData = null, graphVersion = null, pendingFly = [], lastQ = '', browseView = '';

  /* ---------- 탭 ---------- */
  var TABS = ['add', 'find', 'map', 'cal', 'check'];
  function show(tab, opts) {
    opts = opts || {};
    body.dataset.tab = tab;
    if (tab !== 'map' && !$('map-list').hidden) setList(false);
    TABS.forEach(function (t) {
      $('t-' + t).setAttribute('aria-selected', String(t === tab));
      $('p-' + t).hidden = t !== tab;
    });
    if (!opts.keepHash) history.replaceState(null, '', tab === 'add' ? '/' : '#' + tab);
    if (tab === 'add') setTimeout(function () { $('add-input').focus(); }, 30);
    if (tab === 'find') { if (!$('results').dataset.loaded) runSearch(''); setTimeout(function () { $('find-input').focus(); }, 30); }
    if (tab === 'check' && window.htmx) htmx.ajax('GET', '/f/review', { target: '#review', swap: 'innerHTML' });
    if (tab === 'cal') loadCal(calState.ym, calState.day);
    if (ctrl) {
      ctrl.setLabels(tab === 'map');   // 배경일 땐 이름표를 숨겨 가운데 글씨와 안 겹치게
      if (ctrl.setBackground) ctrl.setBackground(tab !== 'map');   // 배경일 땐 아껴 그리기(CPU)
      if (tab === 'map') { closeDrawer(); ctrl.highlightRefs([]); renderCats(); }
      else if (tab !== 'find') ctrl.highlightRefs([]);
      else highlightResults();
    }
  }
  document.querySelectorAll('.tabs [role=tab]').forEach(function (b) { b.addEventListener('click', function () { show(b.dataset.tab); }); });

  /* ---------- 알림 ---------- */
  var toastT;
  function toast(t, act) {   // act = { label, run }: 알림 옆 버튼(되돌리기 등), 그땐 조금 더 오래 보임
    var el = $('toast'); appear(el); el.textContent = t; clearTimeout(toastT);
    if (act) {
      var b = document.createElement('button'); b.type = 'button'; b.className = 'toast-act'; b.textContent = act.label;
      b.addEventListener('click', function () { vanish(el); clearTimeout(toastT); act.run(); });
      el.appendChild(b);
    }
    toastT = setTimeout(function () { vanish(el); }, act ? 9000 : 2600);
  }

  /* ---------- 넣기 ---------- */
  var add = $('add-input');
  function grow(el) { el.style.height = 'auto'; el.style.height = Math.min(el.scrollHeight, 200) + 'px'; }
  function save() {
    var text = add.value.trim();
    if (!text) return;
    var fd = new FormData(); fd.append('text', text); if (locked()) fd.append('private', '1');
    fetch('/api/text', { method: 'POST', body: fd }).then(function (r) {
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || '저장하지 못했어요'); return d; });
    }).then(function (d) {
      if (d.dup) { add.value = ''; grow(add); toast('이미 저장한 링크예요', { label: '열기', run: function () { openDrawer(d.id); } }); changed(); return; }
      var flew = flyText(add);   // 넣은 글자가 소행성처럼 날아감(정리가 끝나면 지도에서 자기 행성으로 들어옴)
      add.value = ''; grow(add);
      pendingFly.push(d.id);
      if (d.events && d.events.length) {   // 메모 속 기한은 바로 달력에(12/03 사용자 결정) → 틀렸으면 한 번에 되돌리기
        toast('달력에 넣었어요 · ' + d.events.map(function (e) { return e.title + ' ' + Number(e.day.slice(5, 7)) + '/' + Number(e.day.slice(8)); }).join(', '),
          { label: '되돌리기', run: function () {
            fetch('/api/ops/' + d.op + '/revert', { method: 'POST' }).then(function (r) { return r.json(); }).then(function (x) {
              toast(x.detail || '달력에서 뺐어요'); changed();
            });
          } });
      } else if (locked() || !flew) toast(locked() ? '비공개로 저장됨' : '저장됨');
      changed();
    }).catch(function (e) { toast(e.message); });
  }
  /* 넣은 글 → 유성(12/03 사용자 선택, 예전 '위로 슉 사라짐'이 볼품없다는 의견): 글자가 가루가 되며 한 점으로 빨려 들어
     밝은 유성 머리가 되고, 가늘고 끝이 뾰족한 꼬리를 남기며 하늘을 비스듬히 가로질러 마지막에 한 번 번쩍하고 타 없어짐.
     장노출 사진 속 유성처럼(흰 머리, 꼬리는 옅은 초록빛으로 식으며 잠깐 남음). 움직임 줄이기면 안 함 */
  var FLY_MAX = 220, METEOR_MS = 1250;
  function flyText(ta) {
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return false;
    if (!ta.value.trim() || !document.body.animate) return false;
    var r = ta.getBoundingClientRect(), cs = getComputedStyle(ta);
    var layer = document.createElement('div'); layer.className = 'fly-layer'; layer.setAttribute('aria-hidden', 'true');
    var m = document.createElement('div');   // 입력칸과 똑같이 줄바꿈되는 거울로 글자 자리를 잼
    ['fontFamily', 'fontSize', 'fontWeight', 'lineHeight', 'letterSpacing', 'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'wordBreak', 'color']
      .forEach(function (k) { m.style[k] = cs[k]; });
    m.style.cssText += ';position:absolute;box-sizing:border-box;white-space:pre-wrap;overflow-wrap:break-word;overflow:hidden;visibility:hidden';
    m.style.left = r.left + 'px'; m.style.top = r.top + 'px'; m.style.width = r.width + 'px'; m.style.height = r.height + 'px';
    Array.from(ta.value).slice(0, 2000).forEach(function (ch) { var sp = document.createElement('span'); sp.textContent = ch; m.appendChild(sp); });
    layer.appendChild(m); document.body.appendChild(layer);
    m.scrollTop = ta.scrollTop;
    var glyphs = [];
    Array.prototype.some.call(m.children, function (sp) {
      var b = sp.getBoundingClientRect();
      if (sp.textContent.trim() && b.width && b.bottom > r.top && b.top < r.bottom) glyphs.push({ ch: sp.textContent, x: b.left, y: b.top, w: b.width, h: b.height });
      return glyphs.length >= FLY_MAX;
    });
    m.remove();
    if (!glyphs.length) { layer.remove(); return false; }
    layer.style.font = cs.fontWeight + ' ' + cs.fontSize + '/' + cs.lineHeight + ' ' + cs.fontFamily; layer.style.color = cs.color;
    // 모이는 곳: 글자들 가운데(입력칸 안)
    var sx = 0, sy = 0;
    glyphs.forEach(function (g) { sx += g.x + g.w / 2; sy += g.y + g.h / 2; });
    var gx = Math.max(r.left + 24, Math.min(r.right - 24, sx / glyphs.length)), gy = Math.max(r.top + 10, Math.min(r.bottom - 10, sy / glyphs.length));
    var gap = Math.min(8, 320 / glyphs.length), gathered = 0;
    glyphs.forEach(function (g, i) {
      var el = document.createElement('span'); el.className = 'fly-g';
      el.style.left = g.x + 'px'; el.style.top = g.y + 'px'; el.style.lineHeight = g.h + 'px';
      var ch = document.createElement('span'); ch.className = 'fly-ch'; ch.textContent = g.ch;
      var dot = document.createElement('span'); dot.className = 'fly-dot';
      el.append(ch, dot); layer.appendChild(el);
      // 가운데로 빨려 듦: 살짝 떠올랐다가 옆으로 조금 휘며 빨라짐, 점점 작아져 한 점에 묻힘
      var dx = gx - (g.x + g.w / 2), dy = gy - (g.y + g.h / 2), d = Math.hypot(dx, dy) || 1;
      var sw = (Math.random() < 0.5 ? -1 : 1) * Math.min(40, d * 0.25);
      var mx = dx * 0.55 - dy / d * sw, my = dy * 0.55 + dx / d * sw - 4;
      var dur = 520 + Math.random() * 180, delay = i * gap, o = { duration: dur, delay: delay, fill: 'both' };
      el.animate([
        { transform: 'translate(0,0) scale(1)', easing: 'cubic-bezier(.3,0,.6,1)' },
        { transform: 'translate(0,-5px) scale(1.04)', offset: 0.14, easing: 'cubic-bezier(.5,0,.9,.6)' },
        { transform: 'translate(' + mx + 'px,' + my + 'px) scale(.55)', offset: 0.62, easing: 'cubic-bezier(.4,0,.9,.5)' },
        { transform: 'translate(' + dx + 'px,' + dy + 'px) scale(.2)' }
      ], o);
      ch.animate([{ opacity: 1 }, { opacity: 1, offset: 0.12 }, { opacity: 0, offset: 0.42 }, { opacity: 0 }], o);
      dot.animate([{ opacity: 0 }, { opacity: 0, offset: 0.18 }, { opacity: 0.9, offset: 0.4 }, { opacity: 0.9, offset: 0.85 }, { opacity: 0 }], o);
      gathered = Math.max(gathered, delay + dur);
    });
    meteor(layer, gx, gy, gathered);
    ta.classList.add('launching');   // 글자가 떠나는 동안 안내 글은 비워 둠
    setTimeout(function () { ta.classList.remove('launching'); }, 700);
    setTimeout(function () { layer.remove(); }, gathered + METEOR_MS + 2600);
    return true;
  }
  /* 유성: 캔버스에 머리(빛 점) + 지나온 자리(꼬리)를 그림. 꼬리는 지난 위치마다 나이에 따라 옅고 가늘어짐 */
  function meteor(layer, x0, y0, t0) {
    var W = window.innerWidth, H = window.innerHeight, dpr = Math.min(2, window.devicePixelRatio || 1);
    var cv = document.createElement('canvas'); cv.className = 'fly-canvas';
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); layer.appendChild(cv);
    var c = cv.getContext('2d'); if (!c) return;
    c.scale(dpr, dpr);
    var ang = -(0.28 + Math.random() * 0.17), ux = Math.cos(ang), uy = Math.sin(ang);   // 오른쪽 위로 16~26도
    var L = Math.max(460, Math.min((W - x0) / ux, (y0 + 40) / -uy) * 0.95);   // 화면 끝 조금 앞에서 타 없어짐
    var start = performance.now() + t0 - 140, hist = [];
    function sm(a, b, x) { x = Math.max(0, Math.min(1, (x - a) / (b - a))); return x * x * (3 - 2 * x); }
    function bright(t) { return sm(0, 0.1, t) * (1 - sm(0.72, 1, t)) * 0.85 + 0.75 * Math.exp(-Math.pow((t - 0.8) / 0.06, 2)); }   // 끝에서 한 번 번쩍
    function frame(now) {
      if (!cv.isConnected) return;
      var dt = now - start, t = dt / METEOR_MS;
      c.clearRect(0, 0, W, H); c.globalCompositeOperation = 'lighter'; c.lineCap = 'round';
      if (t >= 0 && t <= 1) {
        var k = L * (0.3 * t + 0.7 * t * t);   // 점점 빨라짐
        hist.push({ x: x0 + ux * k, y: y0 + uy * k, b: bright(t), at: now });
      }
      var live = 0;
      for (var i = 1; i < hist.length; i++) {
        var p = hist[i - 1], q = hist[i], age = now - q.at;
        var a = q.b * (Math.exp(-age / 330) * 0.9 + Math.exp(-age / 1400) * 0.1);   // 빨리 식는 빛 + 잠깐 남는 옅은 흔적
        if (a < 0.006) continue;
        live++;
        var cool = Math.min(1, age / 300), rr = Math.round(255 - 70 * cool), gg = Math.round(250 + 5 * cool), bb = Math.round(238 - 20 * cool);
        c.strokeStyle = 'rgba(' + rr + ',' + gg + ',' + bb + ',' + (a * 0.14).toFixed(3) + ')'; c.lineWidth = 6 + 8 * a;   // 옅은 번짐
        c.beginPath(); c.moveTo(p.x, p.y); c.lineTo(q.x, q.y); c.stroke();
        c.strokeStyle = 'rgba(' + rr + ',' + gg + ',' + bb + ',' + Math.min(1, a).toFixed(3) + ')'; c.lineWidth = 0.5 + 1.7 * a;   // 가는 심
        c.beginPath(); c.moveTo(p.x, p.y); c.lineTo(q.x, q.y); c.stroke();
      }
      var hb = t < 0 ? 0.55 * sm(-260 / METEOR_MS, 0, t) : t <= 1 ? bright(t) : 0;   // 모이는 동안 머리가 차오름
      if (hb > 0.01) {
        var h = t < 0 ? { x: x0, y: y0 } : hist[hist.length - 1], R = 4 + 16 * hb;
        var halo = c.createRadialGradient(h.x, h.y, 0, h.x, h.y, R * 3);   // 머리 둘레 넓고 옅은 빛
        halo.addColorStop(0, 'rgba(255,244,225,' + (hb * 0.14).toFixed(3) + ')'); halo.addColorStop(1, 'rgba(255,244,225,0)');
        c.fillStyle = halo; c.beginPath(); c.arc(h.x, h.y, R * 3, 0, Math.PI * 2); c.fill();
        var gr = c.createRadialGradient(h.x, h.y, 0, h.x, h.y, R);
        gr.addColorStop(0, 'rgba(255,252,244,' + Math.min(1, hb).toFixed(3) + ')');
        gr.addColorStop(0.25, 'rgba(255,240,215,' + (hb * 0.45).toFixed(3) + ')');
        gr.addColorStop(1, 'rgba(255,230,200,0)');
        c.fillStyle = gr; c.beginPath(); c.arc(h.x, h.y, R, 0, Math.PI * 2); c.fill();
      }
      if (t < 1 || live) requestAnimationFrame(frame);
      else c.clearRect(0, 0, W, H);
    }
    requestAnimationFrame(frame);
  }
  add.addEventListener('input', function () { grow(add); });
  add.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229 || e.shiftKey) return;   // 한글 조합 중·Shift는 줄바꿈
    e.preventDefault(); save();
  });
  $('add-send').addEventListener('click', save);
  (function () {
    var tg = $('recent-toggle'), list = $('recent');
    function setOpen(open) {
      list.hidden = !open; tg.setAttribute('aria-expanded', String(open));
      try { localStorage.setItem('sc.recentOpen', open ? '1' : '0'); } catch (e) {}
    }
    var saved = null; try { saved = localStorage.getItem('sc.recentOpen'); } catch (e) {}
    if (saved === '1') setOpen(true);
    tg.addEventListener('click', function () { setOpen(list.hidden); });
  })();

  function upload(files, priv) {
    if (!files || !files.length) return;
    var fd = new FormData();
    Array.prototype.forEach.call(files, function (f) { fd.append('files', f, f.name); });
    fd.append('private', priv ? '1' : '0');
    fetch('/api/files', { method: 'POST', body: fd }).then(function (r) {
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || '올리지 못했어요'); return d; });
    }).then(function (d) {
      pendingFly = pendingFly.concat(d.ids);
      var dn = (d.dups || []).length;
      toast((d.ids.length ? '파일 ' + d.ids.length + '개 저장됨' : '') + (dn ? (d.ids.length ? ' · ' : '') + '이미 있는 파일 ' + dn + '개' : '') +
            (d.events ? (d.ids.length || dn ? ' · ' : '') + '일정 ' + d.events + '개 추가됨' : '') + (priv ? ' · 비공개' : ''),
            dn === 1 && !d.ids.length ? { label: '열기', run: function () { openDrawer(d.dups[0]); } } : null);
      if (d.events) htmx.trigger(document.body, 'sc-cal');
      if (body.dataset.tab !== 'add') show('add');
      changed();
    }).catch(function (e) { toast(e.message); });
  }
  $('pick').addEventListener('click', function () { $('file').click(); });
  $('file').addEventListener('change', function () { upload($('file').files, locked()); $('file').value = ''; });
  // 자물쇠: 켜 두면 글·파일·붙여넣기가 비공개로(맥 안에서만 정리, Claude에 안 보냄). 끌어다 놓을 땐 ⌥도 됨
  function locked() { return $('lock').getAttribute('aria-pressed') === 'true'; }
  $('lock').addEventListener('click', function () {
    var on = !locked(); $('lock').setAttribute('aria-pressed', String(on));
    add.placeholder = on ? '비공개로 넣기 · Claude에 안 보내요' : '링크, 메모, 무엇이든';
    toast(on ? '비공개로 넣기 켬' : '비공개로 넣기 끔');
  });
  var depth = 0, drop = $('drop');
  function hasFiles(e) { return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], 'Files') >= 0; }
  window.addEventListener('dragenter', function (e) { if (hasFiles(e)) { depth++; drop.hidden = false; } });
  window.addEventListener('dragleave', function () { depth = Math.max(0, depth - 1); if (!depth) drop.hidden = true; });
  window.addEventListener('dragover', function (e) { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener('drop', function (e) { if (!hasFiles(e)) return; e.preventDefault(); depth = 0; drop.hidden = true; upload(e.dataTransfer.files, e.altKey || locked()); });
  // ⌘V 사진 붙여넣기(FR-C7): 넣기 칸에서 클립보드에 사진(스크린샷 등)이 있으면 파일로 저장. 글이면 평소대로
  $('add-input').addEventListener('paste', function (e) {
    var items = (e.clipboardData && e.clipboardData.items) || [], imgs = [];
    Array.prototype.forEach.call(items, function (it) {
      if (it.kind === 'file' && /^image\//.test(it.type)) { var f = it.getAsFile(); if (f) imgs.push(f); }
    });
    if (!imgs.length) return;
    e.preventDefault();
    var d = new Date(), pad = function (n) { return (n < 10 ? '0' : '') + n; };
    var stamp = d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + pad(d.getMinutes());
    upload(imgs.map(function (f, i) {
      var ext = (f.type.split('/')[1] || 'png').replace('jpeg', 'jpg');
      return new File([f], '붙여넣은 사진 ' + stamp + (imgs.length > 1 ? ' ' + (i + 1) : '') + '.' + ext, { type: f.type });
    }), locked());
  });

  /* ---------- 검색 ---------- */
  var find = $('find-input'), findT;
  var scope = null;   // 대분류·소분류를 열어 둔 채 찾으면 그 안에서만: {view, name}
  function setScope(view, name) {
    var was = scope ? scope.view : '';
    scope = view ? { view: view, name: name || (scope && scope.view === view ? scope.name : '') } : null;
    $('scope-chip').hidden = !scope;
    $('scope-name').textContent = scope ? scope.name : '';
    find.placeholder = scope ? scope.name + '에서 검색' : '무엇을 찾을까요?';
    if (was !== (scope ? scope.view : '')) { $('answer-box').innerHTML = ''; askedQ = ''; }   // 범위가 바뀌면 지난 답은 치움
  }
  function clearScope() { setScope(null); runSearch(find.value.trim(), ''); find.focus(); }
  function runSearch(q, viewKey) {
    if (viewKey === undefined) viewKey = scope ? scope.view : '';
    else if (!viewKey) setScope(null);
    lastQ = q; browseView = viewKey || '';
    var url = '/f/search?q=' + encodeURIComponent(q) + (viewKey ? '&view=' + encodeURIComponent(viewKey) : '') + filtQS();
    $('results').dataset.loaded = '1';
    htmx.ajax('GET', url, { target: '#results', swap: 'innerHTML' });
    homeBtn();
  }
  function homeBtn() {   // 검색어나 Claude 답이 있으면 '처음으로'를 보임(대분류 보기는 자기 ←가 있음)
    $('find-home').hidden = !(find.value.trim() || lastQ || $('answer-box').children.length);
  }
  function resetFind() {   // 처음 검색 화면(대분류)으로
    clearTimeout(findT); find.value = ''; askedQ = '';
    $('answer-box').innerHTML = '';
    runSearch('');
    $('find-scroll').scrollTop = 0;
    find.focus();
  }
  // 거르기(FR-S6): 기간·형식·메모 있음·출처 사이트(링크 많은 8곳, /f/sites). 단어 검색·뜻으로 찾기 모두에. 켜져 있으면 버튼에 점
  var filt = { since: '', fmt: '', memo: '', site: '' };
  function filtQS() {
    return ['since', 'fmt', 'memo', 'site'].map(function (k) { return filt[k] ? '&' + k + '=' + encodeURIComponent(filt[k]) : ''; }).join('');
  }
  function filtOn() { return !!(filt.since || filt.fmt || filt.memo || filt.site); }
  function filtSync() {
    document.querySelectorAll('#filt-pop [data-f]').forEach(function (g) {
      g.querySelectorAll('[data-v]').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.v === filt[g.dataset.f])); });
    });
    $('filt-btn').classList.toggle('on', filtOn());
  }
  $('filt-btn').addEventListener('click', function (e) {
    e.stopPropagation();
    var p = $('filt-pop'); p.hidden = !p.hidden; $('filt-btn').setAttribute('aria-expanded', String(!p.hidden));
  });
  document.body.addEventListener('htmx:afterSwap', function (e) { if (e.target.id === 'filt-sites') filtSync(); });   // 출처 목록을 새로 받으면 고른 것 표시
  $('filt-pop').addEventListener('click', function (e) {
    var b = e.target.closest('[data-v]'); if (!b) return;
    filt[b.closest('[data-f]').dataset.f] = b.dataset.v; filtSync();
    runSearch(find.value.trim());
  });
  document.addEventListener('click', function (e) {
    if (e.target.closest('[data-filt-clear]')) { filt = { since: '', fmt: '', memo: '', site: '' }; filtSync(); runSearch(find.value.trim()); return; }
    var p = $('filt-pop');
    if (!p.hidden && !e.target.closest('#filt-pop') && !e.target.closest('#filt-btn')) { p.hidden = true; $('filt-btn').setAttribute('aria-expanded', 'false'); }
  });
  // 뜻으로 찾기(Enter만): 단어 검색 결과를 먼저 보이고, Claude가 풀고 고른 결과로 바꿔 끼움. 새 검색이 오면 앞 것은 버림
  var smartN = 0;
  function smartSearch(q) {
    if (!q) return;
    var n = ++smartN, view = scope ? scope.view : '';
    var wait = setTimeout(function () {
      if (n !== smartN) return;
      var w = document.createElement('p'); w.className = 'smart-h wait'; w.innerHTML = '<span class="smart-dot" aria-hidden="true"></span>Claude가 고르는 중';
      var box = $('results'); if (box && !box.querySelector('.smart-h')) box.prepend(w);
    }, 400);
    fetch('/f/search/smart?q=' + encodeURIComponent(q) + (view ? '&view=' + encodeURIComponent(view) : '') + filtQS()).then(function (r) {
      clearTimeout(wait);
      if (r.status !== 200) { var w = $('results').querySelector('.smart-h.wait'); if (w) w.remove(); return null; }
      return r.text();
    }).then(function (html) {
      if (html === null || html === undefined || n !== smartN || q !== lastQ) return;
      var box = $('results'); box.innerHTML = html; htmx.process(box);
    }).catch(function () { clearTimeout(wait); });
  }
  var askedQ = '';
  function askClaude(q, force) {   // 부탁이면(또는 ✦) 구독 Claude가 내 자료를 근거로 답함
    if (!q || (q === askedQ && !force)) return;
    var fd = new FormData(); fd.append('q', q); fd.append('force', force ? '1' : '0'); fd.append('view', scope ? scope.view : '');
    fetch('/api/ask', { method: 'POST', body: fd }).then(function (r) { return r.json(); }).then(function (d) {
      if (!d.id) return;
      askedQ = q;
      htmx.ajax('GET', '/f/answer/' + d.id, { target: '#answer-box', swap: 'innerHTML' }).then(homeBtn);
    });
  }
  find.addEventListener('input', function () {
    clearTimeout(findT); findT = setTimeout(function () { runSearch(find.value.trim()); }, 220);
    if (find.value.trim() !== askedQ) { $('answer-box').innerHTML = ''; askedQ = ''; }   // 말이 바뀌면 지난 답은 치움
    homeBtn();
  });
  find.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) {
      clearTimeout(findT); runSearch(find.value.trim()); askClaude(find.value.trim(), false); smartSearch(find.value.trim());
    }
    if (e.key === 'Escape' && $('drawer').hidden && !$('find-home').hidden) { e.stopPropagation(); resetFind(); }
  });
  $('find-home').addEventListener('click', resetFind);
  if ($('inbox-open')) $('inbox-open').addEventListener('click', function () { fetch('/api/inbox/open', { method: 'POST' }); });
  $('scope-chip').addEventListener('click', clearScope);
  $('answer-box').addEventListener('click', function (e) {   // 답 속 [1]·[E2]를 누르면 그 근거를 엶
    var c = e.target.closest('.cite'); if (!c) return;
    var srcs = Array.prototype.slice.call($('answer-box').querySelectorAll('.src'));
    var hit = srcs.filter(function (b) { return b.querySelector('.src-n').textContent.trim() === c.dataset.cite; })[0];
    if (hit) hit.click();
  });
  $('ask-btn').addEventListener('click', function () { var q = find.value.trim(); if (!q) { find.focus(); return; } runSearch(q); askClaude(q, true); });
  function highlightResults() {
    if (!ctrl) return;
    var w = document.querySelector('#results .result-wrap');
    var ids = w && w.dataset.hits ? w.dataset.hits.split(',').filter(Boolean).map(Number) : [];
    ctrl.highlightRefs(ids);
  }
  document.body.addEventListener('htmx:afterSwap', function (e) {
    if (e.detail.target.id === 'results') {
      var sw = e.detail.target.querySelector('.result-wrap');
      if (sw && sw.dataset.scopeName) setScope(sw.dataset.scope, sw.dataset.scopeName);
      if (body.dataset.tab === 'find') highlightResults();
    }
  });

  /* ---------- 서랍(자료 하나) ---------- */
  var fromSub = null;   // 지도에서 소분류 → 자료로 들어왔으면 {id, name}
  var optsFor = null;   // 옵션을 열어 둔 자료 — 분류·메모를 바꿔 다시 그려도 옵션 화면 유지
  function setOpts(sheet, open) {
    if (!sheet) return;
    sheet.querySelector('.it-main').hidden = open; sheet.querySelector('.it-opts').hidden = !open;
    optsFor = open ? sheet.dataset.itemId : null;
    $('drawer').scrollTop = 0;
  }
  function jumpToLoc(i) {   // 검색에서 연 자료: 낱말이 나온 쪽·슬라이드·시트로(FR-S13)
    var h = document.getElementById('loc-' + i); if (!h) return;
    var r = h.closest('[data-clamp]');
    if (r && r.classList.contains('clamped')) { r.classList.remove('clamped'); var b = r.querySelector('[data-more]'); if (b) b.textContent = '접기'; }
    h.classList.add('flash'); h.scrollIntoView({ block: 'start' });
  }
  function clampRead(root) {   // 내용이 길면 접고 '더 보기'
    root.querySelectorAll('[data-clamp]').forEach(function (r) {
      var t = r.querySelector('.read-txt'), b = r.querySelector('[data-more]');
      var lh = parseFloat(getComputedStyle(t).lineHeight) || 28;
      if (t.scrollHeight > lh * 8) { r.classList.add('clamped'); b.hidden = false; }
    });
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-more]'); if (!b) return;
    var r = b.closest('[data-clamp]'), t = r.querySelector('.read-txt'), from = t.offsetHeight;
    var open = r.classList.toggle('clamped');   // true = 다시 접음
    b.textContent = open ? '더 보기' : '접기';
    var to = open ? t.offsetHeight : t.scrollHeight;   // 바뀐 뒤 높이까지 천천히(끝나면 원래 규칙으로)
    t.classList.remove('moving'); t.style.maxHeight = from + 'px'; void t.offsetHeight;
    t.classList.add('moving'); t.style.maxHeight = to + 'px';
    clearTimeout(t._mt); t._mt = setTimeout(function () { t.classList.remove('moving'); t.style.maxHeight = ''; }, 1000);
  });
  // 접힌 칸(details)을 눌러 펼칠 때만 내용이 살짝 내려오며 나타남(목록을 새로 그릴 땐 그대로)
  document.addEventListener('click', function (e) {
    var sm = e.target.closest('summary'), d = sm && sm.parentNode; if (!d || d.tagName !== 'DETAILS') return;
    d.classList.add('unfolding'); clearTimeout(d._uT); d._uT = setTimeout(function () { d.classList.remove('unfolding'); }, 800);
  });
  var drawerFresh = false, freshT;
  document.body.addEventListener('htmx:afterSwap', function (e) {
    if (e.detail.target.id !== 'drawer-body') return;
    if (drawerFresh) {
      var db = e.detail.target; drawerFresh = false;
      db.classList.remove('fresh'); void db.offsetWidth; db.classList.add('fresh');
      clearTimeout(freshT); freshT = setTimeout(function () { db.classList.remove('fresh'); }, 800);
    }
    clampRead(e.detail.target);
    var sh = e.detail.target.querySelector('.it');
    if (sh && optsFor && sh.dataset.itemId === optsFor) setOpts(sh, true);
  });
  function openDrawer(id, sub, loc) {
    optsFor = null;
    fromSub = sub || null;
    $('drawer-back').hidden = !fromSub; if (fromSub) $('drawer-back-name').textContent = fromSub.name;
    appear($('drawer')); drawerFresh = true; body.classList.add('drawer-open');
    var req = htmx.ajax('GET', '/f/item/' + id, { target: '#drawer-body', swap: 'innerHTML' });
    if (loc !== null && loc !== undefined && req && req.then) req.then(function () { jumpToLoc(loc); });
    if (ctrl && body.dataset.tab !== 'map') ctrl.highlightRefs([id]);
  }
  function openSubDrawer(subId) {
    fromSub = null; $('drawer-back').hidden = true;
    appear($('drawer')); drawerFresh = true; body.classList.add('drawer-open');
    htmx.ajax('GET', '/f/sub/' + subId, { target: '#drawer-body', swap: 'innerHTML' });
  }
  $('drawer-back').addEventListener('click', function () {   // 자료 → 소분류 목록으로
    if (!fromSub) return;
    var s = fromSub; openSubDrawer(s.id);
    if (ctrl && body.dataset.tab === 'map') ctrl.unfocusItem();
  });
  function closeDrawer() {
    if (leaving($('drawer'))) return;
    vanish($('drawer')); drawerFresh = false; body.classList.remove('drawer-open'); fromSub = null; curSub = null; $('drawer-back').hidden = true;
    if (ctrl && body.dataset.tab === 'map') ctrl.backToCat();   // 카테고리 화면으로 돌아감
    if (ctrl && body.dataset.tab === 'find') highlightResults();
    else if (ctrl && body.dataset.tab !== 'map') ctrl.highlightRefs([]);
  }
  $('drawer-close').addEventListener('click', closeDrawer);
  document.body.addEventListener('sc-close', closeDrawer);
  document.body.addEventListener('htmx:responseError', function (e) {   // 막힌 버튼(폰에서 맥 전용 등)도 이유를 알림으로
    var x = e.detail && e.detail.xhr; if (!x) return;
    var msg = '하지 못했어요';
    try { msg = JSON.parse(x.responseText).detail || msg; } catch (err) { /* 글자 그대로 */ }
    toast(msg);
  });
  document.body.addEventListener('sc-toast', function (e) {   // 서버가 보낸 알림(되돌리기 = 그 op 되돌리기)
    var d = e.detail || {};
    toast(d.text || '', d.op ? { label: '되돌리기', run: function () {
      fetch('/api/ops/' + d.op + '/revert', { method: 'POST' }).then(function (r) { return r.json(); }).then(function (x) {
        toast(x.detail || '되돌렸어요'); htmx.trigger(document.body, 'sc-changed');
      });
    } } : null);
  });
  // 새 문서(D36): 서랍에 빈 편집기 → 저장하면 그 문서 서랍으로
  $('new-doc').addEventListener('click', function () {
    appear($('drawer')); drawerFresh = true; body.classList.add('drawer-open'); $('drawer-back').hidden = true;
    htmx.ajax('GET', '/f/newdoc', { target: '#drawer-body', swap: 'innerHTML' }).then(function () { var t = $('nd-title'); if (t) t.focus(); });
  });
  document.addEventListener('submit', function (e) {
    if (e.target.id !== 'newdoc-form') return;
    e.preventDefault();
    var fd = new FormData(e.target); if (locked()) fd.append('private', '1');
    fetch('/api/docs', { method: 'POST', body: fd }).then(function (r) {
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || '저장하지 못했어요'); return d; });
    }).then(function (d) { toast('문서 저장됨'); openDrawer(d.id); changed(); }).catch(function (e2) { toast(e2.message); });
  });
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-doc-edit]');
    if (b) { var f = b.parentNode.querySelector('[data-doc-form]'); if (f) { f.hidden = !f.hidden; b.textContent = f.hidden ? '문서 고치기' : '닫기'; } return; }
    var t = e.target.closest('[data-tag]');   // 태그 모음 → 그 태그로 찾기
    if (t) { find.value = t.dataset.tag; runSearch(t.dataset.tag); homeBtn(); }
  });
  document.addEventListener('click', function (e) {   // 찾기 첫 화면 → 휴지통
    if (!e.target.closest('[data-trash]')) return;
    htmx.ajax('GET', '/f/trash', { target: '#results', swap: 'innerHTML' });
  });

  /* ---------- 클릭 모음 ---------- */
  document.addEventListener('click', function (e) {
    var evb = e.target.closest('[data-event]');
    if (evb && !e.target.closest('#calbox')) { openEventDrawer(evb.getAttribute('data-event')); return; }
    var sg = e.target.closest('[data-song]');   // 곡 카드(음악 작업 파일 묶음)
    if (sg) { openSongDrawer(sg.getAttribute('data-song')); return; }
    var it = e.target.closest('[data-item]');
    if (it) {
      var id = Number(it.getAttribute('data-item')), fs = it.getAttribute('data-from-sub');
      var sheet = it.closest('.sub-sheet'), sub = fs && sheet ? { id: Number(fs), name: sheet.dataset.subName } : null;
      if (ctrl && body.dataset.tab === 'map') {   // 지도에서도 그 자료로 (서랍은 onSelect가 엶)
        curSub = sub ? { ref: sub.id, name: sub.name } : null;
        if (ctrl.showRef(id)) return;
      }
      openDrawer(id, sub, it.getAttribute('data-loc'));
      return;
    }
    if (e.target.closest('[data-scope-clear]')) { clearScope(); return; }
    var v = e.target.closest('[data-view]');
    if (v) { runSearch('', v.getAttribute('data-view')); return; }
    var m = e.target.closest('[data-show-on-map]');
    if (m) { var ref = Number(m.getAttribute('data-show-on-map')); show('map'); if (ctrl) ctrl.showRef(ref); return; }
    var op = e.target.closest('[data-opts]');   // 자료 서랍: 옵션(분류·메모·삭제) ↔ 보기
    if (op) { var sh = op.closest('.it'); setOpts(sh, sh.querySelector('.it-opts').hidden); return; }
    var two = e.target.closest('[data-two-step]');
    if (two && !two.dataset.armed) {
      e.preventDefault(); two.dataset.armed = '1'; two.textContent = '한 번 더 누르면 삭제';
      setTimeout(function () { delete two.dataset.armed; two.textContent = '삭제'; }, 3500);
      return;
    }
    var pop = $('gear-pop');
    if (!pop.hidden && !e.target.closest('#gear-pop') && !e.target.closest('#gear')) { pop.hidden = true; $('gear').setAttribute('aria-expanded', 'false'); }
    if (!catPop.hidden && !e.target.closest('#cat-pop') && !e.target.closest('#add-cat')) closeCatPop();
  });
  $('gear').addEventListener('click', function () {
    $('cat-pop').hidden = true;
    var pop = $('gear-pop'); pop.hidden = !pop.hidden; $('gear').setAttribute('aria-expanded', String(!pop.hidden));
  });
  $('seed').addEventListener('click', function () {
    $('seed').disabled = true;
    fetch('/api/seed', { method: 'POST' }).then(function (r) { return r.json(); }).then(function (d) {
      toast('예시 ' + d.added + '개 추가됨'); $('seed').hidden = true; $('gear-pop').hidden = true; changed();
    });
  });

  /* ---------- 달력 ---------- */
  var calState = { ym: '', day: '' };
  function loadCal(ym, day) {
    calState.ym = ym || ''; calState.day = day || '';
    htmx.ajax('GET', '/f/cal?ym=' + encodeURIComponent(calState.ym) + '&d=' + encodeURIComponent(calState.day), { target: '#calbox', swap: 'innerHTML' });
  }
  document.body.addEventListener('sc-cal', function () { loadCal(calState.ym, calState.day); });
  $('calbox').addEventListener('click', function (e) {
    var d = e.target.closest('[data-day], [data-ym]');   // 날짜 칸·‹ ›·오늘 (화살표는 data-ym만 있음 → 그 달 1일)
    if (d) { loadCal(d.getAttribute('data-ym') || '', d.getAttribute('data-day') || ''); return; }
    var ev = e.target.closest('[data-event]');
    if (ev) { e.stopPropagation(); openEventDrawer(ev.getAttribute('data-event')); }
  });
  $('calbox').addEventListener('submit', function (e) {
    if (e.target.id !== 'ev-add') return;
    e.preventDefault();
    var fd = new FormData(e.target);
    if (!String(fd.get('text') || '').trim()) return;
    fetch('/api/events', { method: 'POST', body: fd }).then(function (r) {
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || '넣지 못했어요'); return d; });
    }).then(function (d) {
      toast(d.title + ' 추가됨');
      loadCal(d.day.slice(0, 7), d.day);
      setTimeout(function () { var i = $('ev-text'); if (i) i.focus(); }, 120);
    }).catch(function (e2) { toast(e2.message); });
  });
  function openSongDrawer(id) {
    fromSub = null; $('drawer-back').hidden = true;
    appear($('drawer')); drawerFresh = true; body.classList.add('drawer-open');
    htmx.ajax('GET', '/f/song/' + id, { target: '#drawer-body', swap: 'innerHTML' });
  }
  function openEventDrawer(id) {
    fromSub = null; $('drawer-back').hidden = true;
    appear($('drawer')); drawerFresh = true; body.classList.add('drawer-open');
    htmx.ajax('GET', '/f/event/' + id, { target: '#drawer-body', swap: 'innerHTML' });
  }

  /* ---------- ⚙ 호서대 LMS 달력 ---------- */
  function lmsResult(d) {
    $('lms-note').textContent = d.note || ''; $('lms-sync').hidden = false;
    toast(d.ok === false ? 'LMS ' + d.note : 'LMS · ' + (d.note || '저장됨'));
    htmx.trigger(document.body, 'sc-cal'); htmx.trigger(document.body, 'sc-changed');
  }
  function lmsPost(url, fd) {
    $('lms-note').textContent = '가져오는 중…';
    return fetch(url, { method: 'POST', body: fd }).then(function (r) {
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || '실패'); return d; });
    }).then(lmsResult).catch(function (e) { $('lms-note').textContent = e.message; toast(e.message); });
  }
  $('lms-form').addEventListener('submit', function (e) {
    e.preventDefault();
    var v = $('lms-url').value.trim(); if (!v) return;
    lmsPost('/api/lms', new FormData($('lms-form'))).then(function () { $('lms-url').value = ''; $('lms-url').placeholder = '연결됨 · 바꾸려면 새 주소'; });
  });
  $('lms-sync').addEventListener('click', function () { lmsPost('/api/lms/sync', new FormData()); });

  /* ---------- ⚙ 아이폰 달력 ---------- */
  var phoneBox = $('phone-box');
  function phoneRefresh() {
    htmx.ajax('GET', '/f/phone', { target: '#phone-box', swap: 'innerHTML' });
    htmx.trigger(document.body, 'sc-cal'); htmx.trigger(document.body, 'sc-changed');
  }
  function phonePost(url, fd, wait) {
    var note = $('phone-note');
    if (note && wait) note.textContent = wait;
    return fetch(url, { method: 'POST', body: fd || new FormData() }).then(function (r) {
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || '실패'); return d; });
    }).then(function (d) { phoneRefresh(); return d; })
      .catch(function (e) { if ($('phone-note')) $('phone-note').textContent = e.message; toast(e.message); });
  }
  if (phoneBox) {
    phoneBox.addEventListener('click', function (e) {
      var b = e.target.closest('[data-phone]'); if (!b) return;
      var act = b.dataset.phone;
      if (act === 'connect') {
        b.disabled = true;
        phonePost('/api/phone/connect', null, '맥 허용 창이 뜨면 ‘허용’을 눌러 주세요').then(function (d) {
          if (d && d.on) toast('아이폰 달력 연결됨'); else if (d) toast('달력 권한이 없어요');
        });
      } else if (act === 'sync') phonePost('/api/phone/sync', null, '맞추는 중…');
      else if (act === 'off') phonePost('/api/phone/off').then(function () { toast('아이폰 달력 끊음'); });
      else if (act === 'settings') fetch('/api/phone/settings', { method: 'POST' });
    });
    phoneBox.addEventListener('change', function (e) {
      if (e.target.id === 'phone-push') {
        var fd = new FormData(); if (e.target.checked) fd.append('on', '1');
        phonePost('/api/phone/push', fd);
      } else if (e.target.name === 'shown') {
        phonePost('/api/phone/cals', new FormData($('phone-cals')));
      }
    });
  }

  /* ---------- 분류 추가 (지도 탭) ---------- */
  var catPop = $('cat-pop');
  function closeCatPop() { catPop.hidden = true; $('add-cat').setAttribute('aria-expanded', 'false'); }
  $('add-cat').addEventListener('click', function () {
    $('gear-pop').hidden = true; placeCatPop(false);
    catPop.hidden = !catPop.hidden; $('add-cat').setAttribute('aria-expanded', String(!catPop.hidden));
    if (!catPop.hidden) setTimeout(function () { $('cat-name').focus(); }, 20);
  });
  function placeCatPop(left) {   // '분류 편집'(왼쪽 목록)에서 열면 목록 바로 옆 왼쪽에, +에서 열면 오른쪽 위에
    catPop.classList.toggle('left', left);
    catPop.style.left = left ? Math.round($('map-cats').getBoundingClientRect().right + 16) + 'px' : '';
  }
  function openCatPop() {
    $('gear-pop').hidden = true; placeCatPop(true); catPop.hidden = false; $('add-cat').setAttribute('aria-expanded', 'true');
  }
  catPop.addEventListener('click', function (e) {   // 분류 지우기: 한 번 누르면 어디로 옮기는지 보여 주고, 한 번 더 누르면 지움
    var b = e.target.closest('[data-cat-del]'); if (!b) return;
    e.preventDefault(); e.stopPropagation();
    var n = Number(b.dataset.catN), name = b.dataset.catName;
    if (!b.dataset.armed) {
      b.dataset.armed = '1'; b.classList.add('armed');
      b.textContent = n ? '자료 ' + n + '개 → ' + b.dataset.catTo + ', 지우기' : '한 번 더 누르면 지움';
      setTimeout(function () { if (b.isConnected) { delete b.dataset.armed; b.classList.remove('armed'); b.textContent = '지우기'; } }, 4000);
      return;
    }
    b.disabled = true;
    fetch('/api/categories/' + b.dataset.catDel + '/delete', { method: 'POST' }).then(function (r) {
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || '지우지 못했어요'); return d; });
    }).then(function (d) {
      toast(d.name + ' 지움' + (d.moved ? ' · 자료 ' + d.moved + '개는 ' + d.to + '로' : ''), d.op_id ? { label: '되돌리기', run: function () { undoCatDelete(d.op_id); } } : null);
      if (d.top) { var o = $('cat-parent').querySelector('option[value="' + b.dataset.catDel + '"]'); if (o) o.remove(); }
      var id = Number(b.dataset.catDel);
      var what = d.top ? { cat: 'c' + id } : { sub: id }, dest = { cat: 'c' + d.target_cat, sub: d.target_sub };
      var gone = ctrl && ctrl.vanish ? ctrl.vanish(what, dest) : Promise.resolve();   // 행성이 사그라들고 자료가 옮겨 갈 곳으로
      gone.then(function () {
        return loadGraph(true, { carry: true, arrive: { items: d.items || [], from: d.top ? 'cat' : 'sub' } });
      }).then(function () { renderCats(); htmx.trigger(document.body, 'sc-changed'); });
    }).catch(function (e2) { b.disabled = false; toast(e2.message); });
  });
  // 분류 고치기(FR-K2): 이름 바꾸기·합치기·옮기기 → 알림에 되돌리기, 지도·목록 다시 그림
  document.addEventListener('click', function (e) {
    var eb = e.target.closest('[data-cat-edit]');
    if (eb) {
      e.preventDefault(); e.stopPropagation();
      var f = document.querySelector('[data-cat-form="' + eb.dataset.catEdit + '"]'); if (f) f.hidden = !f.hidden;
      return;
    }
    var ab = e.target.closest('.cl-edit [data-act]'); if (!ab) return;
    e.preventDefault();
    var form = ab.closest('.cl-edit'), id = form.dataset.catForm, act = ab.dataset.act, fd = new FormData();
    if (act === 'rename') fd.append('name', form.querySelector('[name="name"]').value);
    if (act === 'hint') fd.append('hint', form.querySelector('[name="hint"]').value);
    if (act === 'merge') fd.append('into', form.querySelector('[name="into"]').value);
    if (act === 'move') fd.append('parent_id', form.querySelector('[name="parent_id"]').value);
    fetch('/api/categories/' + id + '/' + act, { method: 'POST', body: fd }).then(function (r) {
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || '바꾸지 못했어요'); return d; });
    }).then(function (d) {
      toast({ hint: '설명을 저장했어요', rename: '이름을 바꿨어요', merge: '합쳤어요' + (d.moved ? ' · 자료 ' + d.moved + '개' : ''), move: '옮겼어요' }[act],
            d.op_id ? { label: '되돌리기', run: function () {
              fetch('/api/ops/' + d.op_id + '/revert', { method: 'POST' }).then(function () { reloadCats(); });
            } } : null);
      reloadCats();
    }).catch(function (e2) { toast(e2.message); });
  });
  function reloadCats() {
    loadGraph(true, { carry: true }).then(function () { renderCats(); htmx.trigger(document.body, 'sc-changed'); });
  }
  function undoCatDelete(opId) {   // 방금 지운 분류 되살리기: 행성이 다시 자라나고 자료도 제자리로(이력 op 하나를 통째로)
    fetch('/api/ops/' + opId + '/revert', { method: 'POST' }).then(function (r) {
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || '되돌리지 못했어요'); return d; });
    }).then(function (d) {
      toast(d.name + ' 되돌림' + (d.items.length ? ' · 자료 ' + d.items.length + '개도 제자리로' : ''));
      if (d.top) {
        var o = document.createElement('option'); o.value = d.id; o.textContent = d.name + ' 안에'; $('cat-parent').appendChild(o);
      }
      loadGraph(true, { carry: true, enter: d.top ? { cat: 'c' + d.id } : { sub: d.id } }).then(function () {
        renderCats(); htmx.trigger(document.body, 'sc-changed');
      });
    }).catch(function (e) { toast(e.message); });
  }
  catPop.addEventListener('submit', function (e) {
    e.preventDefault();
    var fd = new FormData(catPop);
    fetch('/api/categories', { method: 'POST', body: fd }).then(function (r) {
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || '만들지 못했어요'); return d; });
    }).then(function (d) {
      toast((d.top ? d.cat : d.sub) + ' 추가됨');
      $('cat-name').value = ''; closeCatPop();
      if (d.top) {   // 다음에 열 때 '안에' 목록에도 보이게
        var o = document.createElement('option'); o.value = d.id; o.textContent = d.cat + ' 안에'; $('cat-parent').appendChild(o);
      }
      loadGraph(true, { carry: true, enter: d.top ? { cat: 'c' + d.id } : { sub: d.id } }).then(function () {
        if (!ctrl) return;
        var c = ctrl.cats.filter(function (x) { return x.name === d.cat; })[0];
        renderCats(); if (c) setTimeout(function () { if (ctrl) ctrl.focusCategory(c.idx); }, 700);   // 자라나는 걸 잠깐 본 뒤 다가감
      });
      htmx.trigger(document.body, 'sc-changed');
    }).catch(function (e2) { toast(e2.message); });
  });

  /* ---------- 지도 옆 '목록으로 보기' (많아지면 지도만으로 찾기 어려우니) ---------- */
  function listOpen() { return !$('map-list').hidden; }
  function loadList() { htmx.ajax('GET', '/f/maplist', { target: '#list-body', swap: 'innerHTML' }); }
  function setList(open) {
    $('map-list').hidden = !open; body.classList.toggle('list-open', open);
    $('list-btn').setAttribute('aria-expanded', String(open));
    if (open) { closeCatPop(); loadList(); }
  }
  $('list-btn').addEventListener('click', function () { setList(!listOpen()); });
  $('list-close').addEventListener('click', function () { setList(false); });
  document.body.addEventListener('sc-changed', function () { if (listOpen()) setTimeout(loadList, 300); });
  $('list-body').addEventListener('input', function (e) {   // 제목으로 거르기: 맞는 것만 보이고 그 묶음은 펼침
    if (e.target.id !== 'list-filter') return;
    var q = e.target.value.trim().toLowerCase(), any = false;
    $('list-body').querySelectorAll('.ls').forEach(function (ls) {
      var n = 0;
      ls.querySelectorAll('.sub-item').forEach(function (b) { var hit = !q || b.dataset.t.indexOf(q) >= 0; b.hidden = !hit; if (hit) n++; });
      ls.hidden = !n; if (q && n) ls.open = true;
      if (!ls.dataset.wasOpen) ls.dataset.wasOpen = ls.open ? '1' : '0';
      if (!q) ls.open = ls.dataset.wasOpen === '1';
      any = any || n > 0;
    });
    $('list-body').querySelectorAll('.lc').forEach(function (lc) { var vis = !!lc.querySelector('.ls:not([hidden])'); lc.hidden = !vis; if (q && vis) lc.open = true; });
    $('list-none').hidden = any;
  });

  /* ---------- 비서 창 (⌘J) ---------- */
  function assistOpen() { return !$('assist').hidden; }
  function setAssist(open) {
    $('assist').hidden = !open; $('assist-btn').setAttribute('aria-expanded', String(open));
    if (open) {
      htmx.ajax('GET', '/f/chat', { target: '#chat-log', swap: 'innerHTML' }).then(chatBottom);
      setTimeout(function () { $('chat-input').focus(); }, 30);
    }
  }
  function chatBottom() { var l = $('chat-log'); l.scrollTop = l.scrollHeight; }
  $('assist-btn').addEventListener('click', function () { setAssist(!assistOpen()); });
  $('assist-close').addEventListener('click', function () { setAssist(false); });
  $('assist').addEventListener('click', function (e) {
    var c = e.target.closest('[data-say]'); if (!c) return;
    $('chat-input').value = c.dataset.say; htmx.trigger($('chat-form'), 'submit');
  });
  document.body.addEventListener('htmx:afterSwap', function (e) { if ($('chat-log').contains(e.detail.target)) chatBottom(); });
  document.body.addEventListener('htmx:afterSettle', function (e) { if ($('chat-log').contains(e.detail.elt)) chatBottom(); });

  /* ---------- 빈 곳에서 굴려도 목록이 스크롤되게 ---------- */
  document.addEventListener('wheel', function (e) {
    if (body.dataset.tab === 'map' || e.ctrlKey) return;                       // 지도는 확대·축소, ⌃는 화면 확대
    if (e.target.closest && e.target.closest('.scroll, .drawer, .pop, .sub-sheet, .body-box, textarea, .assist')) return;   // 제 스크롤이 있는 곳은 그대로
    var sc = document.querySelector('#p-' + body.dataset.tab + ' .scroll');
    if (!sc || sc.scrollHeight <= sc.clientHeight) return;
    sc.scrollTop += e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * sc.clientHeight : e.deltaY;
    e.preventDefault();
  }, { passive: false });

  /* ---------- 키보드 ---------- */
  document.addEventListener('keydown', function (e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'j') { e.preventDefault(); setAssist(!assistOpen()); return; }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); show('find'); find.select(); return; }
    if ((e.metaKey || e.ctrlKey) && /^[1-5]$/.test(e.key)) { e.preventDefault(); show(TABS[Number(e.key) - 1]); return; }
    if (e.key === 'Escape') {
      if (assistOpen()) { setAssist(false); return; }
      if (!$('gear-pop').hidden) { $('gear-pop').hidden = true; return; }
      if (!catPop.hidden) { closeCatPop(); return; }
      if (!$('drawer').hidden) { closeDrawer(); return; }
      if (listOpen()) { setList(false); return; }
      if (ctrl && body.dataset.tab === 'map') ctrl.reset();
    }
  });

  /* ---------- 바뀜 감지: 숫자·목록·지도 ---------- */
  function changed() { poll(true); }
  var pollT;
  function poll(now) {
    clearTimeout(pollT);
    fetch('/api/counts').then(function (r) { return r.json(); }).then(function (c) {
      var rc = $('review-count'); rc.textContent = c.check; rc.hidden = !c.check;
      var rl = $('recent-live'); rl.hidden = !c.working; $('recent-live-t').textContent = c.working ? '정리 중' + (c.working > 1 ? ' ' + c.working : '') : '';
      if (calVersion !== null && c.cal_version !== calVersion) { fromPoll = true; htmx.trigger(document.body, 'sc-cal'); htmx.trigger(document.body, 'sc-changed'); fromPoll = false; }
      calVersion = c.cal_version;
      if (c.total) $('seed').hidden = true;
      if (graphVersion !== null && c.version !== graphVersion) {
        fromPoll = true; htmx.trigger(document.body, 'sc-changed'); fromPoll = false;
        if (body.dataset.tab === 'find' && $('results').dataset.loaded) runSearch(lastQ, browseView);
        if (!c.working) refreshGraph();
      }
      if (graphVersion === null) graphVersion = c.version;
      if (!c.working) graphVersion = c.version;
      pollT = setTimeout(poll, c.working ? 900 : 4000);
    }).catch(function () { pollT = setTimeout(poll, 5000); });
  }
  var fromPoll = false;   // 서버가 알린 바뀜(옮기기·삭제)만 바로 다시 확인. 내가 낸 신호엔 반응 안 함(무한 반복 방지)
  document.body.addEventListener('sc-changed', function () { if (!fromPoll) setTimeout(function () { poll(true); }, 50); });

  /* ---------- 3D 지도 (배경 + 지도 탭) ---------- */
  function devDensity() {   // 미리보기용: ?dens=500·2000 이면 예시 점을 채워 많아졌을 때 모습을 봄
    var d = new URLSearchParams(location.search).get('dens');
    return d === '500' || d === '2000' ? d : '예시만';
  }
  function variant() {
    var rich = view.look === 'rich';
    return view.shape === 'stars' ? (rich ? 'starsGlow' : 'stars') : (rich ? 'solarGlow' : 'solar');
  }
  function mountGraph(keepView, extra) {
    var v = keepView && ctrl ? ctrl.view() : null;
    if (extra && extra.carry && ctrl && ctrl.snapshot) extra.prev = ctrl.snapshot();   // 바로 직전 자리에서 이어서
    // 이어서 그릴 때: 새 화면이 첫 장면을 그릴 때까지 예전 화면을 위에 남겨 둠(다시 그리는 동안 까맣게 깜빡이지 않게)
    var old = null, oldCanvas = null, cv = $('sky');
    if (ctrl && extra && extra.carry) {
      old = ctrl; oldCanvas = cv;
      cv = document.createElement('canvas'); cv.tabIndex = -1; cv.setAttribute('aria-label', '내 자료 지도');
      oldCanvas.removeAttribute('id'); cv.id = 'sky';
      $('stage').insertBefore(cv, oldCanvas);   // 예전 것이 뒤에 있어 위에 보임
    } else if (ctrl) ctrl.dispose();
    ctrl = null;
    function retire() {
      if (old) { old.dispose(); old = null; }
      if (oldCanvas) { oldCanvas.remove(); oldCanvas = null; }
    }
    if (old) setTimeout(retire, 2500);   // 혹시 첫 장면 알림이 안 와도
    syncShape();
    if (!graphData) { retire(); return; }
    var n = 0; graphData.categories.forEach(function (c) { c.subs.forEach(function (s) { n += s.items.length; }); });
    if (!n) { retire(); return; }
    try {
      ctrl = window.StarcompassScene.mount(cv, $('stage'), {
        onFirstFrame: retire,
        variant: variant(), data: graphData, density: devDensity(), quality: QUALITY[prefs.quality] || '보통',
        rev: 240, drift: 0.35, stars: 0.7, bloom: 0.85, orbit: true, view: v, labels: body.dataset.tab === 'map', background: body.dataset.tab !== 'map',
        prev: extra && extra.prev, enter: extra && extra.enter, arrive: extra && extra.arrive,   // 분류가 생기고 없어질 때 이어지는 움직임
        follow: old ? function () { return old && old.snapshot ? old.snapshot() : null; } : null,   // 첫 장면 직전 예전 지도의 바로 지금 모습
        catFirst: true,   // 전체 화면에선 카테고리만 누름, 들어간 뒤에 자료
        labelFont: '"Pretendard Variable", Pretendard, "Apple SD Gothic Neo", sans-serif', labelWeights: [300, 500], labelScale: 0.78,
        itemScreenX: function () {   // 자료는 서랍(오른쪽)을 뺀 나머지의 가운데에
          var w = window.innerWidth, dw = Math.min(Math.max(440, w * 0.34), 660);   // CSS의 서랍 너비와 같게
          var free = Math.max(320, w - dw - 40);
          return (free / 2) / w * 2 - 1;
        },
        onHover: function (it, x, y, w, h) {
          var tip = $('tip');
          if (!it || body.dataset.tab !== 'map' || !$('drawer').hidden) { tip.hidden = true; return; }
          tip.textContent = it.title; tip.hidden = false;
          tip.style.left = Math.min(x + 14, w - 260) + 'px'; tip.style.top = (y + 14) + 'px';
        },
        onSelect: function (it) {
          if (body.dataset.tab !== 'map') return;
          if (it && it.ref != null) {
            var sub = curSub && it.path.indexOf(curSub.name) >= 0 ? { id: curSub.ref, name: curSub.name } : null;
            openDrawer(it.ref, sub);
          } else if (!$('drawer').hidden) closeDrawer();
        },
        onSubSelect: function (s) { curSub = s; if (s.ref != null) openSubDrawer(s.ref); },
        onBack: function () { curSub = null; closeDrawer(); },
        onNew: function () {}
      });
      if (body.dataset.tab === 'find') highlightResults();
      if (body.dataset.tab === 'map') renderCats();
      $('nogl').hidden = true;
    } catch (e) { console.error(e); retire(); $('nogl').hidden = false; }
  }
  // 바뀜 감지로 지도 고치기: 새 자료·제목은 지금 지도에 점만 더함(다시 만들면 0.5초 멈춰 '뚝' 끊김, 12/02).
  // 분류가 생기고 없어짐·옮김·지움은 예전 지도 위에서 이어서 다시 그림
  function refreshGraph() {
    return fetch('/api/graph').then(function (r) { return r.json(); }).then(function (d) {
      if (!(ctrl && ctrl.absorb && ctrl.absorb(d))) { graphData = d; mountGraph(true, { carry: true }); }
      else {
        graphData = d;
        if (body.dataset.tab === 'find') highlightResults();
        if (body.dataset.tab === 'map') renderCats();
      }
      if (ctrl && pendingFly.length) { var ref = pendingFly.pop(); pendingFly = []; ctrl.flyIn(ref); }   // 방금 넣은 별이 제자리로 날아감
    });
  }
  function loadGraph(keepView, extra) {
    return fetch('/api/graph').then(function (r) { return r.json(); }).then(function (d) {
      graphData = d; mountGraph(keepView, extra);
      if (ctrl && pendingFly.length) { var ref = pendingFly.pop(); pendingFly = []; ctrl.flyIn(ref); }   // 방금 넣은 별이 제자리로 날아감
    });
  }
  function renderCats() {
    var box = $('map-cats'); box.innerHTML = '';
    if (!ctrl) return;
    ctrl.cats.forEach(function (c) {
      var b = document.createElement('button'); b.type = 'button'; b.className = 'mcat';
      var dot = document.createElement('i'); dot.style.background = c.tint;
      var name = document.createElement('span'); name.textContent = c.name;
      b.append(dot, name); b.addEventListener('click', function () { ctrl.focusCategory(c.idx); });
      box.appendChild(b);
    });
    var ed = document.createElement('button'); ed.type = 'button'; ed.className = 'mcat-edit'; ed.textContent = '분류 편집';
    ed.addEventListener('click', function (e) { e.stopPropagation(); openCatPop(); });
    box.appendChild(ed);
  }
  function syncShape() {
    document.querySelectorAll('[data-shape]').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.shape === view.shape)); });
  }
  function setView(patch) {
    var fd = new FormData(); Object.keys(patch).forEach(function (k) { view[k] = patch[k]; fd.append(k, patch[k]); });
    fetch('/api/settings/graph', { method: 'POST', body: fd }).catch(function () {});
    mountGraph(true);
  }
  document.querySelectorAll('[data-shape]').forEach(function (b) {
    b.addEventListener('click', function () { if (view.shape !== b.dataset.shape) setView({ shape: b.dataset.shape }); });
  });

  // ⚙ 글씨: 누르면 바로 바뀌고 저장(보통·크게·아주 크게)
  document.querySelectorAll('#gear-pop [data-text]').forEach(function (b) {
    b.addEventListener('click', function () {
      var v = b.dataset.text;
      document.documentElement.dataset.text = v;
      document.querySelectorAll('#gear-pop [data-text]').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
      var fd = new FormData(); fd.append('size', v);
      fetch('/api/settings/text', { method: 'POST', body: fd }).catch(function () {});
    });
  });

  window.scMap = function () { return ctrl; };   // 화면 확인용(프로토타입)
  window.scSub = function (ref, name) { curSub = { ref: ref, name: name }; ctrl.focusSubRef(ref); openSubDrawer(ref); };

  /* ---------- 시작 ---------- */
  function start() {
    if (!window.THREE || !window.StarcompassScene || !window.htmx) { setTimeout(start, 50); return; }
    syncShape();
    var h = location.hash.replace('#', ''), m = h.match(/^item=(\d+)/);
    show(TABS.indexOf(h) >= 0 ? h : 'add', { keepHash: true });
    loadGraph(false).then(function () { if (m) openDrawer(Number(m[1])); });
    poll();
  }
  start();
})();
