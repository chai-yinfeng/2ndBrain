import AppKit
import Foundation

private enum ServiceStatus {
    case stopped, starting, running, unreachable, stopping
    case failed(String)

    var title: String {
        switch self {
        case .stopped: return "服务已停止"
        case .starting: return "正在启动服务"
        case .running: return "服务运行中"
        case .unreachable: return "服务暂未响应"
        case .stopping: return "正在停止服务"
        case .failed(let reason): return reason
        }
    }

    var image: NSImage {
        let image = NSImage(size: NSSize(width: 22, height: 18), flipped: false) { _ in
            NSColor.black.set()
            for mirrored in [false, true] {
                func point(_ x: CGFloat, _ y: CGFloat) -> NSPoint {
                    NSPoint(x: mirrored ? 16 - x : x, y: y)
                }

                let outline = NSBezierPath()
                outline.lineWidth = 1.25
                outline.lineCapStyle = .round
                outline.lineJoinStyle = .round
                outline.move(to: point(7.1, 3.3))
                outline.curve(to: point(7.1, 13.6), controlPoint1: point(7.1, 6.7),
                              controlPoint2: point(7.1, 10.2))
                outline.curve(to: point(3.4, 13.3), controlPoint1: point(7.0, 16.0),
                              controlPoint2: point(3.9, 16.1))
                outline.curve(to: point(1.8, 9.1), controlPoint1: point(1.2, 13.5),
                              controlPoint2: point(0.8, 10.5))
                outline.curve(to: point(3.3, 4.7), controlPoint1: point(0.2, 7.5),
                              controlPoint2: point(1.3, 4.9))
                outline.curve(to: point(7.1, 3.3), controlPoint1: point(3.4, 2.1),
                              controlPoint2: point(6.5, 1.4))
                outline.stroke()

                let neuralPath = NSBezierPath()
                neuralPath.lineWidth = 0.95
                neuralPath.lineCapStyle = .round
                neuralPath.move(to: point(6.9, 7.1))
                neuralPath.curve(to: point(4.2, 9.8), controlPoint1: point(5.2, 7.1),
                                 controlPoint2: point(4.2, 8.4))
                neuralPath.stroke()
                let node = point(4.2, 9.8)
                NSBezierPath(ovalIn: NSRect(x: node.x - 1, y: node.y - 1,
                                            width: 2, height: 2)).fill()
            }

            switch self {
            case .running, .starting, .stopping:
                let sparkle = NSBezierPath()
                sparkle.move(to: NSPoint(x: 19, y: 15.6))
                for (x, y) in [(19.8, 13.0), (21.6, 12.2), (19.8, 11.4), (19.0, 8.8),
                               (18.2, 11.4), (16.4, 12.2), (18.2, 13.0)] {
                    sparkle.line(to: NSPoint(x: x, y: y))
                }
                sparkle.close()
                if case .running = self { sparkle.fill() }
                else { sparkle.lineWidth = 0.8; sparkle.stroke() }
            case .stopped:
                let ring = NSBezierPath(ovalIn: NSRect(x: 17.5, y: 9, width: 3, height: 3))
                ring.lineWidth = 0.9
                ring.stroke()
            case .unreachable, .failed:
                NSBezierPath(roundedRect: NSRect(x: 18.45, y: 11.1, width: 1.1, height: 4),
                             xRadius: 0.55, yRadius: 0.55).fill()
                NSBezierPath(ovalIn: NSRect(x: 18.4, y: 8.8, width: 1.2, height: 1.2)).fill()
            }
            return true
        }
        image.isTemplate = true
        image.accessibilityDescription = title
        return image
    }
}

private struct Health: Decodable {
    let instance: String
}

