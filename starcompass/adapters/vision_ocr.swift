// 맥 내장 Vision으로 글자 읽기 (스타컴퍼스 TextRecognizer).
// 사진: sc-ocr <사진 경로>
// PDF(스캔본): sc-ocr <pdf 경로> [쪽 번호 목록 "1,3,5" | 최대 쪽 수 "30"] → PDFKit로 쪽마다 그려 읽고, 쪽 사이는 \f(폼 피드)
import AppKit
import Foundation
import PDFKit
import Vision

func recognize(_ cg: CGImage) -> String {
  let req = VNRecognizeTextRequest()
  req.recognitionLevel = .accurate
  req.usesLanguageCorrection = true
  req.recognitionLanguages = ["ko-KR", "en-US"]
  do { try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req]) } catch { return "" }
  let obs = (req.results ?? []).sorted { a, b in
    abs(a.boundingBox.midY - b.boundingBox.midY) > 0.01 ? a.boundingBox.midY > b.boundingBox.midY : a.boundingBox.minX < b.boundingBox.minX
  }
  return obs.compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
}

func render(_ page: PDFPage, scale: CGFloat = 2.0) -> CGImage? {
  let b = page.bounds(for: .mediaBox)
  let rot = abs(page.rotation) % 180 == 90
  let w = Int((rot ? b.height : b.width) * scale), h = Int((rot ? b.width : b.height) * scale)
  guard w > 0, h > 0, w * h < 60_000_000,
        let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
  ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
  ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
  ctx.scaleBy(x: scale, y: scale)
  page.draw(with: .mediaBox, to: ctx)
  return ctx.makeImage()
}

let args = CommandLine.arguments
guard args.count > 1 else { exit(2) }
let path = args[1]
if path.lowercased().hasSuffix(".pdf") {
  guard let doc = PDFDocument(url: URL(fileURLWithPath: path)) else { exit(2) }
  if doc.isLocked { exit(4) }                                   // 암호 걸린 PDF
  var pages: [Int] = Array(0..<min(doc.pageCount, 30))
  if args.count > 2 {
    if args[2].contains(",") || args[2].hasPrefix("p") {
      pages = args[2].replacingOccurrences(of: "p", with: "").split(separator: ",").compactMap { Int($0) }.map { $0 - 1 }
        .filter { $0 >= 0 && $0 < doc.pageCount }
    } else if let n = Int(args[2]) {
      pages = Array(0..<min(doc.pageCount, n))
    }
  }
  var out: [String] = []
  for i in pages {
    autoreleasepool {
      if let p = doc.page(at: i), let cg = render(p) { out.append(recognize(cg)) } else { out.append("") }
    }
  }
  print(out.joined(separator: "\u{0C}"))
} else {
  guard let img = NSImage(contentsOfFile: path),
        let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { exit(2) }
  print(recognize(cg))
}
