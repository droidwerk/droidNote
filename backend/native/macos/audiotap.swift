// droidnote-audiotap: ponte entre o backend Python e o Core Audio.
//
//   list                          dispositivos e permissão do microfone (JSON)
//   mic-users                     processos usando áudio (JSON)
//   mic    --rate HZ [--device UID]   (sem --device, ou se ele sumiu: entrada padrão)
//   system --rate HZ [--device UID]   (sem --device: todo o áudio do sistema)
//
// Captura: PCM float32 mono no stdout; eventos em JSON, um por linha, no stderr.
// Sai quando o stdin fecha (o pai morreu) ou quando o dispositivo muda; o pai reconecta.

import AVFoundation
import CoreAudio
import Foundation

let systemObject = AudioObjectID(kAudioObjectSystemObject)

func address(_ selector: AudioObjectPropertySelector,
             _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: selector, mScope: scope, mElement: kAudioObjectPropertyElementMain)
}

func value<T>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, _ initial: T,
              _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> T {
    var result = initial
    var size = UInt32(MemoryLayout<T>.size)
    var where_ = address(selector, scope)
    let status = withUnsafeMutableBytes(of: &result) {
        AudioObjectGetPropertyData(object, &where_, 0, nil, &size, $0.baseAddress!)
    }
    return status == noErr ? result : initial
}

func string(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector) -> String {
    value(object, selector, nil as Unmanaged<CFString>?)?.takeRetainedValue() as String? ?? ""
}

func objects(_ selector: AudioObjectPropertySelector) -> [AudioObjectID] {
    var where_ = address(selector)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(systemObject, &where_, 0, nil, &size) == noErr, size > 0 else { return [] }
    var ids = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(systemObject, &where_, 0, nil, &size, &ids) == noErr else { return [] }
    return ids
}

func hasStreams(_ device: AudioObjectID, _ scope: AudioObjectPropertyScope) -> Bool {
    var where_ = address(kAudioDevicePropertyStreams, scope)
    var size: UInt32 = 0
    return AudioObjectGetPropertyDataSize(device, &where_, 0, nil, &size) == noErr && size > 0
}

func printJSON(_ object: Any, to handle: FileHandle = .standardOutput) {
    guard var data = try? JSONSerialization.data(withJSONObject: object) else { return }
    data.append(0x0A)
    handle.write(data)
}

func event(_ name: String, _ detail: String = "") {
    printJSON(["event": name, "detail": detail], to: .standardError)
}

func fail(_ message: String, code: Int32 = 1) -> Never {
    event("error", message)
    exit(code)
}

func check(_ status: OSStatus, _ what: String) {
    if status != noErr { fail("\(what) falhou (OSStatus \(status))") }
}

func micPermission() -> String {
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized: return "authorized"
    case .denied: return "denied"
    case .restricted: return "restricted"
    default: return "undetermined"
    }
}

func listDevices() {
    func devices(_ scope: AudioObjectPropertyScope, _ defaultSelector: AudioObjectPropertySelector) -> [[String: Any]] {
        let fallback = value(systemObject, defaultSelector, AudioObjectID(0))
        return objects(kAudioHardwarePropertyDevices).filter { hasStreams($0, scope) }.compactMap { id in
            let uid = string(id, kAudioDevicePropertyDeviceUID)
            if uid.isEmpty || uid.hasPrefix("app.droidnote.") { return nil }
            return ["id": uid, "name": string(id, kAudioObjectPropertyName), "default": id == fallback]
        }
    }
    printJSON([
        "microphones": devices(kAudioObjectPropertyScopeInput, kAudioHardwarePropertyDefaultInputDevice),
        "outputs": devices(kAudioObjectPropertyScopeOutput, kAudioHardwarePropertyDefaultOutputDevice),
        "mic_permission": micPermission(),
    ])
}

func processes() -> [(pid: pid_t, bundle: String, input: Bool, output: Bool)] {
    objects(kAudioHardwarePropertyProcessObjectList).map { id in
        (value(id, kAudioProcessPropertyPID, pid_t(-1)),
         string(id, kAudioProcessPropertyBundleID),
         value(id, kAudioProcessPropertyIsRunningInput, UInt32(0)) != 0,
         value(id, kAudioProcessPropertyIsRunningOutput, UInt32(0)) != 0)
    }
}

func device(uid: String) -> AudioObjectID? {
    objects(kAudioHardwarePropertyDevices).first { string($0, kAudioDevicePropertyDeviceUID) == uid }
}

// Estado usado só na fila de captura.
final class Pipe16 {
    let input: AVAudioFormat
    let output: AVAudioFormat
    let converter: AVAudioConverter
    var lastSound = Date()
    var heard = false

