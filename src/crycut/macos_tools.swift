import AppKit
import CoreImage
import CoreText
import Foundation
import ImageIO
import PDFKit
import UniformTypeIdentifiers
import Vision

struct ToolError: Error, CustomStringConvertible {
    let description: String
    init(_ description: String) { self.description = description }
}

let ciContext = CIContext(options: [.cacheIntermediates: false])

func string(_ request: [String: Any], _ key: String) throws -> String {
    guard let value = request[key] as? String else { throw ToolError("Missing \(key).") }
    return value
}

func number(_ request: [String: Any], _ key: String, _ fallback: Double = 0) -> Double {
    return (request[key] as? NSNumber)?.doubleValue ?? fallback
}

func loadImage(_ path: String, maxPixels: Int = 3000) throws -> CGImage {
    let url = URL(fileURLWithPath: path)
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil) else {
        throw ToolError("Could not read this image.")
    }
    let options: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceThumbnailMaxPixelSize: maxPixels,
        kCGImageSourceShouldCacheImmediately: true,
    ]
    guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else {
        throw ToolError("Could not decode this image.")
    }
    return image
}

func savePNG(_ image: CGImage, _ path: String) throws {
    let url = URL(fileURLWithPath: path)
    guard let destination = CGImageDestinationCreateWithURL(
        url as CFURL, UTType.png.identifier as CFString, 1, nil
    ) else { throw ToolError("Could not create the output image.") }
    CGImageDestinationAddImage(destination, image, nil)
    guard CGImageDestinationFinalize(destination) else {
        throw ToolError("Could not write the output image.")
    }
}

func bitmap(_ width: Int, _ height: Int) throws -> CGContext {
    guard width > 0, height > 0,
          let context = CGContext(
            data: nil, width: width, height: height, bitsPerComponent: 8,
            bytesPerRow: width * 4, space: CGColorSpace(name: CGColorSpace.sRGB)!,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
          ) else { throw ToolError("Could not create the image canvas.") }
    return context
}

func pdfDocument(_ path: String) throws -> PDFDocument {
    guard let document = PDFDocument(url: URL(fileURLWithPath: path)) else {
        throw ToolError("Could not read this PDF.")
    }
    if document.isLocked { throw ToolError("This PDF is password-protected.") }
    if document.pageCount == 0 { throw ToolError("This PDF has no pages.") }
    return document
}

func renderPDF(_ document: PDFDocument, index: Int) throws -> CGImage {
    guard index >= 0, index < document.pageCount, let page = document.page(at: index) else {
        throw ToolError("The selected PDF page does not exist.")
    }
    let box = page.bounds(for: .cropBox)
    let rotation = ((page.rotation % 360) + 360) % 360
    let width = rotation == 90 || rotation == 270 ? box.height : box.width
    let height = rotation == 90 || rotation == 270 ? box.width : box.height
    guard width > 0, height > 0 else { throw ToolError("The PDF page has an invalid size.") }
    let scale = 2400 / max(width, height)
    let context = try bitmap(max(1, Int((width * scale).rounded())), max(1, Int((height * scale).rounded())))
    context.clear(CGRect(x: 0, y: 0, width: context.width, height: context.height))
    context.scaleBy(x: CGFloat(context.width) / width, y: CGFloat(context.height) / height)
    page.draw(with: .cropBox, to: context)
    guard let image = context.makeImage() else { throw ToolError("Could not render the PDF page.") }
    return image
}

func apply(_ name: String, _ image: CIImage, _ values: [String: Any] = [:]) throws -> CIImage {
    guard let filter = CIFilter(name: name) else { throw ToolError("The image effect is unavailable.") }
    filter.setValue(image, forKey: kCIInputImageKey)
    for (key, value) in values { filter.setValue(value, forKey: key) }
    guard let output = filter.outputImage else { throw ToolError("Could not apply the image effect.") }
    return output.cropped(to: image.extent)
}

