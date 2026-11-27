// 스타컴퍼스 달력 도우미: 맥 캘린더(iCloud로 아이폰과 같은 달력)를 읽고, '스타컴퍼스' 달력에만 씀.
// 권한을 이 작은 앱에만 받으려고 따로 둠(터미널 전체가 달력을 보지 않게).
// 쓰는 법: sc-calendar <명령> <입력.json> <출력.json>
//   status | request | calendars | events {from,to,exclude} | ensure {title,id} | apply {calendar, ops:[...]}
import EventKit
import Foundation
import CoreGraphics

let args = CommandLine.arguments
let cmd = args.count > 1 ? args[1] : "status"
let inPath = args.count > 2 ? args[2] : ""
let outPath = args.count > 3 ? args[3] : ""
let store = EKEventStore()

func statusName() -> String {
    switch EKEventStore.authorizationStatus(for: .event) {
    case .notDetermined: return "not_determined"
    case .restricted: return "restricted"
    case .denied: return "denied"
    case .fullAccess: return "full"
    case .writeOnly: return "write_only"
    @unknown default: return "unknown"
    }
}

func write(_ obj: [String: Any]) -> Never {
    let data = (try? JSONSerialization.data(withJSONObject: obj, options: [])) ?? Data("{\"ok\":false}".utf8)
    if outPath.isEmpty { FileHandle.standardOutput.write(data) } else { try? data.write(to: URL(fileURLWithPath: outPath)) }
    exit(0)
}

func fail(_ msg: String) -> Never { write(["ok": false, "error": msg, "status": statusName()]) }

func input() -> [String: Any] {
    guard !inPath.isEmpty, let d = FileManager.default.contents(atPath: inPath),
          let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return [:] }
    return o
}

func typeName(_ t: EKCalendarType) -> String {
    switch t {
    case .local: return "local"
    case .calDAV: return "caldav"
    case .exchange: return "exchange"
    case .subscription: return "subscription"
    case .birthday: return "birthday"
    @unknown default: return "other"
    }
}

func hex(_ c: CGColor?) -> String {
    guard let c = c, let rgb = c.converted(to: CGColorSpace(name: CGColorSpace.sRGB)!, intent: .defaultIntent, options: nil),
          let p = rgb.components, p.count >= 3 else { return "" }
    return String(format: "#%02X%02X%02X", Int(p[0] * 255), Int(p[1] * 255), Int(p[2] * 255))
}

func date(_ v: Any?) -> Date? { (v as? NSNumber).map { Date(timeIntervalSince1970: $0.doubleValue) } }

func needFull() { if statusName() != "full" { fail("달력 권한이 없어요") } }

