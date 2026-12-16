#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

#include "eda_api.hpp"
#include "eda_cli.hpp"
#include "json.hpp"

namespace {

using json = nlohmann::json;
namespace fs = std::filesystem;

struct Arguments {
    std::string cli = eda_fixer::default_eda_cli();
    std::string session;
    std::string project_id;
    std::string schematic;
    std::string page;
    std::string issue_file;
    std::string output;
    std::string pcb_name;
};

void usage() {
    std::cout
        << "Usage:\n"
        << "  visual-capture --session ID --project-id ID \\\n"
        << "                 --schematic NAME --page NAME \\\n"
        << "                 --issue-file FILE --output FILE \\\n"
        << "                 [--pcb-name NAME] [--cli PATH]\n";
}

bool read_argument(int argc, char** argv, int& index,
                   std::string& destination) {
    if (index + 1 >= argc) {
        return false;
    }
    destination = argv[++index];
    return true;
}

int fail(const std::string& message) {
    std::cerr << message << '\n';
    return 1;
}

json read_json_file(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open issue file: " + path);
    }
    json document;
    input >> document;
    return document;
}

int base64_value(char ch) {
    if (ch >= 'A' && ch <= 'Z') return ch - 'A';
    if (ch >= 'a' && ch <= 'z') return ch - 'a' + 26;
    if (ch >= '0' && ch <= '9') return ch - '0' + 52;
    if (ch == '+') return 62;
    if (ch == '/') return 63;
    return -1;
}

bool decode_base64(const std::string& input, std::string& output) {
    output.clear();
    output.reserve(input.size() * 3 / 4);
    int value = 0;
    int bits = -8;
    for (char raw : input) {
        const unsigned char ch = static_cast<unsigned char>(raw);
        if (ch == '=') {
            break;
        }
        if (ch == '\r' || ch == '\n' || ch == ' ' || ch == '\t') {
            continue;
        }
        const int digit = base64_value(static_cast<char>(ch));
        if (digit < 0) {
            return false;
        }
        value = (value << 6) | digit;
        bits += 6;
        if (bits >= 0) {
            output.push_back(
                static_cast<char>((value >> bits) & 0xFF));
            bits -= 8;
        }
    }
    return true;
}

