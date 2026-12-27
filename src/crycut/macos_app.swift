import AppKit
import Foundation
import ImageIO
import ImagePlayground
import PhotosUI
import UniformTypeIdentifiers
import WebKit

typealias JSON = [String: Any]

struct AppError: Error, LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

func argument(_ name: String) -> String? {
    let args = CommandLine.arguments
    guard let index = args.firstIndex(of: name), index + 1 < args.count else { return nil }
    return args[index + 1]
}

let deviceTypes: [NSPasteboard.PasteboardType] =
    NSImage.imageTypes.map { NSPasteboard.PasteboardType($0) } + [.pdf, .fileURL]

func acceptsDeviceType(_ send: NSPasteboard.PasteboardType?, _ receive: NSPasteboard.PasteboardType?) -> Bool {
    guard send == nil, let receive = receive else { return false }
    return deviceTypes.contains(receive)
}

func encodedFile(_ data: Data, name: String, type: String) -> JSON {
    return ["name": name, "data": data.base64EncodedString(), "type": type]
}

func normalizedImage(_ data: Data, name: String) throws -> JSON {
    guard let source = CGImageSourceCreateWithData(data as CFData, nil) else {
        throw AppError("Could not read the selected image.")
    }
    let options: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceThumbnailMaxPixelSize: 3000,
        kCGImageSourceShouldCacheImmediately: true,
    ]
    guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else {
        throw AppError("Could not decode the selected image.")
    }
    let output = NSMutableData()
    guard let destination = CGImageDestinationCreateWithData(output, UTType.png.identifier as CFString, 1, nil) else {
        throw AppError("Could not convert the selected image.")
    }
    CGImageDestinationAddImage(destination, image, nil)
    guard CGImageDestinationFinalize(destination) else {
        throw AppError("Could not convert the selected image.")
    }
    if output.length > 15 * 1024 * 1024 {
        throw AppError("The selected image is too large. Try a smaller image.")
    }
    let base = (name as NSString).deletingPathExtension
    return encodedFile(output as Data, name: (base.isEmpty ? "Image" : base) + ".png", type: "image/png")
}

func readDevicePasteboard(_ pasteboard: NSPasteboard) throws -> [JSON] {
    var files: [JSON] = []
    for item in pasteboard.pasteboardItems ?? [] {
        if let pdf = item.data(forType: .pdf) {
            if pdf.count > 15 * 1024 * 1024 { throw AppError("The scanned document is larger than 15 MB.") }
            files.append(encodedFile(pdf, name: "Scanned document.pdf", type: "application/pdf"))
            continue
        }
        var found = false
        for type in item.types where NSImage.imageTypes.contains(type.rawValue) {
            if let data = item.data(forType: type) {
                files.append(try normalizedImage(data, name: "iPhone image"))
                found = true
                break
            }
        }
        if found { continue }
        if let value = item.string(forType: .fileURL), let url = URL(string: value), url.isFileURL {
            let size = (try url.resourceValues(forKeys: [.fileSizeKey])).fileSize ?? 0
            if size > 15 * 1024 * 1024 { throw AppError("The selected file is larger than 15 MB.") }
            let data = try Data(contentsOf: url)
            if url.pathExtension.lowercased() == "pdf" {
                files.append(encodedFile(data, name: url.lastPathComponent, type: "application/pdf"))
            } else {
                files.append(try normalizedImage(data, name: url.lastPathComponent))
            }
        }
    }
    if files.isEmpty { throw AppError("The device did not provide an image or PDF.") }
    return files
}

final class DeviceReceiver: NSView, NSServicesMenuRequestor {
    weak var owner: AppDelegate?
    override var acceptsFirstResponder: Bool { true }

    override func validRequestor(forSendType sendType: NSPasteboard.PasteboardType?,
                                 returnType: NSPasteboard.PasteboardType?) -> Any? {
        if acceptsDeviceType(sendType, returnType) { return self }
        return super.validRequestor(forSendType: sendType, returnType: returnType)
    }

    func readSelection(from pasteboard: NSPasteboard) -> Bool {
        return owner?.receiveDevice(pasteboard) ?? false
    }
}

final class EditorWebView: WKWebView, NSServicesMenuRequestor {
    weak var owner: AppDelegate?

    override func validRequestor(forSendType sendType: NSPasteboard.PasteboardType?,
                                 returnType: NSPasteboard.PasteboardType?) -> Any? {
        if acceptsDeviceType(sendType, returnType) { return self }
        return super.validRequestor(forSendType: sendType, returnType: returnType)
    }

    func readSelection(from pasteboard: NSPasteboard) -> Bool {
        return owner?.receiveDevice(pasteboard) ?? false
    }
}

final class EditorWindow: NSWindow, NSServicesMenuRequestor {
    weak var owner: AppDelegate?

    override func validRequestor(forSendType sendType: NSPasteboard.PasteboardType?,
                                 returnType: NSPasteboard.PasteboardType?) -> Any? {
        if acceptsDeviceType(sendType, returnType) { return self }
        return super.validRequestor(forSendType: sendType, returnType: returnType)
    }

    func readSelection(from pasteboard: NSPasteboard) -> Bool {
        return owner?.receiveDevice(pasteboard) ?? false
    }
}

@available(macOS 15.1, *)
final class PlaygroundDelegate: NSObject, ImagePlaygroundViewController.Delegate {
    weak var owner: AppDelegate?

