// Renders the workflow and result icons from SF Symbols: swift icons.swift <workflow dir>
import AppKit

func color(_ hex: UInt32) -> NSColor {
    NSColor(srgbRed: CGFloat(hex >> 16 & 0xff) / 255, green: CGFloat(hex >> 8 & 0xff) / 255, blue: CGFloat(hex & 0xff) / 255, alpha: 1)
}

func render(_ symbol: String, _ top: UInt32, _ bottom: UInt32, size: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let s = CGFloat(size), tile = NSRect(x: s * 0.09, y: s * 0.09, width: s * 0.82, height: s * 0.82)
    let shape = NSBezierPath(roundedRect: tile, xRadius: tile.width * 0.225, yRadius: tile.width * 0.225)
    let shadow = NSShadow()
    shadow.shadowColor = NSColor.black.withAlphaComponent(0.25)
    shadow.shadowBlurRadius = s * 0.025
    shadow.shadowOffset = NSSize(width: 0, height: -s * 0.01)
    shadow.set()
    color(bottom).setFill()
    shape.fill()
    NSShadow().set()
    NSGradient(starting: color(top), ending: color(bottom))!.draw(in: shape, angle: -90)
    let config = NSImage.SymbolConfiguration(pointSize: s * 0.36, weight: .semibold).applying(.init(paletteColors: [.white]))
    let image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil)!.withSymbolConfiguration(config)!
    image.draw(in: NSRect(x: (s - image.size.width) / 2, y: (s - image.size.height) / 2, width: image.size.width, height: image.size.height))
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}


let workflow = URL(fileURLWithPath: CommandLine.arguments[1])
let pink: (UInt32, UInt32) = (0xFF6B8B, 0xE0245E), grey: (UInt32, UInt32) = (0x9A9AA0, 0x5E5E63)
let violet: (UInt32, UInt32) = (0xB57BFF, 0x7B3FE4), orange: (UInt32, UInt32) = (0xFFB340, 0xF07800)
let icons: [String: (String, (UInt32, UInt32))] = [
    "nowplaying": ("music.note", pink), "play": ("play.fill", pink), "pause": ("pause.fill", pink),
    "next": ("forward.fill", pink), "previous": ("backward.fill", pink), "stop": ("stop.fill", grey),
    "volume": ("speaker.wave.2.fill", pink), "mute": ("speaker.slash.fill", grey), "seek": ("goforward", pink),
    "shuffle": ("shuffle", grey), "shuffle-on": ("shuffle", pink), "repeat": ("repeat", grey), "repeat-on": ("repeat", pink),
    "autoplay": ("infinity", grey), "autoplay-on": ("infinity", pink),
    "library": ("plus", pink), "library-on": ("checkmark", grey), "favorite": ("heart.fill", pink), "favorite-on": ("heart.fill", grey),
    "queue": ("list.bullet", violet), "lyrics": ("quote.bubble.fill", violet), "lyric": ("text.quote", grey),
    "lyric-now": ("waveform", pink), "note": ("music.note", grey), "trash": ("trash.fill", (0xFF6B6B, 0xD70015)),
    "key": ("key.fill", orange), "power": ("power", grey), "warning": ("exclamationmark.triangle.fill", orange),
]
try FileManager.default.createDirectory(at: workflow.appendingPathComponent("icons"), withIntermediateDirectories: true)
for (name, (symbol, colours)) in icons {
    try render(symbol, colours.0, colours.1, size: 256).write(to: workflow.appendingPathComponent("icons/\(name).png"))
}
try render("music.note", pink.0, pink.1, size: 512).write(to: workflow.appendingPathComponent("icon.png"))
