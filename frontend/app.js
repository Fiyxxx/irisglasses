import { LocalState } from "./state.js";

const MIC_ON_SVG = `<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="currentColor" style="display:block">
  <path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V20H9v2h6v-2h-2v-2.08A7 7 0 0 0 19 11h-2z"/>
</svg>`;

const MIC_OFF_SVG = `<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="currentColor" style="display:block">
  <path d="M19 11h-1.7c0 .74-.16 1.43-.43 2.05l1.23 1.23c.56-.98.9-2.09.9-3.28zm-4.02.17c0-.06.02-.11.02-.17V5c0-1.66-1.34-3-3-3S9 3.34 9 5v.18l5.98 5.99zM4.27 3 3 4.27l6.01 6.01V11c0 1.66 1.33 3 2.99 3 .22 0 .44-.03.65-.08l1.66 1.66c-.71.33-1.5.52-2.31.52-2.76 0-5.3-2.1-5.3-5.1H5c0 3.41 2.72 6.23 6 6.72V20H9v2h6v-2h-2v-2.28c.91-.13 1.77-.45 2.54-.9L19.73 21 21 19.73 4.27 3z"/>
</svg>`;
import { loadModels, buildFaceMatcher, startDetectionLoop } from "./face.js";
import { startRenderLoop } from "./overlay.js";
import { startSpeechRecognition } from "./speech.js";
import { fetchKnowledgeGraph, updatePerson, introducePerson, draftEmail } from "./api.js";

// Conversation tracking for email draft trigger
const conversationState = {
  personId: null,
  transcript: "",
  segmentCount: 0,
};

const GOODBYE_RE = /\b(goodbye|good\s?bye|bye[\s-]?bye|bye|see\s+you|talk\s+(?:later|soon)|take\s+care|catch\s+you\s+later|gotta\s+go|nice\s+(?:meeting|talking)\s+(?:you|to\s+you))\b/i;

function trackConversation(personId, segment) {
  if (conversationState.personId && conversationState.personId !== personId) {
    conversationState.transcript = "";
    conversationState.segmentCount = 0;
  }
  conversationState.personId = personId;
  conversationState.transcript += " " + segment;
  conversationState.segmentCount += 1;

  if (conversationState.segmentCount >= 1 && GOODBYE_RE.test(segment)) {
    const { personId: pid, transcript } = conversationState;
    conversationState.transcript = "";
    conversationState.segmentCount = 0;
    conversationState.personId = null;
    triggerEmailDraft(pid, transcript.trim());
  }
}

async function triggerEmailDraft(personId, transcript) {
  if (!personId || !transcript) return;
  showToast("Drafting follow-up email…", 8000);
  try {
    const draft = await draftEmail(personId, transcript);
    showEmailCard(personId, draft);
  } catch (err) {
    console.warn("[email] draft failed:", err);
  }
}

function showEmailCard(personId, draft) {
  const card = document.getElementById("email-card");
  const personEl = document.getElementById("email-card-person");
  const subjectEl = document.getElementById("email-card-subject");
  const textEl = document.getElementById("email-card-text");

  const person = LocalState.knowledgeGraph.people?.[personId];
  personEl.textContent = person?.display_name || personId;
  subjectEl.textContent = draft.subject || "";
  textEl.textContent = draft.body || "";

  card.classList.remove("hidden");

  document.getElementById("email-yes-btn").onclick = () => {
    const subject = encodeURIComponent(draft.subject || "");
    const body = encodeURIComponent(draft.body || "");
    window.open(
      `https://mail.google.com/mail/?view=cm&fs=1&su=${subject}&body=${body}`,
      "_blank"
    );
    card.classList.add("hidden");
  };

  document.getElementById("email-no-btn").onclick = () => {
    card.classList.add("hidden");
  };
}