    init(inputRate: Double, outputRate: Double) {
        guard inputRate > 0, outputRate > 0,
              let input = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: inputRate, channels: 1, interleaved: false),
              let output = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: outputRate, channels: 1, interleaved: false),
              let converter = AVAudioConverter(from: input, to: output)
        else { fail("formato de áudio não suportado (\(inputRate) Hz)") }
        self.input = input
        self.output = output
        self.converter = converter
    }

    // Mistura todos os canais em mono, reamostra e escreve no stdout.
    func push(_ list: UnsafePointer<AudioBufferList>) {
        let buffers = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: list))
        var mono: [Float] = []
        var channels = 0
        for buffer in buffers {
            let count = Int(buffer.mNumberChannels)
            guard count > 0, let data = buffer.mData?.assumingMemoryBound(to: Float.self) else { continue }
            let frames = Int(buffer.mDataByteSize) / MemoryLayout<Float>.size / count
            if mono.isEmpty { mono = [Float](repeating: 0, count: frames) }
            for frame in 0..<min(frames, mono.count) {
                for channel in 0..<count { mono[frame] += data[frame * count + channel] }
            }
            channels += count
        }
        guard channels > 0, !mono.isEmpty else { return }
        if channels > 1 { for i in mono.indices { mono[i] /= Float(channels) } }
        if mono.contains(where: { $0 != 0 }) {
            lastSound = Date()
            heard = true
        }
        guard let source = AVAudioPCMBuffer(pcmFormat: input, frameCapacity: AVAudioFrameCount(mono.count)),
              let target = AVAudioPCMBuffer(
                pcmFormat: output,
                frameCapacity: AVAudioFrameCount(Double(mono.count) * output.sampleRate / input.sampleRate) + 32)
        else { return }
        source.frameLength = AVAudioFrameCount(mono.count)
        mono.withUnsafeBufferPointer { source.floatChannelData![0].update(from: $0.baseAddress!, count: $0.count) }
        var given = false
        var error: NSError?
        converter.convert(to: target, error: &error) { _, status in
            if given {
                status.pointee = .noDataNow
                return nil
            }
            given = true
            status.pointee = .haveData
            return source
        }
        if let error { fail("conversão de áudio: \(error.localizedDescription)") }
        var pointer = UnsafeRawPointer(target.floatChannelData![0])
        var left = Int(target.frameLength) * MemoryLayout<Float>.size
        while left > 0 {
            let written = write(STDOUT_FILENO, pointer, left)
            if written <= 0 { exit(0) } // pai fechou o pipe
            pointer += written
            left -= written
        }
    }
}

var tapID = AudioObjectID(kAudioObjectUnknown)
var aggregateID = AudioObjectID(kAudioObjectUnknown)

// Tap e aggregate são privados e somem junto com o processo; destruir é só cortesia.
func cleanup() {
    if aggregateID != kAudioObjectUnknown { AudioHardwareDestroyAggregateDevice(aggregateID) }
    if tapID != kAudioObjectUnknown { AudioHardwareDestroyProcessTap(tapID) }
}

func restartWhenChanged(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector) {
    var where_ = address(selector)
    let before = value(object, selector, UInt64(0))
    AudioObjectAddPropertyListenerBlock(object, &where_, .main) { _, _ in
        if value(object, selector, UInt64(0)) != before {
            event("changed")
            cleanup()
            exit(3)
        }
    }
}

func run(_ device: AudioObjectID, _ pipe: Pipe16) {
    let queue = DispatchQueue(label: "app.droidnote.audiotap", qos: .userInitiated)
    var proc: AudioDeviceIOProcID?
    check(AudioDeviceCreateIOProcIDWithBlock(&proc, device, queue) { _, input, _, _, _ in pipe.push(input) },
          "AudioDeviceCreateIOProcID")
    check(AudioDeviceStart(device, proc), "AudioDeviceStart")
}

func captureMic(uid: String?, rate: Double) {
    if micPermission() == "undetermined" {
        event("waiting")
        let done = DispatchSemaphore(value: 0)
        AVCaptureDevice.requestAccess(for: .audio) { _ in done.signal() }
        done.wait()
    }
    if micPermission() != "authorized" {
        event("denied")
        exit(2)
    }
    var id = uid.flatMap(device(uid:)) ?? AudioObjectID(kAudioObjectUnknown)
    if id == kAudioObjectUnknown {
        if uid != nil { event("fallback") }
        id = value(systemObject, kAudioHardwarePropertyDefaultInputDevice, AudioObjectID(0))
        if id == kAudioObjectUnknown { fail("nenhum microfone") }
        restartWhenChanged(systemObject, kAudioHardwarePropertyDefaultInputDevice)
    }
    let format = value(id, kAudioDevicePropertyStreamFormat, AudioStreamBasicDescription(), kAudioObjectPropertyScopeInput)
    if format.mFormatID != kAudioFormatLinearPCM || format.mFormatFlags & kAudioFormatFlagIsFloat == 0 {
        fail("microfone sem formato float")
    }
    restartWhenChanged(id, kAudioDevicePropertyNominalSampleRate)
    restartWhenChanged(id, kAudioDevicePropertyDeviceIsAlive)
    run(id, Pipe16(inputRate: format.mSampleRate, outputRate: rate))
}

