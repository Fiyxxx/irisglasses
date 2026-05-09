import { LocalState } from "./state.js";

let faceMatcher = null;
const trackedFaces = new Map(); // id → face + lastSeenAt
const FACE_TIMEOUT_MS = 600;
const DETECTION_INTERVAL_MS = 160;
const BOX_SMOOTHING = 0.35;
const DETECTOR_OPTIONS = new faceapi.TinyFaceDetectorOptions({
  inputSize: 224,
  scoreThreshold: 0.5,
});
let detectionInFlight = false;

export async function loadModels() {
  await faceapi.nets.tinyFaceDetector.loadFromUri("/models");
  await faceapi.nets.faceLandmark68TinyNet.loadFromUri("/models");
  await faceapi.nets.faceRecognitionNet.loadFromUri("/models");
  console.log("[face] Models loaded");
}

export function buildFaceMatcher(kg) {
  const labeled = Object.entries(kg.people)
    .filter(([, p]) => Array.isArray(p.descriptor) && p.descriptor.length === 128)
    .map(
      ([id, p]) =>
        new faceapi.LabeledFaceDescriptors(id, [new Float32Array(p.descriptor)])
    );

  if (labeled.length === 0) {
    faceMatcher = null;
    return null;
  }
  faceMatcher = new faceapi.FaceMatcher(labeled, 0.5);
  console.log("[face] FaceMatcher built with", labeled.length, "known face(s)");
  return faceMatcher;
}

async function runDetectionLoop(videoEl) {
  if (videoEl.readyState < 2) return;

  const detections = await faceapi
    .detectAllFaces(videoEl, DETECTOR_OPTIONS)
    .withFaceLandmarks(true)
    .withFaceDescriptors();

  const now = Date.now();

  for (const d of detections) {
    const box = d.detection.box;
    let label = null;
    let matched = false;

    if (faceMatcher) {
      const match = faceMatcher.findBestMatch(d.descriptor);
      if (match.label !== "unknown") {
        label = match.label;
        matched = true;
      }
    }

    if (matched) {
      trackedFaces.set(label, {
        id: label,
        bbox: smoothBox(trackedFaces.get(label)?.bbox, box),
        descriptor: d.descriptor,
        matched: true,
        lastSeenAt: now,
      });
    } else {
      // Match to nearest existing unknown by center distance
      const cx = box.x + box.width / 2;
      const cy = box.y + box.height / 2;
      let bestId = null;
      let bestDist = Infinity;

      for (const [id, tracked] of trackedFaces) {
        if (tracked.matched) continue;
        const tcx = tracked.bbox.x + tracked.bbox.w / 2;
        const tcy = tracked.bbox.y + tracked.bbox.h / 2;
        const dist = Math.hypot(cx - tcx, cy - tcy);
        if (dist < bestDist && dist < 100) {
          bestDist = dist;
          bestId = id;
        }
      }

      if (bestId) {
        const existing = trackedFaces.get(bestId);
        trackedFaces.set(bestId, {
          ...existing,
          bbox: smoothBox(existing?.bbox, box),
          descriptor: d.descriptor,
          lastSeenAt: now,
        });
      } else {
        const newId = "unknown_" + Math.random().toString(36).slice(2, 6);
        trackedFaces.set(newId, {
          id: newId,
          bbox: smoothBox(null, box),
          descriptor: d.descriptor,
          matched: false,
          lastSeenAt: now,
        });
      }
    }
  }

  // Expire faces not seen for FACE_TIMEOUT_MS
  for (const [id, face] of trackedFaces) {
    if (now - face.lastSeenAt > FACE_TIMEOUT_MS) {
      trackedFaces.delete(id);
    }
  }

  LocalState.activeFaces = Array.from(trackedFaces.values());
}

export function startDetectionLoop(videoEl) {
  setInterval(async () => {
    if (detectionInFlight) return;
    detectionInFlight = true;
    try {
      await runDetectionLoop(videoEl);
    } finally {
      detectionInFlight = false;
    }
  }, DETECTION_INTERVAL_MS);
}

function smoothBox(previous, next) {
  const target = { x: next.x, y: next.y, w: next.width, h: next.height };
  if (!previous) return target;
  return {
    x: lerp(previous.x, target.x, BOX_SMOOTHING),
    y: lerp(previous.y, target.y, BOX_SMOOTHING),
    w: lerp(previous.w, target.w, BOX_SMOOTHING),
    h: lerp(previous.h, target.h, BOX_SMOOTHING),
  };
}

function lerp(from, to, t) {
  return from + (to - from) * t;
}

// Captures a face descriptor from the live video frame.
// Returns { person_id, descriptor } or null if no face detected.
export async function enrollFromVideo(videoEl, name) {
  const detection = await faceapi
    .detectSingleFace(videoEl, DETECTOR_OPTIONS)
    .withFaceLandmarks(true)
    .withFaceDescriptor();

  if (!detection) {
    console.warn("[face] No face detected in current frame");
    return null;
  }

  const person_id = name.toLowerCase().replace(/\s+/g, "_");
  const descriptor = Array.from(detection.descriptor);
  return { person_id, descriptor };
}
