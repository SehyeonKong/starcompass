import Cocoa
import WebKit
// 사용법: shot <html 절대경로> <쿼리> <출력 접두어> [제한초]
final class H: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
  let out: String
  init(out: String) { self.out = out }
  func userContentController(_ u: WKUserContentController, didReceive m: WKScriptMessage) {
    guard let d = m.body as? [String: Any] else { return }
    if let e = d["err"] { print("ERR", e) }
    if let l = d["log"] { print("LOG", l) }
    if let s = d["data"] as? String, let name = d["name"] as? String, let comma = s.firstIndex(of: ",") {
      if let data = Data(base64Encoded: String(s[s.index(after: comma)...])) {
        let p = out + "_" + name + ".png"
        try? data.write(to: URL(fileURLWithPath: p)); print("saved", p)
      }
    }
    if d["done"] != nil { exit(0) }
  }
  func webView(_ w: WKWebView, didFail n: WKNavigation!, withError e: Error) { print("ERR nav", e); exit(3) }
  func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) { print("ERR nav", e); exit(3) }
}
let a = CommandLine.arguments
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let cfg = WKWebViewConfiguration()
let h = H(out: a[3])
cfg.userContentController.add(h, name: "shot")
cfg.preferences.setValue(true, forKey: "allowFileAccessFromFileURLs")
for k in ["hiddenPageDOMTimerThrottlingEnabled", "pageVisibilityBasedProcessSuppressionEnabled"] {
  cfg.preferences.setValue(false, forKey: k)
}
let activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .latencyCritical], reason: "render")
let rect = NSRect(x: 0, y: 0, width: 1280, height: 760)
let wv = WKWebView(frame: rect, configuration: cfg)
wv.navigationDelegate = h
let win = NSWindow(contentRect: NSRect(x: -32000, y: -32000, width: 1280, height: 760), styleMask: [.borderless], backing: .buffered, defer: false)
win.contentView = wv
win.orderFrontRegardless()
let fileURL = URL(fileURLWithPath: a[1])
var comps = URLComponents(url: fileURL, resolvingAgainstBaseURL: false)!
comps.percentEncodedQuery = a[2]
wv.loadFileURL(comps.url!, allowingReadAccessTo: fileURL.deletingLastPathComponent().deletingLastPathComponent())
let limit = a.count > 4 ? Double(a[4])! : 90
DispatchQueue.main.asyncAfter(deadline: .now() + limit) { print("ERR timeout"); exit(2) }
app.run()