func captureSystem(uid requested: String?, rate: Double) -> Pipe16 {
    // Saída escolhida que sumiu: grava o sistema inteiro em vez de parar.
    let uid = requested.flatMap { device(uid: $0) == nil ? nil : $0 }
    let description = uid.map { CATapDescription(excludingProcesses: [], deviceUID: $0, stream: 0) }
        ?? CATapDescription(monoGlobalTapButExcludeProcesses: [])
    description.name = "DroidNote"
    description.isPrivate = true
    check(AudioHardwareCreateProcessTap(description, &tapID), "AudioHardwareCreateProcessTap")
    let aggregate: [String: Any] = [
        kAudioAggregateDeviceNameKey: "DroidNote",
        kAudioAggregateDeviceUIDKey: "app.droidnote.tap.\(UUID().uuidString)",
        kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceTapAutoStartKey: true,
        kAudioAggregateDeviceTapListKey: [[
            kAudioSubTapUIDKey: description.uuid.uuidString,
            kAudioSubTapDriftCompensationKey: true,
        ]],
    ]
    check(AudioHardwareCreateAggregateDevice(aggregate as CFDictionary, &aggregateID), "AudioHardwareCreateAggregateDevice")
    let format = value(tapID, kAudioTapPropertyFormat, AudioStreamBasicDescription())
    restartWhenChanged(systemObject, kAudioHardwarePropertyDefaultOutputDevice)
    // AirPods em chamada mudam a taxa sem trocar de dispositivo; o tap acompanha a saída.
    let output = uid.flatMap(device(uid:)) ?? value(systemObject, kAudioHardwarePropertyDefaultOutputDevice, AudioObjectID(0))
    restartWhenChanged(output, kAudioDevicePropertyNominalSampleRate)
    let pipe = Pipe16(inputRate: format.mSampleRate, outputRate: rate)
    run(aggregateID, pipe)
    return pipe
}

// Sem permissão o macOS não dá erro: o tap só entrega zeros. Zeros enquanto outro
// processo está tocando algo é o único sinal disponível.
// ponytail: um app tocando silêncio digital por 8 s também dispara o aviso.
var silenceTimer: DispatchSourceTimer? // global: local, o -O liberava o timer

func watchSilence(_ pipe: Pipe16) {
    let timer = DispatchSource.makeTimerSource(queue: .main)
    var warned = false
    var playingSince: Date?
    timer.schedule(deadline: .now() + 1, repeating: 1)
    timer.setEventHandler {
        let playing = processes().contains { $0.output && $0.pid != getpid() }
        playingSince = playing ? (playingSince ?? Date()) : nil
        if !warned, !pipe.heard, let since = playingSince, Date().timeIntervalSince(since) > 8 {
            warned = true
            event("silent")
        }
    }
    timer.resume()
    silenceTimer = timer
}

let arguments = Array(CommandLine.arguments.dropFirst())

func option(_ name: String) -> String? {
    guard let index = arguments.firstIndex(of: name), index + 1 < arguments.count else { return nil }
    return arguments[index + 1]
}

switch arguments.first {
case "list":
    listDevices()
case "mic-users":
    printJSON(processes().map { ["pid": Int($0.pid), "bundle": $0.bundle, "input": $0.input, "output": $0.output] })
case "mic", "system":
    guard let rate = option("--rate").flatMap(Double.init), rate >= 8000 else { fail("--rate inválido", code: 64) }
    signal(SIGPIPE, SIG_IGN)
    Thread.detachNewThread {
        var byte: UInt8 = 0
        while read(STDIN_FILENO, &byte, 1) > 0 {}
        cleanup()
        exit(0)
    }
    if arguments.first == "mic" {
        // Fora da thread principal: o pedido de permissão espera o usuário.
        DispatchQueue.global().async { captureMic(uid: option("--device"), rate: rate) }
    } else {
        watchSilence(captureSystem(uid: option("--device"), rate: rate))
    }
    dispatchMain()
default:
    fail("uso: list | mic-users | mic --rate HZ [--device UID] | system --rate HZ [--device UID]", code: 64)
}
