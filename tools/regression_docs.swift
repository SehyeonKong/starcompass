// 회귀 측정용 시험 문서 만들기(tools/regression_probe.py가 씀): 글자 PDF·스캔 PDF(글자 없이 그림만)·글자 사진.
// 빌드: swiftc -O tools/regression_docs.swift -o <폴더>/sc-mkdoc
// 사용: sc-mkdoc textpdf|scanpdf|png <출력 파일> "<글>"
import AppKit

func render(_ text: String, _ size: CGSize, _ font: CGFloat) -> CGImage {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width), pixelsHigh: Int(size.height),
                               bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                               colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    NSColor.white.setFill()
    NSRect(origin: .zero, size: size).fill()
    (text as NSString).draw(in: NSRect(x: 60, y: 60, width: size.width - 120, height: size.height - 120),
                            withAttributes: [.font: NSFont.systemFont(ofSize: font), .foregroundColor: NSColor.black])
    NSGraphicsContext.restoreGraphicsState()
    return rep.cgImage!
}

let a = CommandLine.arguments
guard a.count == 4 else { FileHandle.standardError.write("사용: sc-mkdoc textpdf|scanpdf|png 출력 글\n".data(using: .utf8)!); exit(2) }
let mode = a[1], out = URL(fileURLWithPath: a[2]), text = a[3]
switch mode {
case "png":
    let rep = NSBitmapImageRep(cgImage: render(text, CGSize(width: 1400, height: 700), 40))
    try! rep.representation(using: .png, properties: [:])!.write(to: out)
case "textpdf", "scanpdf":
    var box = CGRect(x: 0, y: 0, width: 595, height: 842)
    let ctx = CGContext(out as CFURL, mediaBox: &box, nil)!
    ctx.beginPDFPage(nil)
    if mode == "textpdf" {
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx, flipped: false)
        // 시스템 글꼴(SD고딕)은 PDF에 글자 대응표가 안 붙어 pypdf가 깨진 글로 읽음 → AppleGothic(12/03 확인)
        (text as NSString).draw(in: NSRect(x: 50, y: 50, width: 495, height: 742),
                                withAttributes: [.font: NSFont(name: "AppleGothic", size: 14) ?? NSFont.systemFont(ofSize: 14), .foregroundColor: NSColor.black])
        NSGraphicsContext.restoreGraphicsState()
    } else {
        ctx.draw(render(text, CGSize(width: 1190, height: 1684), 34), in: box)   // 글자 층 없이 그림만(스캔본처럼)
    }
    ctx.endPDFPage()
    ctx.closePDF()
default:
    exit(2)
}