bool write_image(
    const fs::path& path,
    const std::string& bytes,
    std::string& error) {
    if (bytes.size() < 8) {
        error = "captured image is empty";
        return false;
    }
    const bool png =
        static_cast<unsigned char>(bytes[0]) == 0x89 &&
        bytes[1] == 'P' && bytes[2] == 'N' && bytes[3] == 'G';
    const bool jpeg =
        static_cast<unsigned char>(bytes[0]) == 0xFF &&
        static_cast<unsigned char>(bytes[1]) == 0xD8;
    if (!png && !jpeg) {
        error = "captured image is not PNG or JPEG";
        return false;
    }
    std::error_code directory_error;
    if (path.has_parent_path()) {
        fs::create_directories(
            path.parent_path(), directory_error);
        if (directory_error) {
            error = "cannot create image directory: " +
                    directory_error.message();
            return false;
        }
    }
    std::ofstream output(
        path, std::ios::binary | std::ios::trunc);
    if (!output) {
        error = "cannot open image output: " + path.string();
        return false;
    }
    output.write(
        bytes.data(), static_cast<std::streamsize>(bytes.size()));
    output.flush();
    if (!output) {
        error = "failed while writing image: " + path.string();
        return false;
    }
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    Arguments args;

    for (int i = 1; i < argc; ++i) {
        const std::string option = argv[i];
        if (option == "--help") {
            usage();
            return 0;
        }
        bool parsed = true;
        if (option == "--cli") {
            parsed = read_argument(argc, argv, i, args.cli);
        } else if (option == "--session") {
            parsed = read_argument(argc, argv, i, args.session);
        } else if (option == "--project-id") {
            parsed = read_argument(argc, argv, i, args.project_id);
        } else if (option == "--schematic") {
            parsed = read_argument(argc, argv, i, args.schematic);
        } else if (option == "--page") {
            parsed = read_argument(argc, argv, i, args.page);
        } else if (option == "--issue-file") {
            parsed = read_argument(argc, argv, i, args.issue_file);
        } else if (option == "--output") {
            parsed = read_argument(argc, argv, i, args.output);
        } else if (option == "--pcb-name") {
            parsed = read_argument(argc, argv, i, args.pcb_name);
        } else {
            return fail("Unknown option: " + option);
        }
        if (!parsed) {
            return fail("Missing value for " + option);
        }
    }

    if (args.session.empty() || args.project_id.empty() ||
        args.schematic.empty() || args.page.empty() ||
        args.issue_file.empty() || args.output.empty()) {
        usage();
        return 2;
    }

    try {
        const json issue = read_json_file(args.issue_file);
        if (!issue.is_object()) {
            return fail("Issue file must contain a JSON object");
        }
        const json identity = {
            {"projectId", args.project_id},
            {"schematicName", args.schematic},
            {"pageName", args.page},
        };
        const json evidence =
            issue.contains("evidence") &&
                    issue["evidence"].is_object()
                ? issue["evidence"]
                : json::object();
        const auto text_value =
            [](const json& object, const char* key) {
                return object.is_object() &&
                               object.contains(key) &&
                               object[key].is_string()
                           ? object[key].get<std::string>()
                           : std::string{};
            };
        std::string designator =
            text_value(issue, "designator");
        for (const char* key :
             {"designator", "padDesignator", "consumer",
              "component"}) {
            if (designator.empty()) {
                designator = text_value(evidence, key);
            }
        }
        std::string pin_number;
        for (const char* key :
             {"pinNumber", "padNumber", "consumerPin"}) {
            if (pin_number.empty()) {
                pin_number = text_value(evidence, key);
            }
        }
        std::string target_label;
        if (!designator.empty()) {
            target_label = designator;
            if (!pin_number.empty()) {
                target_label += "." + pin_number;
            }
        }
        if (target_label.empty() &&
            evidence.contains("pullNetworks") &&
            evidence["pullNetworks"].is_array()) {
            std::string names;
            for (const json& network : evidence["pullNetworks"]) {
                const std::string name =
                    text_value(network, "designator");
                if (name.empty()) {
                    continue;
                }
                if (!names.empty()) {
                    names += "/";
                }
                names += name;
            }
            target_label = names;
        }
        if (target_label.empty()) {
            target_label = text_value(issue, "code");
        }
        if (target_label == "HIGH_LOW_VOLTAGE_CLEARANCE" &&
            evidence.contains("highVoltageObject") &&
            evidence.contains("lowVoltageObject")) {
            const json& high =
                evidence["highVoltageObject"];
            const json& low =
                evidence["lowVoltageObject"];
            const std::string high_net =
                text_value(high, "net");
            const std::string low_net =
                text_value(low, "net");
            target_label = "强电 " +
                (high_net.empty() ? "HIGH" : high_net) +
                " / 弱电 " +
                (low_net.empty() ? "LOW" : low_net);
        }
        if (target_label == "VIA_CLEARANCE_CONFLICT" &&
            evidence.contains("viaA") &&
            evidence.contains("viaB")) {
            const json& via_a = evidence["viaA"];
            const json& via_b = evidence["viaB"];
            const std::string net_a =
                text_value(via_a, "net");
            const std::string net_b =
                text_value(via_b, "net");
            target_label = "过孔 A " +
                (net_a.empty() ? "-" : net_a) +
                " / 过孔 B " +
                (net_b.empty() ? "-" : net_b);
        }
        if (target_label.empty() && issue.contains("primitiveIds") &&
            issue["primitiveIds"].is_array() &&
            !issue["primitiveIds"].empty() &&
            issue["primitiveIds"][0].is_string()) {
            target_label = "TARGET " +
                           issue["primitiveIds"][0].get<std::string>();
        }
        if (target_label.empty()) {
            target_label = "TARGET";
        }
        const json request = {
            {"identity", identity},
            {"issue", issue},
            {"pcbName", args.pcb_name},
            {"targetLabel", target_label},
        };
        const std::string code =
            "const request = " + request.dump() + "; "
            "const identity = request.identity; "
            "const issue = request.issue; "
            "const evidence = issue.evidence || {}; "
            "const finiteNumber = value => "
            "  typeof value === 'number' && Number.isFinite(value); "
            "const objectBounds = object => { "
            "  if (!object || typeof object !== 'object') return null; "
            "  const raw = object.boundsMil; "
            "  if (raw && finiteNumber(raw.minX) && "
            "      finiteNumber(raw.minY) && finiteNumber(raw.maxX) && "
            "      finiteNumber(raw.maxY)) { "
            "    return {minX: raw.minX, minY: raw.minY, "
            "      maxX: raw.maxX, maxY: raw.maxY}; "
            "  } "
            "  const x = Number(object.xMil ?? object.x); "
            "  const y = Number(object.yMil ?? object.y); "
            "  if (!Number.isFinite(x) || !Number.isFinite(y)) return null; "
            "  const kind = String(object.kind || '').toUpperCase(); "
            "  const diameter = Number(object.diameterMil || 0); "
            "  const width = Math.max(0, Number("
            "    object.widthMil || diameter || 0)); "
            "  const height = Math.max(0, Number("
            "    object.heightMil || diameter || width || 0)); "
            "  if (kind === 'TRACK' || kind === 'ARC') { "
            "    const x2 = Number(object.x2Mil ?? object.endXMil); "
            "    const y2 = Number(object.y2Mil ?? object.endYMil); "
            "    if (!Number.isFinite(x2) || !Number.isFinite(y2)) "
            "      return null; "
            "    const radius = Math.max(width, height) / 2; "
            "    return {minX: Math.min(x, x2) - radius, "
            "      minY: Math.min(y, y2) - radius, "
            "      maxX: Math.max(x, x2) + radius, "
            "      maxY: Math.max(y, y2) + radius}; "
            "  } "
            "  const radius = kind === 'PAD' "
            "    ? Math.max(width, height) / 2 : width / 2; "
            "  if (!(radius > 0)) return null; "
            "  return {minX: x - radius, minY: y - radius, "
            "    maxX: x + radius, maxY: y + radius}; "
            "}; "
            "const drawSafetyEvidence = "
            "  (context2d, width, height, overlay) => { "
            "  const viewport = overlay && overlay.viewport; "
            "  if (!viewport) return; "
            "  const left = Math.min(viewport.left, viewport.right); "
            "  const right = Math.max(viewport.left, viewport.right); "
            "  const lowY = Math.min(viewport.top, viewport.bottom); "
            "  const highY = Math.max(viewport.top, viewport.bottom); "
            "  if (!(right > left) || !(highY > lowY)) return; "
            "  const sourceWidth = right - left; "
            "  const sourceHeight = highY - lowY; "
            "  const scale = Math.min("
            "    width / sourceWidth, height / sourceHeight); "
            "  const offsetX = (width - sourceWidth * scale) / 2; "
            "  const offsetY = (height - sourceHeight * scale) / 2; "
            "  const mapPoint = point => ({ "
            "    x: offsetX + (point.x - left) * scale, "
            "    y: offsetY + (highY - point.y) * scale "
            "  }); "
            "  const fontSize = Math.max(18, Math.floor(width / 38)); "
            "  const lineWidth = Math.max(4, Math.floor(width / 260)); "
            "  const objects = Array.isArray(overlay.objects) "
            "    ? overlay.objects : []; "
            "  const centers = []; "
            "  for (const object of objects) { "
            "    const bounds = object.bounds; "
            "    if (!bounds) continue; "
            "    const topLeft = mapPoint({ "
            "      x: bounds.minX, y: bounds.maxY}); "
            "    const bottomRight = mapPoint({ "
            "      x: bounds.maxX, y: bounds.minY}); "
            "    const x = Math.min(topLeft.x, bottomRight.x); "
            "    const y = Math.min(topLeft.y, bottomRight.y); "
            "    const boxWidth = Math.max(8, Math.abs("
            "      bottomRight.x - topLeft.x)); "
            "    const boxHeight = Math.max(8, Math.abs("
            "      bottomRight.y - topLeft.y)); "
            "    context2d.save(); "
            "    context2d.fillStyle = object.fill || 'rgba(0,0,0,.12)'; "
            "    context2d.strokeStyle = object.color || '#ff1744'; "
            "    context2d.lineWidth = lineWidth; "
            "    context2d.fillRect(x, y, boxWidth, boxHeight); "
            "    context2d.strokeRect(x, y, boxWidth, boxHeight); "
            "    context2d.restore(); "
            "    centers.push({ "
            "      x: x + boxWidth / 2, y: y + boxHeight / 2, "
            "      color: object.color || '#ff1744', label: object.label || '' "
            "    }); "
            "    const text = String(object.label || ''); "
            "    if (text) { "
            "      context2d.font = `bold ${fontSize}px sans-serif`; "
            "      const metrics = context2d.measureText(text); "
            "      const labelX = Math.max(8, Math.min("
            "        width - metrics.width - 24, x)); "
            "      const labelY = Math.max(8, y - fontSize - 14); "
            "      context2d.fillStyle = object.color || '#ff1744'; "
            "      context2d.fillRect(labelX, labelY, "
            "        metrics.width + 16, fontSize + 12); "
            "      context2d.fillStyle = '#ffffff'; "
            "      context2d.fillText(text, labelX + 8, "
            "        labelY + fontSize + 2); "
            "    } "
            "  } "
            "  if (centers.length >= 2) { "
            "    const highCenter = centers[1]; "
            "    const lowCenter = centers[0]; "
            "    context2d.save(); "
            "    context2d.strokeStyle = '#ffea00'; "
            "    context2d.lineWidth = lineWidth; "
            "    context2d.setLineDash([12, 8]); "
            "    context2d.beginPath(); "
            "    context2d.moveTo(highCenter.x, highCenter.y); "
            "    context2d.lineTo(lowCenter.x, lowCenter.y); "
            "    context2d.stroke(); "
            "    context2d.restore(); "
            "  } "
            "  const gap = Number(overlay.gapMm); "
            "  const required = Number(overlay.requiredMm); "
            "  const gapText = Number.isFinite(gap) "
            "    ? `实测 ${gap.toFixed(2)} mm` : '间距不足'; "
            "  const requiredText = Number.isFinite(required) "
            "    ? `要求 ${required.toFixed(2)} mm` : ''; "
            "  const measurementText = overlay.overlap "
            "    ? '铜体重叠' "
            "    : `${gapText} / ${requiredText}`.trim(); "
            "  const bannerText = overlay.title "
            "    ? `${overlay.title} · ${measurementText}` "
            "    : measurementText; "
            "  context2d.font = `bold ${fontSize}px sans-serif`; "
            "  const bannerMetrics = context2d.measureText(bannerText); "
            "  const bannerX = 8; "
            "  const bannerY = height - fontSize * 2 - 30; "
            "  context2d.fillStyle = 'rgba(183, 28, 28, 0.92)'; "
            "  context2d.fillRect(bannerX, bannerY, "
            "    Math.min(width - 16, bannerMetrics.width + 28), "
            "    fontSize * 1.8); "
            "  context2d.fillStyle = '#ffffff'; "
            "  context2d.fillText(bannerText, bannerX + 14, "
            "    bannerY + fontSize * 1.35); "
            "}; "
            "const annotateTarget = async "
            "  (blob, label, safetyOverlay) => { "
            "  try { "
            "    const bitmap = await createImageBitmap(blob); "
            "    const width = bitmap.width; "
            "    const height = bitmap.height; "
            "    const canvas = typeof OffscreenCanvas !== 'undefined' "
            "      ? new OffscreenCanvas(width, height) "
            "      : document.createElement('canvas'); "
            "    if (!canvas.width || !canvas.height) { "
            "      canvas.width = width; canvas.height = height; "
            "    } "
            "    const context2d = canvas.getContext('2d'); "
            "    context2d.drawImage(bitmap, 0, 0); "
            "    if (typeof bitmap.close === 'function') bitmap.close(); "
            "    if (safetyOverlay && safetyOverlay.viewport) { "
            "      drawSafetyEvidence(context2d, width, height, "
            "        safetyOverlay); "
            "    } else { "
            "      const centerX = width / 2; "
            "      const centerY = height / 2; "
            "      const radius = Math.max(24, Math.min("
            "        width, height) * 0.045); "
            "      context2d.strokeStyle = '#ff1744'; "
            "      context2d.lineWidth = 4; "
            "      context2d.beginPath(); "
            "      context2d.arc(centerX, centerY, radius, 0, "
            "        Math.PI * 2); "
            "      context2d.stroke(); "
            "      context2d.beginPath(); "
            "      context2d.moveTo(centerX - radius * 1.5, centerY); "
            "      context2d.lineTo(centerX + radius * 1.5, centerY); "
            "      context2d.moveTo(centerX, centerY - radius * 1.5); "
            "      context2d.lineTo(centerX, centerY + radius * 1.5); "
            "      context2d.stroke(); "
            "    } "
            "    const fontSize = Math.max(18, Math.floor(width / 38)); "
            "    context2d.font = `bold ${fontSize}px sans-serif`; "
            "    const text = String(label || 'TARGET'); "
            "    const metrics = context2d.measureText(text); "
            "    context2d.fillStyle = 'rgba(0, 0, 0, 0.78)'; "
            "    context2d.fillRect(8, 8, "
            "      metrics.width + 20, fontSize + 16); "
            "    context2d.fillStyle = '#ffffff'; "
            "    context2d.fillText(text, 18, 8 + fontSize + 2); "
            "    let annotated = null; "
            "    if (typeof canvas.convertToBlob === 'function') { "
            "      annotated = await canvas.convertToBlob("
            "        {type: 'image/png'}); "
            "    } else if (typeof canvas.toBlob === 'function') { "
            "      annotated = await new Promise(resolve => "
            "        canvas.toBlob(resolve, 'image/png')); "
            "    } "
            "    if (annotated) blob = annotated; "
            "  } catch (annotationError) { "
            "  } "
            "  const bytes = new Uint8Array(await blob.arrayBuffer()); "
            "  let binary = ''; "
            "  const chunk = 8192; "
            "  for (let i = 0; i < bytes.length; i += chunk) { "
            "    binary += String.fromCharCode.apply(null, "
            "      bytes.subarray(i, Math.min(i + chunk, bytes.length))); "
            "  } "
            "  return btoa(binary); "
            "}; "
            "const targetLabel = request.targetLabel || issue.code || "
            "  'TARGET'; "
            "let mode = "
            "(issue.pcbName || issue.source === 'pcb' || "
            " issue.source === 'pcb-dfm') ? 'pcb' : 'schematic'; "
            "let cx = null; let cy = null; let customRegion = null; "
            "if (typeof evidence.xMil === 'number' && "
            "    typeof evidence.yMil === 'number') { "
            "  mode = 'pcb'; cx = evidence.xMil; cy = evidence.yMil; "
            "} else if (typeof evidence.x === 'number' && "
            "           typeof evidence.y === 'number') { "
            "  cx = evidence.x; cy = evidence.y; "
            "} "
            "let safetyOverlay = null; "
            "const safetyHigh = evidence.highVoltageObject; "
            "const safetyLow = evidence.lowVoltageObject; "
            "if (issue.code === 'HIGH_LOW_VOLTAGE_CLEARANCE' && "
            "    safetyHigh && safetyLow) { "
            "  const highBounds = objectBounds(safetyHigh); "
            "  const lowBounds = objectBounds(safetyLow); "
            "  if (highBounds && lowBounds) { "
            "    const spanX = Math.max("
            "      highBounds.maxX - highBounds.minX, "
            "      lowBounds.maxX - lowBounds.minX); "
            "    const spanY = Math.max("
            "      highBounds.maxY - highBounds.minY, "
            "      lowBounds.maxY - lowBounds.minY); "
            "    const margin = Math.max(80, Math.max(spanX, spanY) * 0.35); "
            "    customRegion = { "
            "      minX: Math.min(highBounds.minX, lowBounds.minX) - margin, "
            "      maxX: Math.max(highBounds.maxX, lowBounds.maxX) + margin, "
            "      minY: Math.min(highBounds.minY, lowBounds.minY) - margin, "
            "      maxY: Math.max(highBounds.maxY, lowBounds.maxY) + margin "
            "    }; "
            "    cx = (customRegion.minX + customRegion.maxX) / 2; "
            "    cy = (customRegion.minY + customRegion.maxY) / 2; "
            "    mode = 'pcb'; "
            "    safetyOverlay = { "
            "      kind: 'high-low-clearance', "
            "      title: '强电/弱电安全间距不足 · 禁止打样', "
            "      gapMm: Number(evidence.copperEdgeGapMm), "
            "      requiredMm: Number(evidence.requiredClearanceMm), "
            "      overlap: Boolean(evidence.copperOverlap), "
            "      layerMode: String(evidence.layerMode || ''), "
            "      objects: [ "
            "        {label: `弱电 ${evidence.lowVoltageNet || "
            "          (safetyLow && safetyLow.net) || ''}`.trim(), "
            "         color: '#0091ea', fill: 'rgba(0,145,234,0.18)', "
            "         bounds: lowBounds}, "
            "        {label: `强电 ${evidence.highVoltageNet || "
            "          (safetyHigh && safetyHigh.net) || ''}`.trim(), "
            "         color: '#ff1744', fill: 'rgba(255,23,68,0.20)', "
            "         bounds: highBounds} "
            "      ] "
            "    }; "
            "  } "
            "} "
            "const safetyViaA = evidence.viaA; "
            "const safetyViaB = evidence.viaB; "
            "if (issue.code === 'VIA_CLEARANCE_CONFLICT' && "
            "    safetyViaA && safetyViaB) { "
            "  const viaABounds = objectBounds(safetyViaA); "
            "  const viaBBounds = objectBounds(safetyViaB); "
            "  if (viaABounds && viaBBounds) { "
            "    const spanX = Math.max("
            "      viaABounds.maxX - viaABounds.minX, "
            "      viaBBounds.maxX - viaBBounds.minX); "
            "    const spanY = Math.max("
            "      viaABounds.maxY - viaABounds.minY, "
            "      viaBBounds.maxY - viaBBounds.minY); "
            "    const margin = Math.max(60, Math.max(spanX, spanY) * 0.4); "
            "    customRegion = { "
            "      minX: Math.min(viaABounds.minX, viaBBounds.minX) - margin, "
            "      maxX: Math.max(viaABounds.maxX, viaBBounds.maxX) + margin, "
            "      minY: Math.min(viaABounds.minY, viaBBounds.minY) - margin, "
            "      maxY: Math.max(viaABounds.maxY, viaBBounds.maxY) + margin "
            "    }; "
            "    cx = (customRegion.minX + customRegion.maxX) / 2; "
            "    cy = (customRegion.minY + customRegion.maxY) / 2; "
            "    mode = 'pcb'; "
            "    const viaGap = Number(evidence.copperEdgeGapMm); "
            "    safetyOverlay = { "
            "      kind: 'via-clearance', "
            "      title: '不同网络过孔间距不足', "
            "      gapMm: viaGap, "
            "      requiredMm: Number(evidence.requiredClearanceMm), "
            "      overlap: Number.isFinite(viaGap) && viaGap <= 0, "
            "      layerMode: '', "
            "      objects: [ "
            "        {label: `过孔 ${safetyViaA.net || ''}`.trim(), "
            "         color: '#ff1744', fill: 'rgba(255,23,68,0.20)', "
            "         bounds: viaABounds}, "
            "        {label: `过孔 ${safetyViaB.net || ''}`.trim(), "
            "         color: '#0091ea', fill: 'rgba(0,145,234,0.18)', "
            "         bounds: viaBBounds} "
            "      ] "
            "    }; "
            "  } "
            "} "
            "if (mode === 'schematic' && cx === null) { "
            "  const designators = new Set([issue.designator, "
            "    evidence.designator, evidence.component, "
            "    evidence.padDesignator].filter(value => "
            "      typeof value === 'string' && value.trim())); "
            "  if (Array.isArray(evidence.pullNetworks)) { "
            "    for (const network of evidence.pullNetworks) { "
            "      if (network && typeof network.designator === 'string' "
            "          && network.designator.trim()) { "
            "        designators.add(network.designator); "
            "      } "
            "    } "
            "  } "
            "  const centers = []; "
            "  for (const designator of designators) { "
            "    const component = await "
            "eda.sch_SourcePrimitiveComponent.get({"
            "      ...identity, designator}); "
            "    if (component.ok && component.value) { "
            "      centers.push({"
            "        x: component.value.x, y: component.value.y}); "
            "    } "
            "  } "
            "  if (centers.length === 1) { "
            "    cx = centers[0].x; cy = centers[0].y; "
            "  } else if (centers.length > 1) { "
            "    const xs = centers.map(point => point.x); "
            "    const ys = centers.map(point => point.y); "
            "    const margin = 150; "
            "    customRegion = {"
            "      minX: Math.min(...xs) - margin, "
            "      maxX: Math.max(...xs) + margin, "
            "      minY: Math.min(...ys) - margin, "
            "      maxY: Math.max(...ys) + margin}; "
            "    cx = (customRegion.minX + customRegion.maxX) / 2; "
            "    cy = (customRegion.minY + customRegion.maxY) / 2; "
            "  } "
            "  if (cx === null && Array.isArray(issue.primitiveIds) && "
            "      issue.primitiveIds.length && "
            "      eda.sch_PrimitiveWire && "
            "      typeof eda.sch_PrimitiveWire.get === 'function') { "
            "    const wire = await "
            "eda.sch_PrimitiveWire.get(issue.primitiveIds[0]); "
            "    if (wire && typeof wire.getState_Line === 'function') { "
            "      const points = []; "
            "      const visit = value => { "
            "        if (!Array.isArray(value)) return; "
            "        if (value.length >= 2 && "
            "            value.every(item => typeof item === 'number')) { "
            "          for (let index = 0; index + 1 < value.length; "
            "               index += 2) { "
            "            points.push([value[index], value[index + 1]]); "
            "          } return; "
            "        } "
            "        for (const item of value) visit(item); "
            "      }; "
            "      visit(wire.getState_Line()); "
            "      if (points.length) { "
            "        const xs = points.map(p => p[0]); "
            "        const ys = points.map(p => p[1]); "
            "        const margin = 100; "
            "        customRegion = { "
            "          minX: Math.min(...xs) - margin, "
            "          maxX: Math.max(...xs) + margin, "
            "          minY: Math.min(...ys) - margin, "
            "          maxY: Math.max(...ys) + margin "
            "        }; "
            "        cx = (customRegion.minX + customRegion.maxX) / 2; "
            "        cy = (customRegion.minY + customRegion.maxY) / 2; "
            "      } "
            "    } "
            "  } "
            "} "
            "if (mode === 'pcb') { "
            "  const pcbResult = await eda.dmt_Pcb.getAllPcbsInfo(); "
            "  const pcbs = Array.isArray(pcbResult) ? pcbResult : "
            "    (pcbResult && Array.isArray(pcbResult.value) "
            "      ? pcbResult.value : []); "
            "  let pcb = null; "
            "  if (request.pcbName) { "
            "    pcb = pcbs.find(p => p.name === request.pcbName || "
            "      p.parentBoardName === request.pcbName) || null; "
            "  } "
            "  if (!pcb) { "
            "    pcb = pcbs.find(p => p.parentBoardName) || pcbs[0] || null; "
            "  } "
            "  if (!pcb || !pcb.uuid) { "
            "    return {ok: false, error: 'PCB not found'}; "
            "  } "
            "  const tabId = await "
            "eda.dmt_EditorControl.openDocument(pcb.uuid); "
            "  const ready = tabId ? await "
            "eda.dmt_EditorControl.waitForDocumentReady(tabId) : false; "
            "  if (!ready) return {ok: false, error: 'PCB not ready'}; "
            "  const activated = await "
            "eda.dmt_EditorControl.activateDocument(tabId); "
            "  if (!activated) { "
            "    return {ok: false, error: 'PCB activation failed'}; "
            "  } "
            "  await new Promise(resolve => "
            "    eda.sys_Timer.setTimeoutTimer("
            "      'eda-fixer-active-' + Date.now(), 300, resolve)); "
            "  if (cx === null || cy === null) { "
            "    const candidates = [issue.designator, "
            "      evidence.designator, evidence.consumer, "
            "      evidence.padDesignator, evidence.component, "
            "      evidence.nearestCapacitor].filter(value => "
            "        typeof value === 'string' && value.trim()); "
            "    if (candidates.length && "
            "        eda.pcb_PrimitiveComponent && "
            "        typeof eda.pcb_PrimitiveComponent.getAll === "
            "          'function') { "
            "      const componentResult = await "
            "eda.pcb_PrimitiveComponent.getAll(); "
            "      const componentList = Array.isArray(componentResult) "
            "        ? componentResult "
            "        : (componentResult && componentResult.value || []); "
            "      for (const designator of candidates) { "
            "        const component = componentList.find(item => "
            "          typeof item.getState_Designator === 'function' && "
            "          item.getState_Designator() === designator); "
            "        if (component) { "
            "          cx = component.getState_X(); "
            "          cy = component.getState_Y(); break; "
            "        } "
            "      } "
            "    } "
            "  } "
            "  if (cx === null || cy === null) { "
            "    return {ok: false, error: "
            "      'issue has no visual coordinates'}; "
            "  } "
            "  const half = 350; "
            "  const region = customRegion || { "
            "    minX: cx - half, maxX: cx + half, "
            "    minY: cy - half, maxY: cy + half}; "
            "  let zoomBounds = null; "
            "  let annotationViewport = null; "
            "  if (safetyOverlay && customRegion) { "
            "    const zoomed = await "
            "      eda.dmt_EditorControl.zoomToRegion("
            "        customRegion.minX, customRegion.maxX, "
            "        customRegion.maxY, customRegion.minY, tabId); "
            "    if (!zoomed) { "
            "      return {ok: false, error: 'PCB region zoom failed'}; "
            "    } "
            "    annotationViewport = { "
            "      left: customRegion.minX, "
            "      right: customRegion.maxX, "
            "      top: customRegion.maxY, "
            "      bottom: customRegion.minY "
            "    }; "
            "  } else { "
            "    zoomBounds = await eda.dmt_EditorControl.zoomTo("
            "      cx, cy, 12, tabId); "
            "    if (!zoomBounds) { "
            "      return {ok: false, error: 'PCB zoom failed'}; "
            "    } "
            "  } "
            "  await new Promise(resolve => "
            "    eda.sys_Timer.setTimeoutTimer("
            "      'eda-fixer-visual-' + Date.now(), 1000, resolve)); "
            "  const blob = await "
            "eda.dmt_EditorControl.getCurrentRenderedAreaImage(tabId); "
            "  if (!blob) return {ok: false, error: "
            "    'rendered PCB image is unavailable'}; "
            "  const snapshotOverlay = safetyOverlay "
            "    ? Object.assign({}, safetyOverlay, "
            "        {viewport: annotationViewport}) : null; "
            "  return {ok: true, mode: 'pcb', "
            "    imageBase64: await annotateTarget("
            "      blob, targetLabel, snapshotOverlay), "
            "    mimeType: blob.type || 'image/png', "
            "    pcbName: pcb.name || pcb.friendlyName || '', "
            "    region, zoomBounds, annotationViewport, "
            "    annotationMode: safetyOverlay "
            "      ? 'safety-copper-pair' : 'target', "
            "    annotation: safetyOverlay ? { "
            "      kind: safetyOverlay.kind, "
            "      gapMm: safetyOverlay.gapMm, "
            "      requiredMm: safetyOverlay.requiredMm, "
            "      overlap: safetyOverlay.overlap, "
            "      layerMode: safetyOverlay.layerMode "
            "    } : null}; "
            "} "
            "if (cx === null || cy === null) { "
            "  return {ok: false, error: "
            "    'issue has no visual coordinates'}; "
            "} "
            "const halfX = 180; const halfY = 140; "
            "const region = customRegion || {"
            "  minX: cx - halfX, maxX: cx + halfX, "
            "  minY: cy - halfY, maxY: cy + halfY}; "
            "const rendered = await eda.sch_Document.renderRegion({"
            "  ...identity, region, width: 1000, format: 'png'}); "
            "if (!rendered.ok || !rendered.value) { "
            "  return {ok: false, error: rendered.error || "
            "    'schematic render failed'}; "
            "} "
            "return {ok: true, mode: 'schematic', "
            "  imageBase64: await annotateTarget("
            "    rendered.value, targetLabel, null), "
            "  mimeType: rendered.value.type || 'image/png', "
            "  region, annotationMode: 'target', "
            "  annotation: null};";

        const eda_fixer::EdaCli cli(args.cli, args.session);
        const auto response = cli.invoke(code);
        if (!response.ok || !response.body.contains("value") ||
            !response.body["value"].is_object()) {
            std::cerr << response.error << '\n' << response.raw << '\n';
            return fail("Visual capture invocation failed");
        }
        const json& value = response.body["value"];
        if (!value.value("ok", false)) {
            std::cerr << value.dump(2) << '\n';
            return fail("Visual capture failed");
        }
        const std::string encoded =
            value.value("imageBase64", std::string{});
        if (encoded.empty()) {
            return fail("Visual capture returned no image data");
        }
        std::string image_bytes;
        if (!decode_base64(encoded, image_bytes)) {
            return fail("Visual capture returned invalid base64");
        }
        std::string write_error;
        if (!write_image(
                fs::u8path(args.output), image_bytes, write_error)) {
            return fail(write_error);
        }

        json result = value;
        result.erase("imageBase64");
        result["imageFile"] = args.output;
        result["byteCount"] = image_bytes.size();
        std::cout << result.dump(2) << '\n';
        return 0;
    } catch (const std::exception& error) {
        return fail(std::string("Visual capture failed: ") +
                    error.what());
    }
}
