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
let SW = Double(ProcessInfo.processInfo.environment["SHOT_W"] ?? "1280")!, SH = Double(ProcessInfo.processInfo.environment["SHOT_H"] ?? "760")!
let rect = NSRect(x: 0, y: 0, width: SW, height: SH)
let wv = WKWebView(frame: rect, configuration: cfg)
wv.navigationDelegate = h
let win = NSWindow(contentRect: NSRect(x: -32000, y: -32000, width: SW, height: SH), styleMask: [.borderless], backing: .buffered, defer: false)
win.contentView = wv
win.orderFrontRegardless()
if a[1].hasPrefix("http") {
  // 사용법: shot <http 주소> <실행할 JS(없으면 "")> <출력 png> [기다릴 초]
  let shim = "Object.defineProperty(document,'hidden',{get:()=>false});var __vt=0;window.requestAnimationFrame=function(f){return setTimeout(function(){__vt+=33.3;f(__vt);},16)};window.cancelAnimationFrame=function(i){clearTimeout(i)};"
  cfg.userContentController.addUserScript(WKUserScript(source: shim, injectionTime: .atDocumentStart, forMainFrameOnly: true))
  let wait = a.count > 4 ? Double(a[4])! : 4
  final class Nav: NSObject, WKNavigationDelegate {
    let js: String, out: String, wait: Double
    init(js: String, out: String, wait: Double) { self.js = js; self.out = out; self.wait = wait }
    func webView(_ w: WKWebView, didFinish n: WKNavigation!) {
      DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) {
        if !self.js.isEmpty { w.evaluateJavaScript(self.js) { _, e in if let e = e { print("ERR js", e) } } }
        DispatchQueue.main.asyncAfter(deadline: .now() + self.wait) {
          w.takeSnapshot(with: nil) { img, e in
            guard let img = img, let tiff = img.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
                  let png = rep.representation(using: .png, properties: [:]) else { print("ERR snap", e as Any); exit(4) }
            try? png.write(to: URL(fileURLWithPath: self.out)); print("saved", self.out); exit(0)
          }
        }
      }
    }
    func webView(_ w: WKWebView, didFail n: WKNavigation!, withError e: Error) { print("ERR nav", e); exit(3) }
    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) { print("ERR nav", e); exit(3) }
  }
  let web = WKWebView(frame: rect, configuration: cfg)
  let nav = Nav(js: a[2], out: a[3], wait: wait)
  web.navigationDelegate = nav
  win.contentView = web
  web.load(URLRequest(url: URL(string: a[1])!))
  DispatchQueue.main.asyncAfter(deadline: .now() + wait + 30) { print("ERR timeout"); exit(2) }
  app.run()
}
let fileURL = URL(fileURLWithPath: a[1])
var comps = URLComponents(url: fileURL, resolvingAgainstBaseURL: false)!
comps.percentEncodedQuery = a[2]
wv.loadFileURL(comps.url!, allowingReadAccessTo: fileURL.deletingLastPathComponent().deletingLastPathComponent())
let limit = a.count > 4 ? Double(a[4])! : 90
DispatchQueue.main.asyncAfter(deadline: .now() + limit) { print("ERR timeout"); exit(2) }
app.run()
