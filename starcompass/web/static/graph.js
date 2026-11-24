/* 3D 구조 화면: 별·태양계 두 모양 고르기 + 화려하게 (PRD D21, SRS FR-V9) */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var root = document.querySelector('.gshell');
  var prefs = JSON.parse(root.dataset.prefs || '{}');
  var state = { shape: prefs.shape || 'solar', look: prefs.look || 'rich', quality: prefs.quality || 'normal', time: false, q: '' };
  var ctrl = null, data = null;
  var QUALITY = { high: '높음', normal: '보통', saver: '절전' };
  var NOTE = {
    stars: "가운데 나침반 별 둘레의 큰 별이 대분류, 선으로 이어진 작은 별이 소분류예요. 그 둘레 별 무리의 점 하나가 자료 하나. 모두 제자리라 자리를 외워 두기 좋아요.",
    solar: "가운데 해 둘레를 행성(대분류)이 저마다의 궤도로 돌아요. 행성을 도는 위성이 소분류, 위성 궤도를 따라 도는 알갱이 하나가 자료 하나. 행성을 누르면 멈추고 옆에서 비춰 보여요."
  };

  function variant() {
    var rich = state.look === 'rich';
    return state.shape === 'stars' ? (rich ? 'starsGlow' : 'stars') : (rich ? 'solarGlow' : 'solar');
  }
  function save(patch) {
    var fd = new FormData();
    Object.keys(patch).forEach(function (k) { fd.append(k, patch[k]); });
    fetch('/api/settings/graph', { method: 'POST', body: fd }).catch(function () {});
  }
  function syncButtons() {
    document.querySelectorAll('.seg button').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.shape === state.shape)); });
    $('g-rich').setAttribute('aria-pressed', String(state.look === 'rich'));
    $('g-time').setAttribute('aria-pressed', String(state.time));
    $('g-note').textContent = NOTE[state.shape];
  }
  function msg(text) { var m = $('g-msg'); m.textContent = text || ''; m.hidden = !text; }

  function mount() {
    if (ctrl) { ctrl.dispose(); ctrl = null; }
    closePanel(); state.time = false; syncButtons();
    if (!data) return;
    var n = 0; data.categories.forEach(function (c) { c.subs.forEach(function (s) { n += s.items.length; }); });
    if (!n) { msg('아직 자료가 없어요. 목록 화면에서 자료를 넣으면 여기에 별이 생겨요.'); return; }
    try {
      ctrl = window.StarcompassScene.mount($('g-canvas'), $('g-stage'), {
        variant: variant(), data: data, density: '예시만', quality: QUALITY[state.quality] || '보통',
        rev: 240, drift: 0.35, stars: 0.7, bloom: 0.85, orbit: true,
        onHover: function (it, x, y, w, h) {
          var tip = $('g-tip');
          if (!it) { tip.hidden = true; return; }
          tip.innerHTML = ''; var t = document.createElement('div'); t.className = 'gtip-t'; t.textContent = it.title;
          var m = document.createElement('div'); m.className = 'gtip-m'; m.textContent = it.typeLabel + ' · ' + it.dateStr + ' · ' + it.path;
          tip.append(t, m); tip.hidden = false;
          tip.style.left = Math.max(8, Math.min(x + 14, w - 256)) + 'px'; tip.style.top = Math.max(8, Math.min(y + 14, h - 72)) + 'px';
        },
        onSelect: openPanel, onNew: function () {}
      });
      msg('');
      $('g-count').textContent = '· 별 ' + ctrl.total + '개';
      renderCats();
      if (state.q) $('g-hits').textContent = ctrl.search(state.q) + '개';
      var m = location.hash.match(/item=(\d+)/);
      if (m) ctrl.selectRef(Number(m[1]));
    } catch (e) { msg('3D 화면을 띄우지 못했어요: ' + (e && e.message || e)); }
  }
  function renderCats() {
    var box = $('g-cats'); box.innerHTML = '';
    ctrl.cats.forEach(function (c) {
      var b = document.createElement('button'); b.type = 'button'; b.className = 'nav';
      var dot = document.createElement('span'); dot.className = 'dot'; dot.style.background = c.tint;
      var name = document.createElement('span'); name.textContent = c.name; name.style.flexGrow = '1';
      var num = document.createElement('span'); num.className = 'num'; num.textContent = c.count;
      b.append(dot, name, num);
      b.addEventListener('click', function () { ctrl.focusCategory(c.idx); });
      box.appendChild(b);
    });
  }
  function openPanel(it) {
    if (!it) { closePanel(); return; }
    $('g-panel').hidden = false;
    $('p-meta').textContent = it.typeLabel + ' · ' + it.dateStr;
    $('p-title').textContent = it.title;
    $('p-path').textContent = it.path;
    $('p-open').href = it.ref != null ? '/items/' + it.ref : '#';
    var rel = $('p-rel'); rel.innerHTML = '';
    it.related.forEach(function (r) {
      var b = document.createElement('button'); b.type = 'button'; b.className = 'rel';
      b.textContent = r.title; b.addEventListener('click', function () { ctrl.select(r.id); });
      rel.appendChild(b);
    });
  }
  function closePanel() { $('g-panel').hidden = true; }

  document.querySelectorAll('.seg button').forEach(function (b) {
    b.addEventListener('click', function () {
      if (state.shape === b.dataset.shape) return;
      state.shape = b.dataset.shape; save({ shape: state.shape }); mount();
    });
  });
  $('g-rich').addEventListener('click', function () {
    state.look = state.look === 'rich' ? 'calm' : 'rich'; save({ look: state.look }); mount();
  });
  $('g-time').addEventListener('click', function () {
    if (!ctrl) return; state.time = !state.time; ctrl.setTimeView(state.time); syncButtons();
  });
  $('g-reset').addEventListener('click', function () { if (ctrl) ctrl.reset(); closePanel(); });
  $('p-close').addEventListener('click', function () { if (ctrl) ctrl.select(null); closePanel(); });
  $('g-q').addEventListener('input', function (e) {
    state.q = e.target.value;
    if (ctrl) $('g-hits').textContent = state.q ? ctrl.search(state.q) + '개' : '';
  });

  function start() {
    if (!window.THREE || !window.StarcompassScene) { setTimeout(start, 60); return; }
    syncButtons();
    fetch('/api/graph').then(function (r) { return r.json(); }).then(function (d) { data = d; mount(); })
      .catch(function () { msg('자료를 불러오지 못했어요.'); });
  }
  start();
})();