func effects(_ request: [String: Any]) throws -> [String: Any] {
    let input = try loadImage(string(request, "input"))
    let original = CIImage(cgImage: input)
    var image = original
    let style = request["style"] as? String ?? "none"
    switch style {
    case "none": break
    case "mono": image = try apply("CIPhotoEffectMono", image)
    case "noir": image = try apply("CIPhotoEffectNoir", image)
    case "sepia": image = try apply("CISepiaTone", image, [kCIInputIntensityKey: 1.0])
    case "comic": image = try apply("CIComicEffect", image)
    case "posterize": image = try apply("CIColorPosterize", image, ["inputLevels": 5.0])
    case "sharpen": image = try apply("CISharpenLuminance", image, [kCIInputSharpnessKey: 1.0])
    case "invert": image = try apply("CIColorInvert", image)
    default: throw ToolError("Unknown image effect.")
    }
    image = try apply("CIColorControls", image, [
        kCIInputBrightnessKey: number(request, "brightness") / 200,
        kCIInputContrastKey: 1 + number(request, "contrast") / 100,
        kCIInputSaturationKey: 1 + number(request, "saturation") / 100,
    ])
    // Preserve the original transparency even if a filter changes edge pixels.
    image = try apply("CIBlendWithAlphaMask", image, [
        kCIInputBackgroundImageKey: CIImage.empty(),
        kCIInputMaskImageKey: original,
    ])
    guard let output = ciContext.createCGImage(
        image, from: original.extent, format: .RGBA8,
        colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!
    ) else { throw ToolError("Could not render the image effect.") }
    try savePNG(output, string(request, "output"))
    return ["ok": true]
}

func qrCode(_ request: [String: Any]) throws -> [String: Any] {
    let text = try string(request, "text")
    guard let filter = CIFilter(name: "CIQRCodeGenerator") else {
        throw ToolError("QR code generation is unavailable.")
    }
    filter.setValue(Data(text.utf8), forKey: "inputMessage")
    filter.setValue(request["correction"] as? String ?? "M", forKey: "inputCorrectionLevel")
    guard let output = filter.outputImage,
          let image = ciContext.createCGImage(output, from: output.extent) else {
        throw ToolError("Could not generate a QR code. Try shorter text.")
    }
    let quiet = 4
    let modules = image.width + quiet * 2
    let scale = max(1, 1200 / modules)
    let size = modules * scale
    let context = try bitmap(size, size)
    context.setFillColor(CGColor(gray: 1, alpha: 1))
    context.fill(CGRect(x: 0, y: 0, width: size, height: size))
    context.interpolationQuality = .none
    context.draw(image, in: CGRect(
        x: quiet * scale, y: quiet * scale,
        width: image.width * scale, height: image.height * scale
    ))
    guard let result = context.makeImage() else { throw ToolError("Could not render the QR code.") }
    try savePNG(result, string(request, "output"))
    return ["ok": true]
}

func recognize(_ request: [String: Any]) throws -> [String: Any] {
    let image = try loadImage(string(request, "input"))
    // Composite transparent artwork onto white so dark text remains readable.
    let context = try bitmap(image.width, image.height)
    let rect = CGRect(x: 0, y: 0, width: image.width, height: image.height)
    context.setFillColor(CGColor(gray: 1, alpha: 1))
    context.fill(rect)
    context.draw(image, in: rect)
    guard let flattened = context.makeImage() else { throw ToolError("Could not prepare the image.") }
    let recognition = VNRecognizeTextRequest()
    recognition.recognitionLevel = .accurate
    recognition.usesLanguageCorrection = true
    recognition.automaticallyDetectsLanguage = true
    try VNImageRequestHandler(cgImage: flattened, options: [:]).perform([recognition])
    let lines = (recognition.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    return ["lines": lines]
}

func run(_ request: [String: Any]) throws -> [String: Any] {
    switch try string(request, "command") {
    case "convert":
        let image = try loadImage(string(request, "input"))
        try savePNG(image, string(request, "output"))
        return ["ok": true]
    case "pdf-info":
        let document = try pdfDocument(string(request, "input"))
        return ["pages": document.pageCount]
    case "pdf":
        let document = try pdfDocument(string(request, "input"))
        let image = try renderPDF(document, index: Int(number(request, "page")))
        try savePNG(image, string(request, "output"))
        return ["ok": true]
    case "fonts":
        let families = NSFontManager.shared.availableFontFamilies
            .filter { !$0.hasPrefix(".") }
            .sorted { $0.localizedCaseInsensitiveCompare($1) == .orderedAscending }
        return ["fonts": families]
    case "effects":
        return try effects(request)
    case "qr":
        return try qrCode(request)
    case "ocr":
        return try recognize(request)
    default:
        throw ToolError("Unknown command.")
    }
}

@main
struct Main {
    static func main() {
        do {
            guard CommandLine.arguments.count == 2 else { throw ToolError("Expected a request file.") }
            let data = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
            guard let request = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                throw ToolError("Invalid request.")
            }
            let result = try autoreleasepool { try run(request) }
            let output = try JSONSerialization.data(withJSONObject: result)
            FileHandle.standardOutput.write(output)
        } catch {
            let message = (error as? ToolError)?.description ?? error.localizedDescription
            FileHandle.standardError.write(Data((message + "\n").utf8))
            exit(1)
        }
    }
}