switch cmd {
case "status":
    write(["ok": true, "status": statusName()])

case "request":
    if statusName() != "not_determined" { write(["ok": true, "status": statusName()]) }
    store.requestFullAccessToEvents { granted, error in
        write(["ok": true, "status": statusName(), "granted": granted, "error": error?.localizedDescription ?? ""])
    }
    DispatchQueue.main.asyncAfter(deadline: .now() + 600) { fail("허용 창에 답이 없어요") }
    dispatchMain()

case "calendars":
    needFull()
    let cals = store.calendars(for: .event).map { c -> [String: Any] in
        ["id": c.calendarIdentifier, "title": c.title, "type": typeName(c.type), "source": c.source?.title ?? "",
         "writable": c.allowsContentModifications, "color": hex(c.cgColor)]
    }
    write(["ok": true, "calendars": cals])

case "events":
    needFull()
    let o = input()
    guard let from = date(o["from"]), let to = date(o["to"]) else { fail("기간이 없어요") }
    let exclude = Set(o["exclude"] as? [String] ?? [])
    let cals = store.calendars(for: .event).filter { !exclude.contains($0.calendarIdentifier) }
    if cals.isEmpty { write(["ok": true, "events": []]) }
    let pred = store.predicateForEvents(withStart: from, end: to, calendars: cals)
    let evs = store.events(matching: pred).map { e -> [String: Any] in
        ["id": e.eventIdentifier ?? "", "title": e.title ?? "", "start": e.startDate.timeIntervalSince1970,
         "end": e.endDate.timeIntervalSince1970, "all_day": e.isAllDay, "location": e.location ?? "",
         "notes": String((e.notes ?? "").prefix(2000)), "calendar": e.calendar.calendarIdentifier,
         "calendar_title": e.calendar.title, "recurring": e.hasRecurrenceRules,
         "occurrence": e.occurrenceDate?.timeIntervalSince1970 ?? e.startDate.timeIntervalSince1970,
         "cancelled": e.status == .canceled]
    }
    write(["ok": true, "events": evs])

case "ensure":
    needFull()
    let o = input()
    let title = (o["title"] as? String) ?? "스타컴퍼스"
    if let id = o["id"] as? String, !id.isEmpty, let c = store.calendar(withIdentifier: id) {
        write(["ok": true, "id": c.calendarIdentifier, "created": false, "source": c.source?.title ?? ""])
    }
    let sources = store.sources
    let src = sources.first { $0.sourceType == .calDAV && $0.title.lowercased().contains("icloud") }
        ?? store.defaultCalendarForNewEvents?.source
        ?? sources.first { $0.sourceType == .local }
    guard let source = src else { fail("달력을 만들 곳(iCloud)이 없어요") }
    if let same = store.calendars(for: .event).first(where: { $0.title == title && $0.source == source && $0.allowsContentModifications }) {
        write(["ok": true, "id": same.calendarIdentifier, "created": false, "source": source.title])
    }
    let cal = EKCalendar(for: .event, eventStore: store)
    cal.title = title
    cal.source = source
    cal.cgColor = CGColor(srgbRed: 0.95, green: 0.77, blue: 0.43, alpha: 1)   // 스타컴퍼스 강조색 #F2C46D
    do { try store.saveCalendar(cal, commit: true) } catch { fail("달력을 만들지 못했어요: \(error.localizedDescription)") }
    write(["ok": true, "id": cal.calendarIdentifier, "created": true, "source": source.title])

case "apply":
    needFull()
    let o = input()
    guard let calId = o["calendar"] as? String, let cal = store.calendar(withIdentifier: calId) else { fail("스타컴퍼스 달력이 없어요") }
    var results: [[String: Any]] = []
    var saved: [(Int, EKEvent)] = []
    for op in (o["ops"] as? [[String: Any]] ?? []) {
        let key = op["key"] as? String ?? ""
        let id = op["id"] as? String ?? ""
        do {
            if (op["op"] as? String) == "delete" {
                if !id.isEmpty, let ev = store.event(withIdentifier: id) { try store.remove(ev, span: .thisEvent, commit: false) }
                results.append(["key": key, "ok": true])
                continue
            }
            var ev: EKEvent
            if !id.isEmpty {
                guard let found = store.event(withIdentifier: id), found.calendar.calendarIdentifier == calId else {
                    results.append(["key": key, "ok": true, "missing": true]); continue   // 아이폰에서 지운 것: 다시 만들지 않음
                }
                ev = found
            } else {
                ev = EKEvent(eventStore: store)
                ev.calendar = cal
            }
            guard let s = date(op["start"]), let e = date(op["end"]) else { throw NSError(domain: "sc", code: 1) }
            ev.title = op["title"] as? String ?? "일정"
            ev.isAllDay = op["all_day"] as? Bool ?? false
            ev.startDate = s
            ev.endDate = ev.isAllDay ? e.addingTimeInterval(-1) : e
            ev.notes = op["notes"] as? String
            ev.alarms = (op["alarms"] as? [[String: Any]] ?? []).compactMap { a in
                if let at = date(a["at"]) { return EKAlarm(absoluteDate: at) }
                if let off = a["offset"] as? NSNumber { return EKAlarm(relativeOffset: off.doubleValue) }
                return nil
            }
            try store.save(ev, span: .thisEvent, commit: false)
            saved.append((results.count, ev))
            results.append(["key": key, "ok": true, "id": ev.eventIdentifier ?? ""])
        } catch {
            results.append(["key": key, "ok": false, "error": error.localizedDescription])
        }
    }
    do { try store.commit() } catch { fail("저장하지 못했어요: \(error.localizedDescription)") }
    for (i, ev) in saved { results[i]["id"] = ev.eventIdentifier ?? "" }   // 새 일정 id는 저장한 뒤에 정해짐
    write(["ok": true, "results": results])

default:
    fail("모르는 명령: \(cmd)")
}
