// vision-analyze — Apple Vision based frame analyzer for Instagram Extractor.
//
// Protocol: one JSON object per line on stdin:
//   {"path": "/abs/photo.jpg", "text": true, "classify": true, "body": true,
//    "crop": {"path": "/abs/crop.jpg", "padding": 2.1, "quality": 0.95}}
// Output: one JSON object per line on stdout with face/pose/exposure/sharpness
// metrics, dHash fingerprints and (optionally) a written portrait crop.
//
// Everything runs locally through Apple Vision + CoreGraphics. No network access.

import Foundation
import Vision
import ImageIO
import CoreGraphics
import UniformTypeIdentifiers

// MARK: - Small helpers

func jsonLine(_ obj: [String: Any]) {
    guard let data = try? JSONSerialization.data(withJSONObject: obj, options: []) else { return }
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write("\n".data(using: .utf8)!)
}

func clamp(_ v: Double, _ lo: Double, _ hi: Double) -> Double { min(max(v, lo), hi) }
func r4(_ v: Double) -> Double { (v * 10000).rounded() / 10000 }

func loadCGImage(_ path: String) -> (CGImage, CGImagePropertyOrientation)? {
    guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return nil }
    var orientation = CGImagePropertyOrientation.up
    if let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
       let o = props[kCGImagePropertyOrientation] as? UInt32,
       let po = CGImagePropertyOrientation(rawValue: o) {
        orientation = po
    }
    return (img, orientation)
}

func grayBuffer(_ image: CGImage, width: Int, height: Int) -> [UInt8]? {
    var pixels = [UInt8](repeating: 0, count: width * height)
    let cs = CGColorSpaceCreateDeviceGray()
    let ok: Bool = pixels.withUnsafeMutableBytes { ptr -> Bool in
        guard let ctx = CGContext(data: ptr.baseAddress, width: width, height: height,
                                  bitsPerComponent: 8, bytesPerRow: width, space: cs,
                                  bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return false }
        ctx.interpolationQuality = .high
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        return true
    }
    return ok ? pixels : nil
}

struct GrayStats {
    var brightness: Double = 0
    var overexposed: Double = 0
    var underexposed: Double = 0
    var sharpness: Double = 0
    var contrast: Double = 0
}

/// Grayscale statistics on a crop. The crop is downscaled to maxEdge for speed;
/// sharpness is the variance of the Laplacian, scaled back to native pixels.
func grayStats(_ image: CGImage, maxEdge: Int = 640) -> GrayStats {
    var w = image.width
    var h = image.height
    guard w > 2, h > 2 else { return GrayStats() }
    let scale = Double(max(w, h)) > Double(maxEdge) ? Double(maxEdge) / Double(max(w, h)) : 1.0
    w = max(3, Int(Double(w) * scale))
    h = max(3, Int(Double(h) * scale))

    guard let pixels = grayBuffer(image, width: w, height: h) else { return GrayStats() }

    var sum = 0.0
    var sumSq = 0.0
    var over = 0
    var under = 0
    for v in pixels {
        let d = Double(v)
        sum += d
        sumSq += d * d
        if v >= 245 { over += 1 }
        if v <= 20 { under += 1 }
    }
    let n = Double(pixels.count)
    let mean = sum / n
    let variance = max(0, sumSq / n - mean * mean)

    var lapSum = 0.0
    var lapSq = 0.0
    var lapN = 0.0
    if w > 2 && h > 2 {
        pixels.withUnsafeBufferPointer { p in
            for y in 1..<(h - 1) {
                let row = y * w
                for x in 1..<(w - 1) {
                    let i = row + x
                    let c = Double(p[i])
                    let lap = 4 * c - Double(p[i - 1]) - Double(p[i + 1]) - Double(p[i - w]) - Double(p[i + w])
                    lapSum += lap
                    lapSq += lap * lap
                    lapN += 1
                }
            }
        }
    }
    let lapMean = lapN > 0 ? lapSum / lapN : 0
    let lapVar = lapN > 0 ? max(0, lapSq / lapN - lapMean * lapMean) : 0

    var s = GrayStats()
    s.brightness = mean
    s.overexposed = n > 0 ? Double(over) / n : 0
    s.underexposed = n > 0 ? Double(under) / n : 0
    s.contrast = variance.squareRoot()
    s.sharpness = lapVar / (scale * scale)
    return s
}

