// 화면 밖 WKWebView로 페이지 통째로 찍기(WebGL 포함). 사용법은 cap.sh 머리말. 12/08
import Cocoa
import WebKit
// pageshot <url> <out.png> <w> <h> <대기초> [찍기 전 JS(함수 본문, 문자열을 돌려주면 출력)]
// env PAGESHOT_BOOT: 문서 시작 전에 넣을 JS. 페이지에서 webkit.messageHandlers.log.postMessage(x) → "LOG x"
final class Log: NSObject, WKScriptMessageHandler {
  func userContentController(_ u: WKUserContentController, didReceive m: WKScriptMessage) { print("LOG", m.body) }
}
let a = CommandLine.arguments
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let W = Double(a[3])!, H = Double(a[4])!, wait = Double(a[5])!
let cfg = WKWebViewConfiguration()
cfg.websiteDataStore = .nonPersistent()   // 지난 실행의 캐시(예전 JS)를 안 씀
for k in ["hiddenPageDOMTimerThrottlingEnabled", "pageVisibilityBasedProcessSuppressionEnabled"] { cfg.preferences.setValue(false, forKey: k) }
if let boot = ProcessInfo.processInfo.environment["PAGESHOT_BOOT"] {
  cfg.userContentController.addUserScript(WKUserScript(source: boot, injectionTime: .atDocumentStart, forMainFrameOnly: true))
}
let log = Log(); cfg.userContentController.add(log, name: "log")
let activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .latencyCritical], reason: "render")
let wv = WKWebView(frame: NSRect(x: 0, y: 0, width: W, height: H), configuration: cfg)
let win = NSWindow(contentRect: NSRect(x: -32000, y: -32000, width: W, height: H), styleMask: [.borderless], backing: .buffered, defer: false)
win.contentView = wv
win.orderFrontRegardless()
wv.load(URLRequest(url: URL(string: a[1])!))
DispatchQueue.main.asyncAfter(deadline: .now() + 120) { print("ERR timeout"); exit(4) }
DispatchQueue.main.asyncAfter(deadline: .now() + wait) {
  let js = a.count > 6 && !a[6].isEmpty ? a[6] : "return ''"
  wv.callAsyncJavaScript(js, arguments: [:], in: nil, in: .page) { r in
    switch r {
    case .success(let v): if let s = v as? String, !s.isEmpty { print("JS", s) }
    case .failure(let e): print("JSERR", e)
    }
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
      let c = WKSnapshotConfiguration(); c.afterScreenUpdates = true
      wv.takeSnapshot(with: c) { img, err in
        guard let img = img, let t = img.tiffRepresentation, let rep = NSBitmapImageRep(data: t),
              let png = rep.representation(using: .png, properties: [:]) else { print("ERR snapshot", err as Any); exit(2) }
        try! png.write(to: URL(fileURLWithPath: a[2])); print("saved", a[2], rep.pixelsWide, "x", rep.pixelsHigh); exit(0)
      }
    }
  }
}
app.run()