    func imagePlaygroundViewController(_ controller: ImagePlaygroundViewController, didCreateImageAt url: URL) {
        do {
            let data = try Data(contentsOf: url)
            let file = try normalizedImage(data, name: "Image Playground")
            owner?.finish(["files": [file]])
        } catch {
            owner?.finish(["error": error.localizedDescription])
        }
    }

    func imagePlaygroundViewControllerDidCancel(_ controller: ImagePlaygroundViewController) {
        owner?.finish(["cancelled": true])
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate,
                         WKScriptMessageHandler, WKUIDelegate, WKNavigationDelegate,
                         PHPickerViewControllerDelegate {
    var window: EditorWindow!
    var webView: EditorWebView?
    var server: Process?
    var serverInput: Pipe?
    var serverOutput = Data()
    var origin: URL?
    var logURL: URL?
    var dataDirectory: URL?
    var printerConfig: URL?
    var ready = false
    var quitting = false
    var terminationPending = false

    var completion: ((JSON) -> Void)?
    var sheet: NSWindow?
    var presentedController: NSViewController?
    var photosController: NSViewController?
    var playgroundDelegate: AnyObject?
    var deviceWindow: EditorWindow?
    var deviceReceiver: DeviceReceiver?

    let companionRequest = argument("--native-request")
    let testDirectory = argument("--test-dir")
    var testTimer: Timer?
    var testBusy = false
    var testQuitAlerts: [JSON] = []
    var testQuitChoice = "cancel"
    var testQuitRemember = false

    var resources: URL { Bundle.main.resourceURL! }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(testDirectory == nil ? .regular : .prohibited)
        buildMenus()
        NSApp.registerServicesMenuSendTypes([], returnTypes: deviceTypes)
        if companionRequest != nil {
            startCompanion()
        } else {
            startEditor()
        }
        if testDirectory == nil { NSApp.activate(ignoringOtherApps: true) }
        if testDirectory != nil {
            testTimer = Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { [weak self] _ in
                self?.pollTest()
            }
        }
    }

    func makeWindow(width: CGFloat, height: CGFloat, title: String) -> EditorWindow {
        let w = EditorWindow(
            contentRect: NSRect(x: 0, y: 0, width: width, height: height),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered, defer: false
        )
        w.owner = self
        w.title = title
        if let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String {
            w.subtitle = "Version \(version)"
        }
        w.isReleasedWhenClosed = false
        w.delegate = self
        w.center()
        return w
    }

    func startCompanion() {
        window = makeWindow(width: 800, height: 600, title: "Open Krikut Design Space — Import image")
        let label = NSTextField(wrappingLabelWithString: "Choose an image to add to your sticker sheet.")
        label.alignment = .center
        let cancel = NSButton(title: "Cancel", target: self, action: #selector(cancelNative))
        let stack = NSStackView(views: [label, cancel])
        stack.orientation = .vertical
        stack.spacing = 16
        stack.translatesAutoresizingMaskIntoConstraints = false
        let content = NSView()
        content.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: content.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: content.centerYAnchor),
            stack.widthAnchor.constraint(lessThanOrEqualTo: content.widthAnchor, constant: -40),
        ])
        window.contentView = content
        window.makeKeyAndOrderFront(nil)
        do {
            let url = URL(fileURLWithPath: companionRequest!)
            guard let request = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? JSON else {
                throw AppError("Invalid import request.")
            }
            DispatchQueue.main.async {
                self.begin(request) { [weak self] result in
                    guard let self = self else { return }
                    let output = url.deletingLastPathComponent().appendingPathComponent("result.json")
                    do {
                        let data = try JSONSerialization.data(withJSONObject: result)
                        try data.write(to: output, options: .atomic)
                    } catch {
                        FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
                    }
                    self.quitting = true
                    NSApp.terminate(nil)
                    _ = self
                }
            }
        } catch {
            fatalStartup(error.localizedDescription)
        }
    }

    func startEditor() {
        window = makeWindow(width: 1360, height: 880, title: "Open Krikut Design Space")
        window.minSize = NSSize(width: 760, height: 560)
        if testDirectory == nil { window.setFrameAutosaveName("crycutEditor") }
        let loading = NSTextField(labelWithString: "Starting Open Krikut Design Space…")
        loading.alignment = .center
        window.contentView = loading
        if testDirectory == nil { window.makeKeyAndOrderFront(nil) }

        do {
            let fm = FileManager.default
            var settings: JSON = [:]
            let settingsURL = resources.appendingPathComponent("settings.json")
            if let data = try? Data(contentsOf: settingsURL),
               let value = try? JSONSerialization.jsonObject(with: data) as? JSON {
                settings = value
            }
            if let custom = argument("--data-dir") {
                let directory = URL(fileURLWithPath: custom, isDirectory: true)
                dataDirectory = directory
                printerConfig = directory.appendingPathComponent("printer.json")
            } else if let project = settings["project"] as? String,
                      fm.fileExists(atPath: project + "/src/crycut/editor/server.py") {
                dataDirectory = URL(fileURLWithPath: project + "/editor-data", isDirectory: true)
                printerConfig = URL(fileURLWithPath: project + "/config/printer.json")
            } else {
                let support = try fm.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                         appropriateFor: nil, create: true)
                    .appendingPathComponent("crycut", isDirectory: true)
                dataDirectory = support
                printerConfig = support.appendingPathComponent("printer.json")
            }
            try fm.createDirectory(at: dataDirectory!, withIntermediateDirectories: true)

            let python = resources.appendingPathComponent("python/bin/python3")
            let process = Process()
            process.executableURL = python
            var args = [
                "-B", "-s", resources.appendingPathComponent("launcher.py").path,
                "--data-dir", dataDirectory!.path,
                "--printer-config", printerConfig!.path,
                "--port", argument("--port") ?? (testDirectory == nil ? "8798" : "0"),
            ]
            if CommandLine.arguments.contains("--disable-printing") || testDirectory != nil {
                args.append("--disable-printing")
            }
            process.arguments = args
            process.currentDirectoryURL = dataDirectory
            var env = ProcessInfo.processInfo.environment
            for key in ["PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "VIRTUAL_ENV"] {
                env.removeValue(forKey: key)
            }
            env["PYTHONHOME"] = resources.appendingPathComponent("python").path
            env["PYTHONNOUSERSITE"] = "1"
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["CRYCUT_BUNDLED_HELPERS"] = Bundle.main.bundleURL
                .appendingPathComponent("Contents/MacOS").path
            env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin:/Applications/Inkscape.app/Contents/MacOS"
            process.environment = env

            let logs = dataDirectory!.appendingPathComponent("logs", isDirectory: true)
            try fm.createDirectory(at: logs, withIntermediateDirectories: true)
            logURL = logs.appendingPathComponent("macos-app.log")
            fm.createFile(atPath: logURL!.path, contents: nil)
            let log = try FileHandle(forWritingTo: logURL!)
            let input = Pipe(), output = Pipe()
            process.standardInput = input
            process.standardOutput = output
            process.standardError = log
            output.fileHandleForReading.readabilityHandler = { [weak self] handle in
                let data = handle.availableData
                if data.isEmpty {
                    handle.readabilityHandler = nil
                    return
                }
                DispatchQueue.main.async { self?.serverStarted(data) }
            }
            process.terminationHandler = { [weak self] _ in
                DispatchQueue.main.async {
                    guard let self = self, !self.quitting else { return }
                    self.fatalStartup("The local editor stopped. Details are in \(self.logURL?.path ?? "the editor log").")
                }
            }
            server = process
            serverInput = input
            try process.run()
        } catch {
            fatalStartup(error.localizedDescription)
        }
    }

    func serverStarted(_ data: Data) {
        serverOutput.append(data)
        guard origin == nil, let text = String(data: serverOutput, encoding: .utf8) else { return }
        for line in text.split(separator: "\n") where line.hasPrefix("crycut editor: ") {
            let value = String(line.dropFirst("crycut editor: ".count))
            if let url = URL(string: value), url.host == "127.0.0.1" {
                origin = url
                createWebView(url)
                return
            }
        }
    }

    func createWebView(_ url: URL) {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = testDirectory == nil ? .default() : .nonPersistent()
        config.userContentController.add(self, name: "crycut")
        let view = EditorWebView(frame: window.contentView?.bounds ?? .zero, configuration: config)
        view.owner = self
        view.uiDelegate = self
        view.navigationDelegate = self
        view.allowsBackForwardNavigationGestures = false
        if #available(macOS 13.3, *) { view.isInspectable = testDirectory != nil }
        webView = view
        window.contentView = view
        view.load(URLRequest(url: url))
    }

    func fatalStartup(_ message: String) {
        quitting = true
        if testDirectory != nil {
            let url = URL(fileURLWithPath: testDirectory!).appendingPathComponent("startup-error.txt")
            try? message.write(to: url, atomically: true, encoding: .utf8)
        } else {
            let alert = NSAlert()
            alert.messageText = "Open Krikut Design Space could not continue"
            alert.informativeText = message
            alert.runModal()
        }
        stopServer()
        NSApp.terminate(nil)
    }

    func stopServer() {
        try? serverInput?.fileHandleForWriting.close()
        serverInput = nil
        if let process = server, process.isRunning {
            process.terminate()
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        stopServer()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window?.makeKeyAndOrderFront(nil)
        return true
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if sender === deviceWindow {
            finish(["cancelled": true])
            return false
        }
        if sender === sheet {
            finish(["cancelled": true])
            return false
        }
        if companionRequest != nil {
            finish(["cancelled": true])
            return false
        }
        NSApp.terminate(nil)
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if quitting || companionRequest != nil || webView == nil || !ready {
            quitting = true
            return .terminateNow
        }
        if terminationPending { return .terminateCancel }
        terminationPending = true
        let script = "return await prepareToQuit();"
        webView!.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { [weak self] result in
            guard let self = self else { return }
            self.terminationPending = false
            switch result {
            case .success(let value):
                let info = value as? JSON ?? [:]
                if info["active"] as? Bool == true {
                    self.showError("A print job is still running. Wait for it to finish before quitting.")
                    NSApp.reply(toApplicationShouldTerminate: false)
                    return
                }
                guard let dirty = info["dirty"] as? Bool else {
                    self.terminationPending = true
                    self.confirmQuitAfterDraftFailure("The editor did not confirm that its drafts were saved.")
                    return
                }
                if dirty && info["automatic"] as? Bool != true {
                    let alert = NSAlert()
                    alert.messageText = "Quit with unsaved changes?"
                    alert.informativeText = "All open tabs and drafts will be restored the next time you open Open Krikut Design Space."
                    alert.addButton(withTitle: "Save and Quit")
                    alert.addButton(withTitle: "Keep Draft and Quit")
                    alert.addButton(withTitle: "Cancel")
                    alert.showsSuppressionButton = true
                    alert.suppressionButton?.title = "Always keep drafts automatically when closing"
                    let choice = self.runQuitAlert(alert)
                    if choice == .alertThirdButtonReturn {
                        NSApp.reply(toApplicationShouldTerminate: false)
                        return
                    }
                    let remember = alert.suppressionButton?.state == .on
                    if choice == .alertFirstButtonReturn {
                        self.terminationPending = true
                        self.webView!.callAsyncJavaScript(
                            "return await saveAllProjectTabs();", arguments: [:], in: nil, in: .page
                        ) { saved in
                            self.terminationPending = false
                            if case .success(let ok) = saved, ok as? Bool == true {
                                self.finishQuit(remember: remember)
                            } else {
                                NSApp.reply(toApplicationShouldTerminate: false)
                            }
                        }
                        return
                    }
                    self.finishQuit(remember: remember)
                    return
                }
                self.quitting = true
                NSApp.reply(toApplicationShouldTerminate: true)
            case .failure(let error):
                let details = (error as NSError).userInfo
                let message = details["WKJavaScriptExceptionMessage"] as? String ?? error.localizedDescription
                self.confirmQuitAfterDraftFailure(message)
            }
        }
        return .terminateLater
    }

    func finishQuit(remember: Bool) {
        guard remember, let view = webView else {
            quitting = true
            NSApp.reply(toApplicationShouldTerminate: true)
            return
        }
        terminationPending = true
        view.callAsyncJavaScript(
            "await saveEditorSetting('keepDraftsOnQuit', true); return true;",
            arguments: [:], in: nil, in: .page
        ) { [weak self] result in
            guard let self = self else { return }
            self.terminationPending = false
            if case .success(let ok) = result, ok as? Bool == true {
                self.quitting = true
                NSApp.reply(toApplicationShouldTerminate: true)
            } else {
                self.showError("The automatic draft setting could not be saved. Your drafts are still preserved.")
                NSApp.reply(toApplicationShouldTerminate: false)
            }
        }
    }

    func confirmQuitAfterDraftFailure(_ message: String) {
        terminationPending = false
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "Could not preserve the current drafts"
        alert.informativeText = message + "\nQuit anyway?"
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: "Quit")
        let quit = runQuitAlert(alert) == .alertSecondButtonReturn
        quitting = quit
        NSApp.reply(toApplicationShouldTerminate: quit)
    }

    func runQuitAlert(_ alert: NSAlert) -> NSApplication.ModalResponse {
        if let directory = testDirectory {
            let entry: JSON = ["title": alert.messageText, "message": alert.informativeText]
            if alert.showsSuppressionButton && testQuitRemember {
                alert.suppressionButton?.state = .on
            }
            testQuitAlerts.append(entry)
            let url = URL(fileURLWithPath: directory).appendingPathComponent("quit-alerts.json")
            if let data = try? JSONSerialization.data(withJSONObject: testQuitAlerts) {
                try? data.write(to: url, options: .atomic)
            }
            switch testQuitChoice {
            case "first": return .alertFirstButtonReturn
            case "second": return .alertSecondButtonReturn
            default:
                return alert.buttons.count == 3 ? .alertThirdButtonReturn : .alertFirstButtonReturn
            }
        }
        return alert.runModal()
    }

    /* Menus */

    func addMenu(_ title: String, to main: NSMenu) -> NSMenu {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        let menu = NSMenu(title: title)
        item.submenu = menu
        main.addItem(item)
        return menu
    }

    @discardableResult
    func item(_ menu: NSMenu, _ title: String, _ action: Selector?, _ key: String = "",
              target: AnyObject? = nil, modifiers: NSEvent.ModifierFlags = [.command]) -> NSMenuItem {
        let entry = NSMenuItem(title: title, action: action, keyEquivalent: key)
        entry.target = target
        entry.keyEquivalentModifierMask = modifiers
        menu.addItem(entry)
        return entry
    }

    func command(_ menu: NSMenu, _ title: String, _ id: String, _ key: String = "",
                 modifiers: NSEvent.ModifierFlags = [.command]) {
        let entry = item(menu, title, #selector(runCommand(_:)), key, target: self, modifiers: modifiers)
        entry.representedObject = id
    }

    func deviceItem(_ menu: NSMenu) {
        let entry = NSMenuItem(title: "Import from iPhone or iPad", action: nil, keyEquivalent: "")
        entry.identifier = NSMenuItem.importFromDeviceIdentifier
        menu.addItem(entry)
    }

    func buildMenus() {
        let main = NSMenu()
        let app = addMenu("Open Krikut Design Space", to: main)
        item(app, "About Open Krikut Design Space", #selector(NSApplication.orderFrontStandardAboutPanel(_:)))
        app.addItem(.separator())
        command(app, "Settings…", "settings", ",")
        app.addItem(.separator())
        let services = NSMenu(title: "Services")
        let serviceItem = NSMenuItem(title: "Services", action: nil, keyEquivalent: "")
        serviceItem.submenu = services
        app.addItem(serviceItem)
        NSApp.servicesMenu = services
        app.addItem(.separator())
        item(app, "Hide Open Krikut Design Space", #selector(NSApplication.hide(_:)), "h")
        item(app, "Quit Open Krikut Design Space", #selector(NSApplication.terminate(_:)), "q")

        let file = addMenu("File", to: main)
        command(file, "New Project", "new", "n")
        command(file, "Open Project…", "open", "o")
        command(file, "Save Project", "save", "s")
        file.addItem(.separator())
        command(file, "Import File…", "import", "i")
        command(file, "Import from Photos…", "import-photos")
        deviceItem(file)
        command(file, "Image Playground…", "image-playground")
        command(file, "Add QR Code…", "add-qr")
        file.addItem(.separator())
        command(file, "Export…", "export", "e")
        file.addItem(.separator())
        item(file, "Close Window", #selector(NSWindow.performClose(_:)), "w")

        let edit = addMenu("Edit", to: main)
        item(edit, "Undo", #selector(undoEdit(_:)), "z", target: self)
        item(edit, "Redo", #selector(redoEdit(_:)), "z", target: self, modifiers: [.command, .shift])
        edit.addItem(.separator())
        item(edit, "Cut", #selector(cutEdit(_:)), "x", target: self)
        item(edit, "Copy", #selector(copyEdit(_:)), "c", target: self)
        item(edit, "Paste", #selector(pasteEdit(_:)), "v", target: self)
        item(edit, "Select All", #selector(NSText.selectAll(_:)), "a")

        let image = addMenu("Image", to: main)
        command(image, "Remove Background…", "remove-background")
        command(image, "Image Effects…", "image-effects")
        command(image, "Recognize Text…", "recognize-text")

        let windows = addMenu("Window", to: main)
        item(windows, "Minimize", #selector(NSWindow.performMiniaturize(_:)), "m")
        item(windows, "Zoom", #selector(NSWindow.performZoom(_:)))
        NSApp.windowsMenu = windows
        NSApp.mainMenu = main
    }

    @objc func runCommand(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String, let view = webView, ready else { return }
        let script = """
        if (document.getElementById('dialog').open) return;
        const button = document.getElementById(id);
        if (!button || button.disabled || button.closest('[hidden]')) return;
        if (button.closest('fieldset') && button.closest('fieldset').disabled) return;
        button.click();
        """
        view.callAsyncJavaScript(script, arguments: ["id": id], in: nil, in: .page, completionHandler: nil)
    }

    func history(_ redo: Bool) {
        if let text = NSApp.keyWindow?.firstResponder as? NSTextView {
            if redo { text.undoManager?.redo() } else { text.undoManager?.undo() }
            return
        }
        guard let view = webView else { return }
        let script = """
        const a = document.activeElement;
        if (a && a.closest && a.closest('input, textarea, [contenteditable=true]')) {
          document.execCommand(redo ? 'redo' : 'undo');
        } else if (!document.getElementById('dialog').open) {
          if (redo) windowRedo(); else windowUndo();
        }
        """
        view.callAsyncJavaScript(script, arguments: ["redo": redo], in: nil, in: .page, completionHandler: nil)
    }

    func clipboardEdit(_ action: String, _ selector: Selector) {
        let fallback = {
            NSApp.sendAction(selector, to: nil, from: nil)
        }
        guard let view = webView, ready,
              NSApp.keyWindow === window || (testDirectory != nil && NSApp.keyWindow == nil),
              window.attachedSheet == nil,
              !(window.firstResponder is NSTextView) else {
            fallback()
            return
        }
        view.callAsyncJavaScript("return nativeClipboard(action);", arguments: ["action": action],
                                 in: nil, in: .page) { result in
            if case .success(let handled) = result, handled as? Bool == true { return }
            fallback()
        }
    }

    @objc func cutEdit(_ sender: Any?) { clipboardEdit("cut", #selector(NSText.cut(_:))) }
    @objc func copyEdit(_ sender: Any?) { clipboardEdit("copy", #selector(NSText.copy(_:))) }
    @objc func pasteEdit(_ sender: Any?) { clipboardEdit("paste", #selector(NSText.paste(_:))) }

    @objc func undoEdit(_ sender: Any?) { history(false) }
    @objc func redoEdit(_ sender: Any?) { history(true) }

    /* Native import requests */

    func begin(_ request: JSON, completion callback: @escaping (JSON) -> Void) {
        if completion != nil {
            callback(["error": "Finish or cancel the open macOS window first."])
            return
        }
        completion = callback
        switch request["action"] as? String ?? "" {
        case "photos": showPhotos()
        case "playground": showPlayground(request)
        case "continuity": showContinuity()
        default: finish(["error": "Unknown macOS action."])
        }
    }

    func hostController() -> NSViewController {
        if let existing = window.contentViewController { return existing }
        let controller = NSViewController()
        let content = window.contentView ?? NSView()
        controller.view = content
        window.contentViewController = controller
        return controller
    }

    func showPhotos() {
        // This configuration gives the app only the photos the user selects.
        var config = PHPickerConfiguration()
        config.filter = .images
        config.selectionLimit = 10
        config.selection = .ordered
        config.preferredAssetRepresentationMode = .compatible
        let picker = PHPickerViewController(configuration: config)
        picker.delegate = self

        // PHPicker does not use preferredContentSize when presented as a sheet.
        // Give it an explicit window and keep its view pinned to that window.
        let available = (window.screen ?? NSScreen.main)?.visibleFrame.size
            ?? NSSize(width: 1100, height: 800)
        let size = NSSize(
            width: min(1000, max(600, available.width - 80)),
            height: min(700, max(450, available.height - 120))
        )
        let container = NSViewController()
        let content = NSView(frame: NSRect(origin: .zero, size: size))
        container.view = content
        container.addChild(picker)
        let pickerView = picker.view
        pickerView.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(pickerView)
        NSLayoutConstraint.activate([
            pickerView.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            pickerView.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            pickerView.topAnchor.constraint(equalTo: content.topAnchor),
            pickerView.bottomAnchor.constraint(equalTo: content.bottomAnchor),
        ])

        if companionRequest != nil {
            window.title = "Open Krikut Design Space — Photos"
            window.contentView = content
            window.setContentSize(size)
            window.contentMinSize = NSSize(width: 600, height: 450)
            window.center()
        } else {
            let pickerWindow = makeWindow(width: size.width, height: size.height, title: "Photos")
            pickerWindow.contentView = content
            pickerWindow.setContentSize(size)
            pickerWindow.contentMinSize = NSSize(width: 600, height: 450)
            sheet = pickerWindow
            window.beginSheet(pickerWindow)
        }
        photosController = container
        content.layoutSubtreeIfNeeded()
    }

    func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
        if results.isEmpty {
            finish(["cancelled": true])
            return
        }
        loadPhotos(results.map { $0.itemProvider })
    }

    func loadPhotos(_ providers: [NSItemProvider]) {
        var files = [JSON?](repeating: nil, count: providers.count)
        var errors: [String] = []
        let lock = NSLock()
        let group = DispatchGroup()
        for (index, provider) in providers.enumerated() {
            let type = provider.registeredTypeIdentifiers.first {
                UTType($0)?.conforms(to: .image) == true
            }
            guard let type = type else {
                lock.lock()
                errors.append("A selected item is not an image.")
                lock.unlock()
                continue
            }
            group.enter()
            provider.loadDataRepresentation(forTypeIdentifier: type) { data, error in
                defer { group.leave() }
                do {
                    guard let data = data else {
                        throw AppError(error?.localizedDescription ?? "Could not load the selected photo.")
                    }
                    let file = try normalizedImage(data, name: provider.suggestedName ?? "Photo")
                    lock.lock()
                    files[index] = file
                    lock.unlock()
                } catch {
                    lock.lock()
                    errors.append(error.localizedDescription)
                    lock.unlock()
                }
            }
        }
        group.notify(queue: .main) { [weak self] in
            if !errors.isEmpty {
                self?.finish(["error": errors.joined(separator: " ")])
            } else {
                self?.finish(["files": files.compactMap { $0 }])
            }
        }
    }

    func showPlayground(_ request: JSON) {
        guard #available(macOS 15.1, *) else {
            finish(["error": "Image Playground requires macOS 15.1 or later."])
            return
        }
        guard ImagePlaygroundViewController.isAvailable else {
            finish(["error": "Image Playground is unavailable. It requires a supported Mac with Apple Intelligence enabled."])
            return
        }
        let controller = ImagePlaygroundViewController()
        let delegate = PlaygroundDelegate()
        delegate.owner = self
        playgroundDelegate = delegate
        controller.delegate = delegate
        if let prompt = request["prompt"] as? String, !prompt.isEmpty {
            controller.concepts = [.text(prompt)]
        }
        if let value = request["image"] as? String {
            guard let comma = value.firstIndex(of: ","),
                  let data = Data(base64Encoded: String(value[value.index(after: comma)...])),
                  let image = NSImage(data: data) else {
                finish(["error": "Could not read the starting image."])
                return
            }
            controller.sourceImage = image
        }
        presentedController = controller
        hostController().presentAsSheet(controller)
    }

    func showContinuity() {
        let w = makeWindow(width: 520, height: 220, title: "Import from iPhone or iPad")
        let receiver = DeviceReceiver(frame: NSRect(x: 0, y: 0, width: 520, height: 220))
        receiver.owner = self
        let label = NSTextField(wrappingLabelWithString:
            "Choose a nearby iPhone or iPad to take a photo, scan a document, or add a sketch. The device must use the same Apple Account, with Wi-Fi and Bluetooth turned on.")
        label.alignment = .center
        let choose = NSButton(title: "Choose Device…", target: self, action: #selector(showDeviceMenu(_:)))
        choose.bezelStyle = .rounded
        let cancel = NSButton(title: "Cancel", target: self, action: #selector(cancelNative))
        cancel.bezelStyle = .rounded
        cancel.keyEquivalent = "\u{1b}"
        let buttons = NSStackView(views: [cancel, choose])
        buttons.orientation = .horizontal
        buttons.spacing = 10
        let stack = NSStackView(views: [label, buttons])
        stack.orientation = .vertical
        stack.spacing = 22
        stack.translatesAutoresizingMaskIntoConstraints = false
        receiver.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: receiver.leadingAnchor, constant: 28),
            stack.trailingAnchor.constraint(equalTo: receiver.trailingAnchor, constant: -28),
            stack.centerYAnchor.constraint(equalTo: receiver.centerYAnchor),
            label.widthAnchor.constraint(equalTo: stack.widthAnchor),
        ])
        w.contentView = receiver
        w.initialFirstResponder = receiver
        deviceWindow = w
        deviceReceiver = receiver
        window.beginSheet(w)
        w.makeFirstResponder(receiver)
    }

    @objc func showDeviceMenu(_ sender: NSButton) {
        if let receiver = deviceReceiver { deviceWindow?.makeFirstResponder(receiver) }
        let menu = NSMenu(title: "Import from iPhone or iPad")
        deviceItem(menu)
        menu.update()
        // The File menu contains the same system-provided device commands.
        if menu.items.isEmpty || menu.items.allSatisfy({ $0.submenu == nil && !$0.isEnabled }) {
            let note = NSMenuItem(title: "No nearby device is available", action: nil, keyEquivalent: "")
            note.isEnabled = false
            menu.addItem(note)
        }
        menu.popUp(positioning: nil, at: NSPoint(x: 0, y: sender.bounds.height), in: sender)
    }

    func receiveDevice(_ pasteboard: NSPasteboard) -> Bool {
        do {
            let files = try readDevicePasteboard(pasteboard)
            if completion != nil {
                finish(["files": files])
                return true
            }
            guard let view = webView, ready else { return false }
            view.callAsyncJavaScript(
                "await importNativeFiles(files);", arguments: ["files": files],
                in: nil, in: .page
            ) { [weak self] result in
                if case .failure(let error) = result { self?.showError(error.localizedDescription) }
            }
            return true
        } catch {
            if completion != nil { finish(["error": error.localizedDescription]) }
            else { showError(error.localizedDescription) }
            return false
        }
    }

    @objc func cancelNative() {
        finish(["cancelled": true])
    }

    func finish(_ result: JSON) {
        guard let callback = completion else { return }
        completion = nil
        if let controller = presentedController {
            controller.dismiss(controller)
        }
        presentedController = nil
        if let controller = photosController {
            for child in controller.children {
                child.view.removeFromSuperview()
                child.removeFromParent()
            }
            photosController = nil
        }
        if let w = sheet {
            window.endSheet(w)
            w.orderOut(nil)
            sheet = nil
        }
        playgroundDelegate = nil
        if let w = deviceWindow {
            window.endSheet(w)
            w.orderOut(nil)
        }
        deviceWindow = nil
        deviceReceiver = nil
        if let view = webView { window.makeFirstResponder(view) }
        callback(result)
    }

    /* Web bridge */

    func isLocal(_ url: URL?) -> Bool {
        guard let url = url, let origin = origin else { return false }
        return url.scheme == "http" && url.host == origin.host && url.port == origin.port
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame,
              isLocal(message.frameInfo.request.url),
              let body = message.body as? JSON,
              let id = body["id"] as? Int,
              let action = body["action"] as? String else { return }
        let reply: (JSON) -> Void = { [weak self] result in
            var value = result
            value["id"] = id
            self?.webView?.callAsyncJavaScript(
                "window.crycutNativeReply(reply);", arguments: ["reply": value],
                in: nil, in: .page, completionHandler: nil
            )
        }
        do {
            switch action {
            case "photos", "playground", "continuity":
                begin(body, completion: reply)
            case "save-file":
                guard let encoded = body["data"] as? String,
                      let data = Data(base64Encoded: encoded),
                      let name = body["name"] as? String else {
                    throw AppError("Invalid export file.")
                }
                if let test = testDirectory {
                    let url = URL(fileURLWithPath: test).appendingPathComponent((name as NSString).lastPathComponent)
                    try data.write(to: url, options: .atomic)
                    reply(["saved": true])
                    return
                }
                let panel = NSSavePanel()
                panel.nameFieldStringValue = (name as NSString).lastPathComponent
                panel.canCreateDirectories = true
                panel.beginSheetModal(for: window) { response in
                    guard response == .OK, let url = panel.url else {
                        reply(["cancelled": true])
                        return
                    }
                    do {
                        try data.write(to: url, options: .atomic)
                        reply(["saved": true])
                    } catch {
                        reply(["error": error.localizedDescription])
                    }
                }
            case "draft-read":
                let url = dataDirectory!.appendingPathComponent("macos-draft.json")
                if FileManager.default.fileExists(atPath: url.path) {
                    let value = try JSONSerialization.jsonObject(with: Data(contentsOf: url))
                    reply(["draft": value])
                } else {
                    reply([:])
                }
            case "draft-write":
                guard let draft = body["draft"] as? JSON else { throw AppError("Invalid draft.") }
                let data = try JSONSerialization.data(withJSONObject: draft)
                try data.write(to: dataDirectory!.appendingPathComponent("macos-draft.json"), options: .atomic)
                reply(["saved": true])
            default:
                reply(["error": "Unknown macOS action."])
            }
        } catch {
            reply(["error": error.localizedDescription])
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        ready = true
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        ready = false
        webView.reload()
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = navigationAction.request.url
        if isLocal(url) {
            decisionHandler(.allow)
        } else {
            if navigationAction.navigationType == .linkActivated, let url = url,
               url.scheme == "https" || url.scheme == "http" {
                NSWorkspace.shared.open(url)
            }
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        guard frame.isMainFrame, isLocal(frame.request.url) else {
            completionHandler(nil)
            return
        }
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func showError(_ message: String) {
        let alert = NSAlert()
        alert.messageText = "Open Krikut Design Space"
        alert.informativeText = message
        if let window = window, window.attachedSheet == nil {
            alert.beginSheetModal(for: window)
        } else {
            alert.runModal()
        }
    }

    /* Local verification, enabled only by an explicit --test-dir argument. */

    func pollTest() {
        guard !testBusy, let directory = testDirectory else { return }
        let root = URL(fileURLWithPath: directory, isDirectory: true)
        let input = root.appendingPathComponent("command.json")
        guard let data = try? Data(contentsOf: input),
              let command = try? JSONSerialization.jsonObject(with: data) as? JSON else { return }
        try? FileManager.default.removeItem(at: input)
        testBusy = true
        let respond: (JSON) -> Void = { [weak self] result in
            if let output = try? JSONSerialization.data(withJSONObject: result, options: [.fragmentsAllowed]) {
                try? output.write(to: root.appendingPathComponent("response.json"), options: .atomic)
            }
            self?.testBusy = false
        }
        switch command["type"] as? String ?? "" {
        case "js":
            guard let view = webView, ready else { respond(["error": "Editor is not ready."]); return }
            view.callAsyncJavaScript(command["script"] as? String ?? "", arguments: [:], in: nil, in: .page) { result in
                switch result {
                case .success(let value): respond(["result": value])
                case .failure(let error): respond(["error": String(describing: error)])
                }
            }
        case "snapshot":
            guard let view = webView else { respond(["error": "No editor."]); return }
            view.takeSnapshot(with: nil) { image, error in
                guard let image = image, let tiff = image.tiffRepresentation,
                      let bitmap = NSBitmapImageRep(data: tiff),
                      let png = bitmap.representation(using: .png, properties: [:]) else {
                    respond(["error": error?.localizedDescription ?? "Snapshot failed."]); return
                }
                do {
                    try png.write(to: root.appendingPathComponent("snapshot.png"))
                    respond(["saved": true])
                } catch { respond(["error": error.localizedDescription]) }
            }
        case "info":
            var playground = false
            if #available(macOS 15.1, *) { playground = ImagePlaygroundViewController.isAvailable }
            let receiver = (deviceReceiver as NSResponder?) ?? webView
            let valid = receiver?.validRequestor(forSendType: nil, returnType: .png)
            respond([
                "ready": ready,
                "origin": origin?.absoluteString ?? "",
                "window": window?.title ?? "",
                "visible": window?.isVisible ?? false,
                "windows": NSApp.windows.filter { $0.isVisible }.map { $0.title },
                "menus": NSApp.mainMenu?.items.map { top -> JSON in
                    ["title": top.title, "items": top.submenu?.items.map { entry -> JSON in
                        ["title": entry.title, "identifier": entry.identifier?.rawValue ?? "",
                         "children": entry.submenu?.items.map { $0.title } ?? []]
                    } ?? []]
                } ?? [],
                "deviceReceiver": valid != nil,
                "playgroundAvailable": playground,
                "presented": presentedController.map { String(describing: type(of: $0)) } ?? "",
                "photosPicker": photosController?.children.first.map { picker -> JSON in
                    let view = picker.view
                    return [
                        "width": view.frame.width,
                        "height": view.frame.height,
                        "windowWidth": view.window?.frame.width ?? 0,
                        "windowHeight": view.window?.frame.height ?? 0,
                        "subviews": view.subviews.map {
                            ["type": String(describing: type(of: $0)),
                             "width": $0.frame.width, "height": $0.frame.height] as JSON
                        },
                    ]
                } ?? [:],
                "serverPID": server?.processIdentifier ?? 0,
            ])
        case "device":
            let pasteboard = NSPasteboard.withUniqueName()
            defer { pasteboard.releaseGlobally() }
            do {
                let path = command["path"] as? String ?? ""
                let data = try Data(contentsOf: URL(fileURLWithPath: path))
                pasteboard.setData(data, forType: path.lowercased().hasSuffix(".pdf") ? .pdf : .png)
                let receiver = (deviceReceiver as NSResponder?) ?? webView
                guard let valid = receiver?.validRequestor(forSendType: nil, returnType: .png) as? NSServicesMenuRequestor else {
                    throw AppError("No device receiver.")
                }
                respond(["accepted": valid.readSelection?(from: pasteboard) ?? false])
            } catch { respond(["error": error.localizedDescription]) }
        case "photo":
            let path = command["path"] as? String ?? ""
            do {
                let data = try Data(contentsOf: URL(fileURLWithPath: path))
                let provider = NSItemProvider(item: data as NSData, typeIdentifier: UTType.png.identifier)
                provider.suggestedName = "Selected photo"
                begin(["action": "continuity"]) { result in respond(result) }
                loadPhotos([provider])
            } catch { respond(["error": error.localizedDescription]) }
        case "cancel":
            finish(["cancelled": true])
            respond(["cancelled": true])
        case "request-quit":
            testQuitChoice = command["choice"] as? String ?? "cancel"
            testQuitRemember = command["remember"] as? Bool ?? false
            let path = command["path"] as? String ?? "application"
            respond(["requested": true])
            DispatchQueue.main.async {
                switch path {
                case "window-close":
                    // The red close button and File > Close Window both use performClose.
                    self.window.performClose(nil)
                case "close-button":
                    self.window.standardWindowButton(.closeButton)?.performClick(nil)
                case "quit-menu", "close-menu":
                    let title = path == "quit-menu" ? "Quit Open Krikut Design Space" : "Close Window"
                    for top in NSApp.mainMenu?.items ?? [] {
                        guard let menu = top.submenu,
                              let index = menu.items.firstIndex(where: { $0.title == title }) else { continue }
                        let entry = menu.items[index]
                        if path == "close-menu" {
                            // Hidden test windows cannot become key, so deliver the
                            // menu action directly to the editor window.
                            if let action = entry.action { NSApp.sendAction(action, to: self.window, from: entry) }
                        } else {
                            menu.performActionForItem(at: index)
                        }
                        return
                    }
                default:
                    NSApp.terminate(nil)
                }
            }
        case "quit":
            respond(["quitting": true])
            quitting = true
            NSApp.terminate(nil)
        default:
            respond(["error": "Unknown test command."])
        }
    }
}

@main
struct CrycutApp {
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}
