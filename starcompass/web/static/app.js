/* 입력칸 하나로 저장·찾기(D17), 끌어다 놓기, 알림 */
(function () {
  'use strict';
  var q = document.getElementById('q'), hint = document.getElementById('hint');
  var main = document.getElementById('main');
  var URL_RE = /^https?:\/\/\S+$/i, LONG = 200;
  var isMac = /Mac|iPhone|iPad/.test(navigator.platform);
  var MOD = isMac ? '⌘' : 'Ctrl';

  function mode(t) { t = t.trim(); if (!t) return 'none'; return URL_RE.test(t) || t.length >= LONG ? 'save' : 'search'; }
  function updateHint() {
    var m = mode(q.value);
    hint.textContent = m === 'save' ? 'Enter 저장 · ' + MOD + 'Enter 메모로 저장'
      : m === 'search' ? 'Enter 검색 · ' + MOD + 'Enter 메모로 저장 · Shift+Enter 줄바꿈'
      : 'Enter 검색 · ' + MOD + 'Enter 메모로 저장 · 파일은 화면에 끌어다 놓기';
  }
  function grow() { q.style.height = 'auto'; q.style.height = Math.min(q.scrollHeight, 180) + 'px'; }

  var toastT;
  function toast(text) {
    var t = document.getElementById('toast'); t.textContent = text; t.hidden = false;
    clearTimeout(toastT); toastT = setTimeout(function () { t.hidden = true; }, 3200);
  }
  function refresh() {
    if (!main || document.body.classList.contains('graph-page')) return;
    var view = new URLSearchParams(location.search).get('view') || 'recent';
    if (new URLSearchParams(location.search).get('q') || location.pathname !== '/') { history.pushState(null, '', '/'); view = 'recent'; }
    if (window.htmx) {
      htmx.ajax('GET', '/f/list?view=' + encodeURIComponent(view), { target: '#main', swap: 'innerHTML' });
      htmx.ajax('GET', '/f/sidebar?view=' + encodeURIComponent(view), { target: '#side', swap: 'innerHTML' });
    }
  }
  function saveText(text, asNote) {
    var fd = new FormData(); fd.append('text', text); fd.append('as_note', asNote ? '1' : '0');
    return fetch('/api/text', { method: 'POST', body: fd }).then(function (r) {
      if (!r.ok) return r.json().then(function (e) { throw new Error(e.detail || '저장하지 못했어요'); });
      q.value = ''; grow(); updateHint();
      toast(URL_RE.test(text.trim()) && !asNote ? '링크를 저장했어요 · 정리 중' : '메모로 저장했어요 · 정리 중');
      if (document.body.classList.contains('graph-page')) return;
      if (location.pathname !== '/') { location.href = '/'; return; }
      refresh();
    }).catch(function (e) { toast(e.message); });
  }
  function doSearch(text) {
    if (document.body.classList.contains('graph-page') || !main || location.pathname !== '/') {
      location.href = '/?q=' + encodeURIComponent(text); return;
    }
    history.pushState(null, '', '/?q=' + encodeURIComponent(text));
    htmx.ajax('GET', '/f/search?q=' + encodeURIComponent(text), { target: '#main', swap: 'innerHTML' });
  }
  function uploadFiles(files, priv) {
    if (!files || !files.length) return;
    var fd = new FormData();
    Array.prototype.forEach.call(files, function (f) { fd.append('files', f, f.name); });
    fd.append('private', priv ? '1' : '0');
    toast(files.length + '개 올리는 중…');
    fetch('/api/files', { method: 'POST', body: fd }).then(function (r) {
      if (!r.ok) return r.json().then(function (e) { throw new Error(e.detail || '올리지 못했어요'); });
      return r.json();
    }).then(function (d) {
      toast('파일 ' + d.ids.length + '개 저장했어요' + (priv ? ' · 비공개' : '') + ' · 정리 중');
      if (location.pathname !== '/') location.href = '/'; else refresh();
    }).catch(function (e) { toast(e.message); });
  }

  if (q) {
    q.addEventListener('input', function () { updateHint(); grow(); });
    q.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229) return;   // 한글 조합 중 Enter는 무시
      if (e.shiftKey) return;                                                 // 줄바꿈
      e.preventDefault();
      var text = q.value;
      if (!text.trim()) return;
      if (e.metaKey || e.ctrlKey) { saveText(text, true); return; }
      if (mode(text) === 'save') saveText(text, false); else doSearch(text.trim());
    });
    updateHint(); grow();
  }

  var pick = document.getElementById('pick'), file = document.getElementById('file');
  if (pick) pick.addEventListener('click', function () { file.click(); });
  if (file) file.addEventListener('change', function () { uploadFiles(file.files, false); file.value = ''; });

  // 화면 아무 곳에나 끌어다 놓기 (⌥ = 비공개)
  var drop = document.getElementById('drop'), depth = 0;
  function hasFiles(e) { return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], 'Files') >= 0; }
  window.addEventListener('dragenter', function (e) { if (!hasFiles(e)) return; depth++; drop.hidden = false; });
  window.addEventListener('dragleave', function () { depth = Math.max(0, depth - 1); if (!depth) drop.hidden = true; });
  window.addEventListener('dragover', function (e) { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener('drop', function (e) {
    if (!hasFiles(e)) return; e.preventDefault(); depth = 0; drop.hidden = true;
    uploadFiles(e.dataTransfer.files, e.altKey);
  });

  document.addEventListener('click', function (e) {
    var s = e.target.closest('[data-save-note]');
    if (s) { saveText(s.getAttribute('data-save-note'), true); return; }
    if (e.target.id === 'seed') {
      e.target.disabled = true; e.target.textContent = '넣는 중…';
      fetch('/api/seed', { method: 'POST' }).then(function (r) { return r.json(); })
        .then(function (d) { toast('예시 자료 ' + d.added + '개를 넣었어요 · 정리 중'); refresh(); });
      return;
    }
    var two = e.target.closest('[data-two-step]');
    if (two && !two.dataset.armed) {   // 삭제는 두 번 눌러야
      e.preventDefault(); two.dataset.armed = '1'; two.textContent = '한 번 더 누르면 삭제';
      setTimeout(function () { delete two.dataset.armed; two.textContent = '삭제'; }, 4000);
    }
  });
  window.addEventListener('popstate', function () { location.reload(); });
  document.addEventListener('keydown', function (e) {
    if (e.key === '/' && document.activeElement === document.body && q) { e.preventDefault(); q.focus(); }
  });
})();
