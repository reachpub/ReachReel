import AppKit
import WebKit

private struct Session: Decodable {
    let port: Int
    let token: String
}

final class Studio: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate,
                    WKUIDelegate, WKScriptMessageHandler, WKDownloadDelegate {
    private let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1360, height: 880),
                                  styleMask: [.titled, .resizable, .closable, .miniaturizable],
                                  backing: .buffered, defer: false)
    private let server = Process()
    private let control = Pipe()
    private var web: WKWebView?
    private var port = 0
    private var quitting = false
    private let preferences = UserDefaults.standard
    private let chinese = Locale.preferredLanguages.first?.hasPrefix("zh") == true

    private func text(_ en: String, _ zh: String) -> String {
        return chinese ? zh : en
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let main = NSMenu()
        let app = NSMenuItem()
        main.addItem(app)
        let items = NSMenu()
        let settings = items.addItem(withTitle: text("Settings…", "设置…"),
                                     action: #selector(openSettings), keyEquivalent: ",")
        settings.target = self
        items.addItem(.separator())
        items.addItem(withTitle: text("Quit ReachReel", "退出 ReachReel"),
                      action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        app.submenu = items
        let file = NSMenuItem()
        main.addItem(file)
        let fileMenu = NSMenu(title: text("File", "文件"))
        let openVideoItem = fileMenu.addItem(withTitle: text("Open Video File…", "打开视频文件…"),
                                             action: #selector(openVideoFile), keyEquivalent: "o")
        openVideoItem.target = self
        let openFolderItem = fileMenu.addItem(withTitle: text("Open Folder (Batch)…", "打开文件夹（批量处理）…"),
                                              action: #selector(openBatchFolder), keyEquivalent: "O")
        openFolderItem.keyEquivalentModifierMask = [.command, .shift]
        openFolderItem.target = self
        file.submenu = fileMenu
        let edit = NSMenuItem()
        main.addItem(edit)
        let clipboard = NSMenu(title: text("Edit", "编辑"))
        for (title, action, key) in [
            (text("Cut", "剪切"), "cut:", "x"), (text("Copy", "复制"), "copy:", "c"),
            (text("Paste", "粘贴"), "paste:", "v"), (text("Select All", "全选"), "selectAll:", "a")
        ] {
            clipboard.addItem(withTitle: title, action: NSSelectorFromString(action), keyEquivalent: key)
        }
        edit.submenu = clipboard
        let helpItem = NSMenuItem()
        main.addItem(helpItem)
        let help = NSMenu(title: text("Help", "帮助"))
        let guide = help.addItem(withTitle: text("User Guide", "新手指南"),
                                 action: #selector(openGuide), keyEquivalent: "")
        guide.target = self
        helpItem.submenu = help
        NSApp.mainMenu = main
        window.title = "ReachReel Studio"
        window.minSize = NSSize(width: 1050, height: 680)
        window.backgroundColor = NSColor(calibratedWhite: 0.09, alpha: 1)
        window.delegate = self
        window.center()
        let loading = NSTextField(labelWithString: text("Opening Studio…", "正在启动 Studio…"))
        loading.textColor = .white
        loading.alignment = .center
        loading.frame = window.contentView!.bounds
        loading.autoresizingMask = [.width, .height]
        window.contentView = loading
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        launch()
    }

    @objc private func openSettings() {
        showStudioControl("settings")
    }

    @objc private func openVideoFile() {
        showStudioControl("open-video")
    }

    @objc private func openBatchFolder() {
        showStudioControl("open-folder")
    }

    @objc private func openGuide() {
        showStudioControl("guide")
    }

    private func showStudioControl(_ control: String) {
        guard let web, local(web.url) else { return }
        let script = """
        (() => {
          const studio = document.getElementById("studio");
          if (studio && studio.dataset.setup === "open") {
            document.getElementById("setup-close").click();
          }
          if ("\(control)" === "settings") {
            if (document.getElementById("system-workspace").hidden) {
              document.getElementById("system-open").click();
            }
          } else if ("\(control)" === "open-video") {
            const input = document.getElementById("video-file");
            if (input) input.click();
          } else if ("\(control)" === "open-folder") {
            const folder = document.getElementById("folder-files") || document.getElementById("batch-files");
            if (folder) folder.click();
          } else {
            const guide = document.getElementById("start-guide");
            if (!guide.open) document.getElementById("guide-open").click();
          }
        })()
        """
        web.evaluateJavaScript(script, completionHandler: nil)
    }

    private func launch() {
        guard let resources = Bundle.main.resourceURL else { return fail() }
        let runtime = resources.appendingPathComponent("python")
        let binaries = resources.appendingPathComponent("bin")
        server.executableURL = runtime.appendingPathComponent("bin/python3.12")
        server.arguments = ["-I", "-B", "-m", "reachreel.server.desktop"]
        server.currentDirectoryURL = FileManager.default.homeDirectoryForCurrentUser
        var environment = ProcessInfo.processInfo.environment
        environment["FFMPEG_FULL"] = binaries.appendingPathComponent("ffmpeg").path
        environment["PATH"] = binaries.path + ":/usr/bin:/bin:/usr/sbin:/sbin"
        environment["REACHREEL_DESKTOP_LOCALE"] = Locale.preferredLanguages.first ?? "en"
        server.environment = environment
        let reply = Pipe()
        server.standardInput = control
        server.standardOutput = reply
        server.standardError = FileHandle.nullDevice
        server.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                guard let self else { return }
                if self.quitting { NSApp.reply(toApplicationShouldTerminate: true) }
                else { self.fail() }
            }
        }
        do { try server.run() } catch { return fail() }
        DispatchQueue.global().async { [weak self] in
            let data = reply.fileHandleForReading.readDataToEndOfFile()
            let session = try? JSONDecoder().decode(Session.self, from: data)
            DispatchQueue.main.async {
                guard let self, self.server.isRunning, !self.quitting else { return }
                guard let session else { return self.fail() }
                self.show(session)
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 45) { [weak self] in
            if let self, self.web == nil && !self.quitting { self.fail() }
        }
    }

    private func show(_ session: Session) {
        port = session.port
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        let lang = preferences.string(forKey: "language") ?? ""
        let started = preferences.bool(forKey: "started")
        let json = try! JSONSerialization.data(withJSONObject: ["language":lang, "started":started])
        let options = String(decoding: json, as: UTF8.self)
        let script = """
        if (location.origin === "http://127.0.0.1:\(port)") {
            window.reachreelDesktop = \(options);
            sessionStorage.setItem("reachreel_token", "\(session.token)");
        }
        """
        config.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart,
                                                                forMainFrameOnly: true))
        config.userContentController.add(self, name: "desktop")
        let view = WKWebView(frame: window.contentView!.bounds, configuration: config)
        view.uiDelegate = self
        view.navigationDelegate = self
        window.contentView = view
        web = view
        view.load(URLRequest(url: URL(string: "http://127.0.0.1:\(port)/")!))
    }

    private func fail() {
        guard !quitting else { return }
        let alert = NSAlert()
        alert.messageText = text("Studio could not start", "Studio 启动失败")
        alert.informativeText = text("Check that the app was copied in full and the workspace is accessible.",
                                     "请确认应用已完整复制，且工作区可访问。")
        alert.runModal()
        NSApp.terminate(nil)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if !server.isRunning { return .terminateNow }
        if quitting { return .terminateLater }
        quitting = true
        web?.stopLoading()
        try? control.fileHandleForWriting.close()
        return .terminateLater
    }

    private func local(_ url: URL?) -> Bool {
        url?.scheme == "http" && url?.host == "127.0.0.1" && url?.port == port
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, local(message.frameInfo.request.url),
              let body = message.body as? [String:Any] else { return }
        if let language = body["language"] as? String, ["zh-CN", "en"].contains(language) {
            preferences.set(language, forKey: "language")
        }
        if body["started"] as? Bool == true { preferences.set(true, forKey: "started") }
        if body["ollama"] as? Bool == true {
            let workspace = NSWorkspace.shared
            let candidates = [URL(fileURLWithPath: "/Applications/Ollama.app"),
                              FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications/Ollama.app")]
            if let app = candidates.first(where: { FileManager.default.fileExists(atPath: $0.path) }) {
                workspace.openApplication(at: app, configuration: .init())
            } else {
                workspace.open(URL(string: "https://ollama.com/download/mac")!)
            }
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard local(action.request.url) else { decisionHandler(.cancel); return }
        decisionHandler(action.shouldPerformDownload ? .download : .allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        guard local(response.response.url) else { decisionHandler(.cancel); return }
        let responseHeaders = response.response as? HTTPURLResponse
        let attachment = responseHeaders?.value(forHTTPHeaderField: "Content-Disposition")?.hasPrefix("attachment") == true
        decisionHandler(attachment || !response.canShowMIMEType ? .download : .allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = (suggestedFilename as NSString).lastPathComponent
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.url : nil) }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = !parameters.allowsDirectories
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.urls : nil) }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: text("Continue", "继续"))
        alert.addButton(withTitle: text("Cancel", "取消"))
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    @available(macOS 12.0, *)
    func webView(_ webView: WKWebView,
                 requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo,
                 type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        let isLocal = origin.`protocol` == "http" && origin.host == "127.0.0.1" && origin.port == port
        decisionHandler(isLocal && type == .microphone ? .grant : .deny)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        webView.reload()
    }
}

let application = NSApplication.shared
let studio = Studio()
application.setActivationPolicy(.regular)
application.delegate = studio
application.run()
