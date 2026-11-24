// 맥 내장 Vision으로 사진 속 글자 읽기 (스타컴퍼스 TextRecognizer). 사용법: sc-ocr <사진 경로>
import AppKit
import Foundation
import Vision

guard CommandLine.arguments.count > 1,
      let img = NSImage(contentsOfFile: CommandLine.arguments[1]),
      let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { exit(2) }
let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.usesLanguageCorrection = true
req.recognitionLanguages = ["ko-KR", "en-US"]
do { try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req]) } catch { exit(3) }
let obs = (req.results ?? []).sorted { a, b in
  abs(a.boundingBox.midY - b.boundingBox.midY) > 0.01 ? a.boundingBox.midY > b.boundingBox.midY : a.boundingBox.minX < b.boundingBox.minX
}
print(obs.compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n"))