async function init() {
  const videoEl = document.getElementById("webcam");
  const canvas = document.getElementById("overlay");
  const subtitlesEl = document.getElementById("subtitles");

  // 1. Load face-api models
  await loadModels();

  // 2. Fetch knowledge graph from backend
  try {
    LocalState.knowledgeGraph = await fetchKnowledgeGraph();
    console.log("[init] KG loaded:", Object.keys(LocalState.knowledgeGraph.people).length, "people");
  } catch (err) {
    console.warn("[init] Backend unreachable — starting with empty KG:", err.message);
  }

  // 3. Build face matcher
  buildFaceMatcher(LocalState.knowledgeGraph);

  // 4. Start webcam (prefer iPhone via Continuity Camera, fall back to default)
  try {
    // Must get permission first — enumerateDevices labels are blank until then
    const defaultStream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
    defaultStream.getTracks().forEach((t) => t.stop());

    const devices = await navigator.mediaDevices.enumerateDevices();
    const videoDevices = devices.filter((d) => d.kind === "videoinput");
    console.log("[init] Cameras:", videoDevices.map((d) => d.label));

    const iphone = videoDevices.find((d) => d.label.toLowerCase().includes("iphone"));
    if (iphone) console.log("[init] Using iPhone camera:", iphone.label);

    const stream = await navigator.mediaDevices.getUserMedia({
      video: iphone ? { deviceId: { exact: iphone.deviceId } } : true,
      audio: false,
    });
    videoEl.srcObject = stream;
    await new Promise((resolve) => (videoEl.onloadedmetadata = resolve));
    videoEl.play();
  } catch (err) {
    console.error("[init] Webcam access denied:", err);
    return;
  }

  // 5. Start face detection + render loops
  startDetectionLoop(videoEl);
  startRenderLoop(canvas, videoEl);

  // 6. Start speech recognition
  const speech = startSpeechRecognition({
    onTranscript: (text) => {
      LocalState.subtitles = text;
      if (subtitlesEl) subtitlesEl.textContent = text;
    },
    onPause: async (finalText) => {
      // If email draft card is visible, intercept yes/no
      const emailCard = document.getElementById("email-card");
      if (emailCard && !emailCard.classList.contains("hidden")) {
        const lower = finalText.toLowerCase().trim();
        if (/\byes\b/.test(lower)) {
          document.getElementById("email-yes-btn").click();
          return;
        }
        if (/\bno\b/.test(lower)) {
          document.getElementById("email-no-btn").click();
          return;
        }
      }

      const name = extractIntroducedName(finalText);
      const unknownFace = LocalState.activeFaces.find((f) => !f.matched);

      if (name && unknownFace) {
        try {
          const result = await introducePerson(unknownFace.id, name, unknownFace.descriptor, finalText);
          LocalState.knowledgeGraph.people[result.person_id] = result.person;
          buildFaceMatcher(LocalState.knowledgeGraph);
          showToast("Finding " + (result.person.display_name || name) + " on LinkedIn...", 30000);
          watchLinkedInEnrichment(result.person_id, result.person.display_name || name);
        } catch (err) {
          console.warn("[speech] introducePerson failed:", err);
        }
        return;
      }

      const knownFace = LocalState.activeFaces.find((f) => f.matched);
      if (knownFace) {
        try {
          const result = await updatePerson(knownFace.id, finalText);
          if (result.was_updated && result.person) {
            LocalState.knowledgeGraph.people[knownFace.id] = result.person;
            showToast("✦ Remembered");
          }
          trackConversation(knownFace.id, finalText);
        } catch (err) {
          console.warn("[speech] updatePerson failed:", err);
        }
      }
    },
  });

  // 7. Mute button
  const muteBtn = document.getElementById("mute-btn");
  let muted = false;
  if (muteBtn) {
    muteBtn.innerHTML = MIC_ON_SVG;
    muteBtn.title = "Mute";
  }
  muteBtn?.addEventListener("click", () => {
    muted = !muted;
    if (muted) {
      speech.pause();
      muteBtn.classList.add("muted");
      muteBtn.innerHTML = MIC_OFF_SVG;
      muteBtn.title = "Unmute";
      muteBtn.setAttribute("aria-label", "Unmute");
    } else {
      speech.resume();
      muteBtn.classList.remove("muted");
      muteBtn.innerHTML = MIC_ON_SVG;
      muteBtn.title = "Mute";
      muteBtn.setAttribute("aria-label", "Mute");
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.code === "Space" && e.target === document.body) {
      e.preventDefault();
      muteBtn?.click();
    }
  });

  console.log("[init] Iris is ready.");
}

function showToast(message, duration = 2500) {
  const toast = document.getElementById("toast");
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toast._hideTimer);
  toast._hideTimer = setTimeout(() => toast.classList.remove("show"), duration);
}

function extractIntroducedName(text) {
  const introMatch = text.match(/(?:^|\b)(?:hi\s+)?(?:i'?m|my name is|i am)\s+(.+)$/i);
  if (!introMatch) return null;

  const stopWords = new Set([
    "and",
    "but",
    "from",
    "at",
    "in",
    "with",
    "for",
    "who",
    "that",
    "working",
    "work",
    "study",
    "studying",
    "currently",
  ]);
  const parts = introMatch[1].trim().split(/\s+/);
  const nameParts = [];

  for (const part of parts) {
    const cleaned = part.replace(/^[^a-z]+|[^a-z'-]+$/gi, "");
    if (!cleaned) continue;
    if (stopWords.has(cleaned.toLowerCase())) break;
    if (!/^[a-z][a-z'-]*$/i.test(cleaned)) break;
    nameParts.push(cleaned);
    if (nameParts.length >= 4) break;
  }

  if (!nameParts.length) return null;
  return normalizePersonName(nameParts.join(" "));
}

function normalizePersonName(name) {
  return name
    .trim()
    .split(/\s+/)
    .map((part) => part.split("-").map(titleCaseNamePart).join("-"))
    .join(" ");
}

function titleCaseNamePart(part) {
  return part.charAt(0).toUpperCase() + part.slice(1).toLowerCase();
}

async function watchLinkedInEnrichment(personId, name) {
  const maxAttempts = 30;

  for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
    await delay(1000);

    try {
      const kg = await fetchKnowledgeGraph();
      const person = kg.people?.[personId];
      if (!person) return;

      LocalState.knowledgeGraph = kg;
      buildFaceMatcher(LocalState.knowledgeGraph);

      const status = person.external_profile?.status;
      if (status === "searching" || status === "partial") {
        if (status === "partial") showToast("Refining " + name + " profile...", 30000);
        continue;
      }

      if (status === "found") {
        showToast("Found LinkedIn profile for " + name);
      } else if (status === "not_found") {
        showToast("No confident LinkedIn match for " + name);
      } else if (status === "error") {
        showToast("LinkedIn search unavailable");
      } else {
        showToast("✦ Remembered " + name);
      }
      return;
    } catch (err) {
      console.warn("[speech] LinkedIn enrichment poll failed:", err);
      return;
    }
  }

  showToast("Still searching LinkedIn for " + name, 5000);
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

window.addEventListener("DOMContentLoaded", init);
