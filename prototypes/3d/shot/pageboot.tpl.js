(function () {
  try { Object.defineProperty(document, 'hidden', { get: function () { return false; } }); } catch (e) {}
  try { Object.defineProperty(document, 'visibilityState', { get: function () { return 'visible'; } }); } catch (e) {}
  window.requestAnimationFrame = function (cb) { return setTimeout(function () { cb(performance.now()); }, 16); };
  window.cancelAnimationFrame = function (h) { clearTimeout(h); };
  var G = __GRAPH__;
  if (G) {
    var f0 = window.fetch;
    window.fetch = function (u, o) {
      if (String(u).indexOf('/api/graph') === 0 && !(o && o.method === 'POST'))
        return Promise.resolve(new Response(JSON.stringify(G), { headers: { 'Content-Type': 'application/json' } }));
      return f0.apply(this, arguments);
    };
  }
  window.SC_INTRO_AT = __AT__;
  document.addEventListener('DOMContentLoaded', function () {
    var st = document.createElement('style');
    st.textContent = '*,*::before,*::after{transition:none!important;animation:none!important}';
    document.head.appendChild(st);
  });
  window.addEventListener('error', function (e) { try { webkit.messageHandlers.log.postMessage('ERR ' + e.message + ' @' + e.filename + ':' + e.lineno); } catch (x) {} });
})();