/// Mean HSV saturation (0..1) of the whole frame, used to reject archival
/// monochrome / sepia footage that is not a live reference photo.
func meanSaturation(_ image: CGImage, maxEdge: Int = 400) -> Double {
    var w = image.width
    var h = image.height
    guard w > 2, h > 2 else { return 0 }
    let scale = Double(max(w, h)) > Double(maxEdge) ? Double(maxEdge) / Double(max(w, h)) : 1.0
    w = max(2, Int(Double(w) * scale))
    h = max(2, Int(Double(h) * scale))
    var pixels = [UInt8](repeating: 0, count: w * h * 4)
    let cs = CGColorSpaceCreateDeviceRGB()
    let ok: Bool = pixels.withUnsafeMutableBytes { ptr -> Bool in
        guard let ctx = CGContext(data: ptr.baseAddress, width: w, height: h,
                                  bitsPerComponent: 8, bytesPerRow: w * 4, space: cs,
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
        ctx.interpolationQuality = .low
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
        return true
    }
    guard ok else { return 0 }
    var sum = 0.0
    var n = 0
    var i = 0
    while i + 3 < pixels.count {
        let r = Double(pixels[i]), g = Double(pixels[i + 1]), b = Double(pixels[i + 2])
        let mx = max(r, g, b), mn = min(r, g, b)
        if mx > 1 { sum += (mx - mn) / mx }
        n += 1
        i += 4
    }
    return n > 0 ? sum / Double(n) : 0
}

/// 64-bit difference hash (9x8 grayscale, horizontal gradient).
func dhash(_ image: CGImage) -> String {
    let w = 9, h = 8
    guard let px = grayBuffer(image, width: w, height: h) else { return "" }
    var bits: UInt64 = 0
    var bit = 0
    for y in 0..<h {
        for x in 0..<(w - 1) {
            if px[y * w + x] > px[y * w + x + 1] { bits |= (1 << UInt64(bit)) }
            bit += 1
        }
    }
    return String(format: "%016llx", bits)
}

func facePixelRect(_ box: CGRect, width: Int, height: Int) -> CGRect {
    let x = box.minX * Double(width)
    let y = (1.0 - box.maxY) * Double(height)
    let w = box.width * Double(width)
    let h = box.height * Double(height)
    return CGRect(x: x, y: y, width: w, height: h).integral
}

func safeCrop(_ img: CGImage, _ rect: CGRect) -> CGImage? {
    let bounds = CGRect(x: 0, y: 0, width: img.width, height: img.height)
    let r = rect.intersection(bounds)
    guard r.width > 4, r.height > 4 else { return nil }
    return img.cropping(to: r)
}

func writeJPEG(_ image: CGImage, to path: String, quality: Double) -> Bool {
    let url = URL(fileURLWithPath: path) as CFURL
    guard let dest = CGImageDestinationCreateWithURL(url, UTType.jpeg.identifier as CFString, 1, nil) else {
        return false
    }
    let props: [CFString: Any] = [kCGImageDestinationLossyCompressionQuality: quality]
    CGImageDestinationAddImage(dest, image, props as CFDictionary)
    return CGImageDestinationFinalize(dest)
}

/// Normalised (0..1, origin bottom-left) intersection of `b` with `a`, relative to `a`.
func overlapRatio(_ a: CGRect, _ b: CGRect) -> Double {
    let inter = a.intersection(b)
    if inter.isNull || inter.isEmpty { return 0 }
    let areaA = a.width * a.height
    guard areaA > 0 else { return 0 }
    return Double(inter.width * inter.height) / Double(areaA)
}

// MARK: - Landmark based estimates

/// Smile score 0..1: outer mouth corners lifted above the mouth midline.
func smileScore(_ obs: VNFaceObservation) -> (Double, Double) {
    guard let lm = obs.landmarks, let lips = lm.outerLips, lips.pointCount >= 8 else { return (0, 0) }
    let pts = lips.normalizedPoints
    let xs = pts.map { Double($0.x) }
    let ys = pts.map { Double($0.y) }
    let minX = xs.min() ?? 0, maxX = xs.max() ?? 1
    let minY = ys.min() ?? 0, maxY = ys.max() ?? 1
    let w = max(1e-6, maxX - minX)
    let h = max(1e-6, maxY - minY)
    let leftIdx = xs.firstIndex(of: minX) ?? 0
    let rightIdx = xs.firstIndex(of: maxX) ?? 0
    let cornerY = (Double(ys[leftIdx]) + Double(ys[rightIdx])) / 2.0
    let centerY = (minY + maxY) / 2.0
    let lift = (cornerY - centerY) / h
    let smile = clamp((lift + 0.05) / 0.55, 0, 1)
    return (smile, w / h)
}

func mouthOpenness(_ obs: VNFaceObservation) -> Double {
    guard let lm = obs.landmarks, let inner = lm.innerLips, inner.pointCount >= 6 else { return 0 }
    let ys = inner.normalizedPoints.map { Double($0.y) }
    guard let minY = ys.min(), let maxY = ys.max() else { return 0 }
    return clamp((maxY - minY) / Double(obs.boundingBox.height), 0, 1)
}

func poseDegrees(_ obs: VNFaceObservation) -> (Double, Double) {
    let yaw = obs.yaw.map { $0.doubleValue * 180.0 / .pi } ?? 0
    let roll = obs.roll.map { $0.doubleValue * 180.0 / .pi } ?? 0
    return (yaw, roll)
}

func landmarkCompleteness(_ obs: VNFaceObservation) -> Double {
    guard let lm = obs.landmarks else { return 0 }
    var present = 0
    if let r = lm.faceContour, r.pointCount > 2 { present += 1 }
    if let r = lm.leftEye, r.pointCount > 2 { present += 1 }
    if let r = lm.rightEye, r.pointCount > 2 { present += 1 }
    if let r = lm.nose, r.pointCount > 2 { present += 1 }
    if let r = lm.outerLips, r.pointCount > 2 { present += 1 }
    return Double(present) / 5.0
}

// MARK: - Main loop

struct CropOptions: Decodable {
    var path: String
    var padding: Double?
    var quality: Double?
}

struct Options: Decodable {
    var path: String
    var text: Bool?
    var text_level: String?
    var classify: Bool?
    var body: Bool?
    var crop: CropOptions?
}

let decoder = JSONDecoder()
while let line = readLine(strippingNewline: true) {
    let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.isEmpty { continue }
    guard let data = trimmed.data(using: .utf8),
          let opts = try? decoder.decode(Options.self, from: data) else {
        jsonLine(["ok": false, "error": "bad input"])
        continue
    }
    let started = Date()
    guard let (cg, orientation) = loadCGImage(opts.path) else {
        jsonLine(["ok": false, "path": opts.path, "error": "cannot load image"])
        continue
    }

    let handler = VNImageRequestHandler(cgImage: cg, orientation: orientation, options: [:])

    let faceReq = VNDetectFaceRectanglesRequest()
    let qualityReq = VNDetectFaceCaptureQualityRequest()
    let landmarkReq = VNDetectFaceLandmarksRequest()
    var requests: [VNRequest] = [faceReq, qualityReq, landmarkReq]

    let textReq = VNRecognizeTextRequest()
    textReq.recognitionLevel = (opts.text_level == "accurate") ? .accurate : .fast
    textReq.usesLanguageCorrection = false
    textReq.recognitionLanguages = ["ru-RU", "en-US"]
    if opts.text == true { requests.append(textReq) }

    let classifyReq = VNClassifyImageRequest()
    if opts.classify == true { requests.append(classifyReq) }

    let bodyReq = VNDetectHumanBodyPoseRequest()
    if opts.body == true { requests.append(bodyReq) }

    do {
        try handler.perform(requests)
    } catch {
        jsonLine(["ok": false, "path": opts.path, "error": "vision: \(error.localizedDescription)"])
        continue
    }

    let rects = (faceReq.results ?? []).sorted { a, b in
        (a.boundingBox.width * a.boundingBox.height) > (b.boundingBox.width * b.boundingBox.height)
    }
    let qualities = qualityReq.results ?? []
    let landmarks = landmarkReq.results ?? []

    func nearest(_ box: CGRect, in obs: [VNFaceObservation]) -> VNFaceObservation? {
        let cx = box.midX, cy = box.midY
        var best: VNFaceObservation? = nil
        var bestD = Double.greatestFiniteMagnitude
        for o in obs {
            let dx = Double(o.boundingBox.midX - cx)
            let dy = Double(o.boundingBox.midY - cy)
            let d = dx * dx + dy * dy
            if d < bestD { bestD = d; best = o }
        }
        return bestD < 0.02 ? best : nil
    }

    var faces: [[String: Any]] = []
    for (idx, face) in rects.prefix(4).enumerated() {
        let box = face.boundingBox
        var info: [String: Any] = [:]
        info["index"] = idx
        info["box"] = ["x": r4(Double(box.minX)), "y": r4(Double(box.minY)),
                       "w": r4(Double(box.width)), "h": r4(Double(box.height))]
        info["area_ratio"] = r4(Double(box.width * box.height))

        let q = nearest(box, in: qualities)?.faceCaptureQuality ?? 0
        info["capture_quality"] = r4(Double(q))

        let lmObs = nearest(box, in: landmarks) ?? face
        let (yaw, roll) = poseDegrees(face)
        info["yaw_deg"] = r4(yaw)
        info["roll_deg"] = r4(roll)
        info["landmark_completeness"] = r4(landmarkCompleteness(lmObs))
        let (smile, aspect) = smileScore(lmObs)
        info["smile"] = r4(smile)
        info["mouth_aspect"] = r4(aspect)
        info["mouth_open"] = r4(mouthOpenness(lmObs))

        let cropRect = facePixelRect(box, width: cg.width, height: cg.height)
        if let crop = safeCrop(cg, cropRect) {
            let st = grayStats(crop)
            info["face_brightness"] = r4(st.brightness)
            info["face_overexposed"] = r4(st.overexposed)
            info["face_underexposed"] = r4(st.underexposed)
            info["face_sharpness"] = r4(st.sharpness)
            info["face_contrast"] = r4(st.contrast)
            info["face_dhash"] = dhash(crop)
        }
        faces.append(info)
    }

    var result: [String: Any] = [:]
    result["ok"] = true
    result["path"] = opts.path
    result["width"] = cg.width
    result["height"] = cg.height
    result["face_count"] = rects.count
    result["faces"] = faces
    result["dhash"] = dhash(cg)

    let gs = grayStats(cg, maxEdge: 800)
    result["brightness"] = r4(gs.brightness)
    result["overexposed"] = r4(gs.overexposed)
    result["underexposed"] = r4(gs.underexposed)
    result["sharpness"] = r4(gs.sharpness)
    result["saturation"] = r4(meanSaturation(cg))

    if opts.text == true {
        var boxes: [[Double]] = []
        var strings: [String] = []
        var maxOverlap = 0.0
        for obs in (textReq.results ?? []) {
            let b = obs.boundingBox
            boxes.append([r4(Double(b.minX)), r4(Double(b.minY)), r4(Double(b.width)), r4(Double(b.height))])
            if let s = obs.topCandidates(1).first?.string { strings.append(s) }
            for face in rects {
                var fb = face.boundingBox
                fb = fb.insetBy(dx: -fb.width * 0.08, dy: -fb.height * 0.08)
                maxOverlap = max(maxOverlap, overlapRatio(fb, b))
            }
        }
        result["text_boxes"] = boxes.count
        result["text_boxes_xywh"] = boxes
        result["text_face_overlap"] = r4(min(1.0, maxOverlap))
        result["text"] = Array(strings.prefix(20))
    }

    if opts.classify == true {
        var labels: [[Any]] = []
        for obs in (classifyReq.results ?? []).prefix(8) {
            labels.append([obs.identifier, r4(Double(obs.confidence))])
        }
        result["labels"] = labels
    }

    if opts.body == true, let body = bodyReq.results?.first, let points = try? body.recognizedPoints(.all) {
        let names: [(String, VNHumanBodyPoseObservation.JointName)] = [
            ("neck", .neck), ("left_shoulder", .leftShoulder), ("right_shoulder", .rightShoulder),
            ("left_elbow", .leftElbow), ("right_elbow", .rightElbow),
            ("left_wrist", .leftWrist), ("right_wrist", .rightWrist),
            ("left_hip", .leftHip), ("right_hip", .rightHip),
            ("left_knee", .leftKnee), ("right_knee", .rightKnee),
            ("left_ankle", .leftAnkle), ("right_ankle", .rightAnkle)
        ]
        var visible: [String: Double] = [:]
        for (name, joint) in names {
            if let p = points[joint], p.confidence > 0.25 {
                visible[name] = r4(Double(p.confidence))
            }
        }
        result["body_visible"] = visible
    }

    // Optional portrait crop, aspect ratio preserved (plain crop, no resize/filters).
    if let cropOpts = opts.crop, let best = faces.first, let boxDict = best["box"] as? [String: Double],
       let bx = boxDict["x"], let by = boxDict["y"], let bw = boxDict["w"], let bh = boxDict["h"] {
        let pad = cropOpts.padding ?? 2.1
        let cx = bx + bw / 2
        let cy = by + bh / 2
        var cw = bw * pad
        var ch = bh * pad
        // Keep the crop inside the frame; fall back to the largest allowed crop.
        cw = min(cw, 1.0)
        ch = min(ch, 1.0)
        var x = cx - cw / 2
        var y = cy - ch / 2
        x = clamp(x, 0, 1 - cw)
        y = clamp(y, 0, 1 - ch)
        let rect = CGRect(x: x * Double(cg.width), y: (1 - y - ch) * Double(cg.height),
                          width: cw * Double(cg.width), height: ch * Double(cg.height)).integral
        if let cropped = safeCrop(cg, rect),
           writeJPEG(cropped, to: cropOpts.path, quality: cropOpts.quality ?? 0.95) {
            result["crop"] = ["path": cropOpts.path, "width": cropped.width, "height": cropped.height]
        }
    }

    result["elapsed_ms"] = Int(Date().timeIntervalSince(started) * 1000)
    jsonLine(result)
}