final class MenuBarApp: NSObject, NSApplicationDelegate {
    private let port: Int
    private let workspace: URL
    private let project: URL
    private let session: URLSession
    private var server: Process?
    private var instance: String?
    private var startDeadline: Date?
    private var timer: Timer?
    private var requestingHealth = false
    private var quitting = false
    private var stopRequested = false
    private var startupFailed = false
    private var status = ServiceStatus.stopped {
        didSet { renderStatus() }
    }
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let statusLine = NSMenuItem()
    private let openItem = NSMenuItem(title: "打开 Second Brain", action: #selector(openWorkspace), keyEquivalent: "o")
    private let startItem = NSMenuItem(title: "启动服务", action: #selector(startService), keyEquivalent: "")
    private let stopItem = NSMenuItem(title: "停止服务", action: #selector(stopService), keyEquivalent: "")

    init(project: URL, workspace: URL, port: Int) {
        self.project = project
        self.workspace = workspace
        self.port = port
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 2
        config.timeoutIntervalForResource = 3
        session = URLSession(configuration: config)
        super.init()
    }

    private var address: URL { URL(string: "http://127.0.0.1:\(port)/")! }
    private var logFile: URL { workspace.appendingPathComponent("Logs/server.log") }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        menu.autoenablesItems = false
        statusLine.isEnabled = false
        menu.addItem(statusLine)
        menu.addItem(.separator())
        menu.addItem(openItem)
        menu.addItem(startItem)
        menu.addItem(stopItem)
        let showLog = NSMenuItem(title: "查看服务日志", action: #selector(openLog), keyEquivalent: "")
        let quit = NSMenuItem(title: "退出 Second Brain", action: #selector(quitApp), keyEquivalent: "q")
        menu.addItem(showLog)
        menu.addItem(.separator())
        menu.addItem(quit)
        for entry in [openItem, startItem, stopItem, showLog, quit] { entry.target = self }
        item.menu = menu
        renderStatus()
        let poll = Timer(timeInterval: 1.5, repeats: true) { [weak self] _ in self?.probe() }
        RunLoop.main.add(poll, forMode: .common)
        timer = poll
        startService()
    }

    private func renderStatus() {
        statusLine.title = status.title
        item.button?.image = status.image
        item.button?.toolTip = "Second Brain · \(status.title)"
        if case .running = status { openItem.isEnabled = true } else { openItem.isEnabled = false }
        startItem.isEnabled = server == nil
        stopItem.isEnabled = server != nil && !stopRequested
    }

    private func createLog() throws -> FileHandle {
        let folder = logFile.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        if !FileManager.default.fileExists(atPath: logFile.path) {
            FileManager.default.createFile(atPath: logFile.path, contents: nil,
                                           attributes: [.posixPermissions: 0o600])
        }
        let log = try FileHandle(forWritingTo: logFile)
        try log.seekToEnd()
        return log
    }

    @objc private func startService() {
        guard server == nil else { return }
        let executable = project.appendingPathComponent(".venv/bin/sb")
        guard FileManager.default.isExecutableFile(atPath: executable.path) else {
            status = .failed("启动失败 · 找不到本地 Python 环境")
            return
        }
        let data = workspace.appendingPathComponent("data", isDirectory: true)
        let config = workspace.appendingPathComponent("config", isDirectory: true)
        guard FileManager.default.fileExists(atPath: data.appendingPathComponent("brain.db").path),
              FileManager.default.fileExists(atPath: config.path) else {
            status = .failed("启动失败 · 找不到工作区")
            return
        }
        let id = UUID().uuidString
        let child = Process()
        child.executableURL = executable
        child.currentDirectoryURL = project
        child.arguments = ["serve", "--host", "127.0.0.1", "--port", String(port)]
        var environment = ProcessInfo.processInfo.environment
        environment["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        environment["SB_DATA_DIR"] = data.path
        environment["SB_CONFIG_DIR"] = config.path
        environment["SB_ENV_FILE"] = workspace.appendingPathComponent("empty.env").path
        environment["SB_LAUNCH_AGENTS_DIR"] = workspace.appendingPathComponent("LaunchAgents").path
        environment["SB_SERVICE_INSTANCE"] = id
        child.environment = environment
        child.terminationHandler = { [weak self] ended in
            DispatchQueue.main.async { self?.didStop(id: id, exitStatus: ended.terminationStatus) }
        }
        do {
            let log = try createLog()
            defer { try? log.close() }
            child.standardOutput = log
            child.standardError = log
            try child.run()
            server = child
            instance = id
            startDeadline = Date().addingTimeInterval(15)
            stopRequested = false
            startupFailed = false
            status = .starting
            probe()
        } catch {
            status = .failed("启动失败 · 检查日志或工作区权限")
        }
    }

    private func probe() {
        guard let id = instance, !stopRequested, !requestingHealth else { return }
        requestingHealth = true
        let url = address.appendingPathComponent("healthz")
        session.dataTask(with: url) { [weak self] data, response, _ in
            let ownService = (response as? HTTPURLResponse)?.statusCode == 200 &&
                data.flatMap { try? JSONDecoder().decode(Health.self, from: $0) }?.instance == id
            DispatchQueue.main.async { self?.updateHealth(id: id, ready: ownService) }
        }.resume()
    }

    private func updateHealth(id: String, ready: Bool) {
        requestingHealth = false
        guard instance == id, let server, server.isRunning, !stopRequested else { return }
        if ready {
            startDeadline = nil
            status = .running
        } else if let deadline = startDeadline {
            if Date() >= deadline {
                startupFailed = true
                stopRequested = true
                status = .failed("启动超时 · 查看服务日志")
                server.terminate()
            }
        } else {
            status = .unreachable
        }
    }

    @objc private func stopService() {
        guard let server, !stopRequested else { return }
        stopRequested = true
        status = .stopping
        if server.isRunning { server.terminate() }
    }

    private func didStop(id: String, exitStatus: Int32) {
        guard instance == id else { return }
        server = nil
        instance = nil
        startDeadline = nil
        status = startupFailed ? .failed("启动超时 · 查看服务日志") :
            stopRequested ? .stopped : .failed("服务已退出（\(exitStatus)）· 查看日志")
        if quitting { NSApp.reply(toApplicationShouldTerminate: true) }
    }

    @objc private func openWorkspace() { NSWorkspace.shared.open(address) }
    @objc private func openLog() {
        if FileManager.default.fileExists(atPath: logFile.path) { NSWorkspace.shared.open(logFile) }
        else { NSWorkspace.shared.open(workspace) }
    }
    @objc private func quitApp() { NSApp.terminate(nil) }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard server != nil else { return .terminateNow }
        quitting = true
        stopService()
        return .terminateLater
    }
}

let app = NSApplication.shared
let bundle = Bundle.main
let environment = ProcessInfo.processInfo.environment
let projectPath = bundle.object(forInfoDictionaryKey: "SecondBrainProject") as? String ?? ""
let defaultWorkspace = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/Application Support/SecondBrain", isDirectory: true)
let workspace = environment["SB_MAC_WORKSPACE"].map { URL(fileURLWithPath: $0, isDirectory: true) }
    ?? defaultWorkspace
let port = environment["SB_MAC_PORT"].flatMap(Int.init).flatMap { (1...65535).contains($0) ? $0 : nil } ?? 8765
let delegate = MenuBarApp(project: URL(fileURLWithPath: projectPath, isDirectory: true),
                          workspace: workspace, port: port)
app.setActivationPolicy(.accessory)
app.delegate = delegate
app.run()
