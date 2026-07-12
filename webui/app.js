import {
  DEFAULT_WS_URL,
  extractMedia,
  extractText,
  makeSessionStart,
  makeTraceGet,
  makeUserMessage,
  parseEvent,
  randomId,
} from "./protocol.js";

const STORAGE_KEY = "nanobot.localWebUi.v1";
const DEFAULT_TRACE_ENABLED = true;
const VOICE_MODE_KEY = "nanobot.localWebUi.voiceMode";
const DEBUG_PANEL_WIDTH_KEY = "nanobot.localWebUi.debugPanelWidth";
const DEBUG_PANEL_MIN_WIDTH = 280;
const DEBUG_PANEL_MAX_WIDTH = 2400;
const SIDEBAR_WIDTH_KEY = "nanobot.localWebUi.sidebarWidth";
const SIDEBAR_MIN_WIDTH = 200;
const SIDEBAR_MAX_WIDTH = 600;
const SIDEBAR_DEFAULT_WIDTH = 320;

const elements = {
  wsUrl: document.getElementById("ws-url"),
  connectBtn: document.getElementById("connect-btn"),
  connectionState: document.getElementById("connection-state"),
  newChatBtn: document.getElementById("new-chat-btn"),
  settingsBtn: document.getElementById("settings-btn"),
  inspectBtn: document.getElementById("inspect-btn"),
  chatList: document.getElementById("chat-list"),
  chatListStatus: document.getElementById("chat-list-status"),
  activeChatTitle: document.getElementById("active-chat-title"),
  activeChatMeta: document.getElementById("active-chat-meta"),
  traceToggleBtn: document.getElementById("trace-toggle-btn"),
  traceToggleLabel: document.getElementById("trace-toggle-label"),
  settingsBtnIcon: document.getElementById("settings-btn-icon"),
  chatView: document.getElementById("chat-view"),
  settingsView: document.getElementById("settings-view"),
  settingsRefreshBtn: document.getElementById("settings-refresh-btn"),
  settingsStatus: document.getElementById("settings-status"),
  settingsContent: document.getElementById("settings-content"),
  inspectorView: document.getElementById("inspector-view"),
  inspectorTabKnowledge: document.getElementById("inspector-tab-knowledge"),
  inspectorTabMemory: document.getElementById("inspector-tab-memory"),
  knowledgePanel: document.getElementById("knowledge-panel"),
  memoryPanel: document.getElementById("memory-panel"),
  knowledgeRefreshBtn: document.getElementById("knowledge-refresh-btn"),
  knowledgeStatus: document.getElementById("knowledge-status"),
  knowledgeContent: document.getElementById("knowledge-content"),
  knowledgeIncludeSensitive: document.getElementById("knowledge-include-sensitive"),
  memoryRefreshBtn: document.getElementById("memory-refresh-btn"),
  memoryStatus: document.getElementById("memory-status"),
  memoryContent: document.getElementById("memory-content"),
  sidebarResizer: document.getElementById("sidebar-resizer"),
  shell: document.querySelector(".shell"),
  contentShell: document.querySelector(".content-shell"),
  transcript: document.getElementById("transcript"),
  debugResizer: document.getElementById("debug-resizer"),
  debugPanel: document.getElementById("debug-panel"),
  debugSessionMeta: document.getElementById("debug-session-meta"),
  debugTurnMeta: document.getElementById("debug-turn-meta"),
  debugTraceMeta: document.getElementById("debug-trace-meta"),
  debugTraceNav: document.getElementById("debug-trace-nav"),
  debugTraceDivider: document.getElementById("debug-trace-divider"),
  debugTraceSelect: document.getElementById("debug-trace-select"),
  debugTraceListStatus: document.getElementById("debug-trace-list-status"),
  debugTraceRefreshBtn: document.getElementById("debug-trace-refresh-btn"),
  debugContent: document.getElementById("debug-content"),
  debugCloseBtn: document.getElementById("debug-close-btn"),
  debugCompressionDivider: document.getElementById("debug-compression-divider"),
  debugCompressionSection: document.getElementById("debug-compression-section"),
  debugCompressionRefreshBtn: document.getElementById("debug-compression-refresh-btn"),
  debugCompressionList: document.getElementById("debug-compression-list"),
  debugCompressionStatus: document.getElementById("debug-compression-status"),
  composerInput: document.getElementById("composer-input"),
  sendBtn: document.getElementById("send-btn"),
  voiceBtn: document.getElementById("voice-btn"),
  imageInput: document.getElementById("image-input"),
  attachmentPreview: document.getElementById("attachment-preview"),
  messageTemplate: document.getElementById("message-template"),
};

const state = loadState();
let ws = null;
let cachedLocation = null;
let pendingInputMode = null;
const pendingTraceRequests = new Map();
const compressionTracesBySession = {};
const compressionTraceDetailById = {};
const debugSectionViewModes = {
  Request: "raw",
  Routing: "rendered",
  Preflight: "raw",
  "Assembled Context": "raw",
  "Provider Calls": "rendered",
  "Tool Steps": "raw",
  Retrieval: "rendered",
  "Final Event": "raw",
  Errors: "raw",
};
const debugSectionOpenStates = {
  Request: false,
  Routing: false,
  Preflight: false,
  "Assembled Context": false,
  "Provider Calls": false,
  "Tool Steps": false,
  Retrieval: false,
  "Final Event": false,
  Errors: false,
};
const debugSectionDescriptions = {
  Request:
    "The normalized inbound request for this turn, before preflight planning and model context assembly.",
  Routing:
    "Stage-0 runtime router decision. Direct-local turns may execute here and skip preflight, provider calls, and tools.",
  Preflight:
    "The query-preflight stage output: history snapshot, memory planning, external memory fetches, and timing metadata.",
  "Assembled Context":
    "The context prepared for the model, including internal runtime messages, provider payload messages, and a system prompt preview.",
  "Provider Calls":
    "Each LLM round-trip within this single user turn. Rendered view folds each call together with its matching prompt budget.",
  "Tool Steps":
    "Each executed tool call in this turn, with argument preview, result preview, success state, and execution time.",
  Retrieval:
    "Structured Knowledge and Memory searches performed by the agent: query, match counts, status, and execution time.",
  "Final Event":
    "The final runtime event emitted for this turn after the loop completed and output selection finished.",
  Errors:
    "Trace-level errors collected while processing this turn. Empty here usually means the turn completed without internal trace errors.",
};
const settingsSectionViewModes = {
  Runtime: "rendered",
  Doctor: "rendered",
  "Temporal Overrides": "rendered",
  Config: "rendered",
  "Bootstrap Files": "rendered",
  "Memory Runtime": "rendered",
  "Memory Items": "rendered",
  "Source Items": "rendered",
  "Compression Runs": "rendered",
};
const settingsSectionOpenStates = {
  Doctor: false,
  "Temporal Overrides": false,
  Predicates: false,
  Changes: false,
  "Memory Runtime": false,
  "Memory Items": true,
  "Source Items": false,
  "Compression Runs": false,
};

function clampDebugPanelWidth(width) {
  return Math.max(DEBUG_PANEL_MIN_WIDTH, Math.min(DEBUG_PANEL_MAX_WIDTH, width));
}

function loadDebugPanelWidth() {
  const raw = window.localStorage.getItem(DEBUG_PANEL_WIDTH_KEY);
  const parsed = Number.parseInt(raw || "", 10);
  return Number.isFinite(parsed) ? clampDebugPanelWidth(parsed) : 360;
}

function setDebugPanelWidth(width) {
  const next = clampDebugPanelWidth(width);
  window.localStorage.setItem(DEBUG_PANEL_WIDTH_KEY, String(next));
  if (state.activeTraceId) {
    elements.debugPanel.style.width = `${next}px`;
  }
}

function clampSidebarWidth(width) {
  return Math.max(SIDEBAR_MIN_WIDTH, Math.min(SIDEBAR_MAX_WIDTH, width));
}

function loadSidebarWidth() {
  const raw = window.localStorage.getItem(SIDEBAR_WIDTH_KEY);
  const parsed = Number.parseInt(raw || "", 10);
  return Number.isFinite(parsed)
    ? clampSidebarWidth(parsed)
    : SIDEBAR_DEFAULT_WIDTH;
}

function setSidebarWidth(width) {
  const next = clampSidebarWidth(width);
  window.localStorage.setItem(SIDEBAR_WIDTH_KEY, String(next));
  elements.shell.style.setProperty("--sidebar-width", `${next}px`);
}

function isSocketOpen() {
  return ws && ws.readyState === WebSocket.OPEN;
}

function updateConnectionControls(kind) {
  const connected = kind === "connected";
  const connecting = kind === "connecting";
  elements.sendBtn.disabled = !connected;
  elements.connectBtn.disabled = connecting;
  elements.connectBtn.textContent = connected ? "Reconnect" : "Connect";
}

function loadState() {
  const raw = localStorage.getItem(STORAGE_KEY);
  if (raw) {
    try {
      const parsed = JSON.parse(raw);
      const sessions = Array.isArray(parsed.sessions)
        ? parsed.sessions.map((session) => ({
            ...session,
            traceEnabled:
              typeof session?.traceEnabled === "boolean"
                ? session.traceEnabled
                : DEFAULT_TRACE_ENABLED,
          }))
        : [];
      const activeSessionId =
        typeof parsed.activeSessionId === "string" ? parsed.activeSessionId : null;
      const messagesBySession =
        parsed.messagesBySession && typeof parsed.messagesBySession === "object"
          ? parsed.messagesBySession
          : {};
      if (sessions.length) {
        return {
          wsUrl: parsed.wsUrl || DEFAULT_WS_URL,
          sessions,
          activeSessionId: activeSessionId || sessions[0].id,
          messagesBySession,
          currentView: "chat",
          inspectorSection: "knowledge",
          pendingFiles: [],
          tracesById: {},
          traceSummariesBySession: {},
          traceListStatusBySession: {},
          activeTraceId: null,
          settingsData: null,
          knowledgeData: null,
          knowledgeDoctorData: null,
          memoryData: null,
          memorySessionFilter: "",
          knowledgeSelection: {
            entityId: null,
            propertyId: null,
            relationId: null,
            overrideId: null,
            cardId: null,
            changeId: null,
          },
          memorySelection: {
            itemId: null,
            sourceItemId: null,
            compressionId: null,
          },
          recoveredChatsWorkspacePath: "",
          chatListStatus: { kind: "connecting", text: "Loading chats..." },
        };
      }
    } catch {
      // fall through to new state
    }
  }

  const sessionId = newSessionId();
  return {
    wsUrl: DEFAULT_WS_URL,
    sessions: [
      {
        id: sessionId,
        title: "Chat 1",
        createdAt: new Date().toISOString(),
        traceEnabled: DEFAULT_TRACE_ENABLED,
      },
    ],
    activeSessionId: sessionId,
    messagesBySession: { [sessionId]: [] },
    currentView: "chat",
    inspectorSection: "knowledge",
    pendingFiles: [],
    tracesById: {},
    traceSummariesBySession: {},
    traceListStatusBySession: {},
    activeTraceId: null,
    settingsData: null,
    knowledgeData: null,
    knowledgeDoctorData: null,
    memoryData: null,
    memorySessionFilter: "",
    knowledgeSelection: {
      entityId: null,
      propertyId: null,
      relationId: null,
      overrideId: null,
      cardId: null,
      changeId: null,
    },
    memorySelection: {
      itemId: null,
      sourceItemId: null,
      compressionId: null,
    },
    recoveredChatsWorkspacePath: "",
    chatListStatus: { kind: "connecting", text: "Loading chats..." },
  };
}

function saveState() {
  localStorage.setItem(
    STORAGE_KEY,
    JSON.stringify({
      wsUrl: state.wsUrl,
      sessions: state.sessions,
      activeSessionId: state.activeSessionId,
      messagesBySession: state.messagesBySession,
    }),
  );
}

function newSessionId() {
  return `session-${randomId()}`;
}

function sortSessions() {
  state.sessions.sort((a, b) =>
    String(b.updatedAt || b.createdAt || "").localeCompare(String(a.updatedAt || a.createdAt || "")),
  );
}

function findSession(sessionId) {
  return state.sessions.find((item) => item.id === sessionId) || null;
}

function isSessionTraceEnabled(session) {
  if (!session) {
    return false;
  }
  return typeof session.traceEnabled === "boolean"
    ? session.traceEnabled
    : DEFAULT_TRACE_ENABLED;
}

function upsertSession(nextSession) {
  const existingIndex = state.sessions.findIndex((item) => item.id === nextSession.id);
  if (existingIndex >= 0) {
    state.sessions[existingIndex] = {
      ...state.sessions[existingIndex],
      ...nextSession,
      traceEnabled: isSessionTraceEnabled(
        typeof nextSession.traceEnabled === "boolean"
          ? nextSession
          : state.sessions[existingIndex],
      ),
    };
  } else {
    state.sessions.push({
      ...nextSession,
      traceEnabled: isSessionTraceEnabled(nextSession),
    });
  }
  sortSessions();
}

function setChatListStatus(kind, text) {
  state.chatListStatus = { kind, text };
  elements.chatListStatus.textContent = text;
  elements.chatListStatus.className = `status ${kind}`;
  elements.chatListStatus.title = state.recoveredChatsWorkspacePath || "";
}

function isSyntheticChatTitle(title) {
  return typeof title === "string" && /^Chat \d+$/.test(title);
}

function summarizeMessageText(text, fallback = "Untitled chat") {
  const normalized = String(text || "").replaceAll(/\s+/g, " ").trim();
  if (!normalized) {
    return fallback;
  }
  return normalized.length > 48 ? `${normalized.slice(0, 45)}...` : normalized;
}

function touchSessionFromMessage(sessionId, message) {
  const session = findSession(sessionId);
  if (!session) {
    return;
  }
  session.updatedAt = message.timestamp || new Date().toISOString();
  if (typeof message.text === "string" && message.text.trim()) {
    session.preview = summarizeMessageText(message.text, "");
    if (!session.title || isSyntheticChatTitle(session.title)) {
      session.title = summarizeMessageText(message.text);
    }
  }
  sortSessions();
}

function ensureSession(sessionId) {
  if (!state.messagesBySession[sessionId]) {
    state.messagesBySession[sessionId] = [];
  }
}

function removeSessionState(sessionId) {
  state.sessions = state.sessions.filter((session) => session.id !== sessionId);
  delete state.messagesBySession[sessionId];
  delete state.traceSummariesBySession[sessionId];
  delete state.traceListStatusBySession[sessionId];

  for (const [traceId, trace] of Object.entries(state.tracesById)) {
    if (trace?.session_key === sessionId) {
      delete state.tracesById[traceId];
    }
  }

  const activeTrace = state.activeTraceId ? state.tracesById[state.activeTraceId] : null;
  if (!activeTrace || activeTrace.session_key === sessionId) {
    state.activeTraceId = null;
  }
}

function createChat() {
  const nextIndex = state.sessions.length + 1;
  const sessionId = newSessionId();
  state.sessions.unshift({
    id: sessionId,
    title: `Chat ${nextIndex}`,
    createdAt: new Date().toISOString(),
    updatedAt: new Date().toISOString(),
    source: "local",
    loadedFromBackend: false,
    traceEnabled: DEFAULT_TRACE_ENABLED,
  });
  ensureSession(sessionId);
  state.activeSessionId = sessionId;
  state.activeTraceId = null;
  sortSessions();
  saveState();
  render();
  bindActiveSession();
}

function switchChat(sessionId) {
  state.activeSessionId = sessionId;
  state.activeTraceId = null;
  saveState();
  render();
  bindActiveSession();
  const session = findSession(sessionId);
  if (session && session.source === "recovered" && !session.loadedFromBackend) {
    loadRecoveredSession(sessionId).catch((error) => {
      setChatListStatus("disconnected", error.message || "Failed to load chat history.");
    });
  }
}

async function deleteSession(sessionId) {
  const session = findSession(sessionId);
  if (!session) {
    return;
  }

  const confirmed = window.confirm(
    `Delete chat "${session.title || sessionId}"?\n\nThis removes transcript history, session checkpoints, and saved traces for this session from the current workspace.`,
  );
  if (!confirmed) {
    return;
  }

  setChatListStatus("connecting", "Deleting chat...");
  try {
    const response = await fetch(`/debug/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) {
      throw new Error(`Failed to delete chat (${response.status})`);
    }
    await response.json();

    const deletingActive = state.activeSessionId === sessionId;
    removeSessionState(sessionId);
    sortSessions();
    saveState();

    if (!state.sessions.length) {
      createChat();
      setChatListStatus("connected", "Chat deleted.");
      return;
    }

    if (deletingActive) {
      switchChat(state.sessions[0].id);
    } else {
      render();
    }
    setChatListStatus("connected", "Chat deleted.");
  } catch (error) {
    setChatListStatus("disconnected", error.message || "Failed to delete chat.");
    render();
  }
}

function setConnectionState(kind, text) {
  elements.connectionState.textContent = text;
  elements.connectionState.className = `status ${kind}`;
  updateConnectionControls(kind);
}

function bindActiveSession() {
  if (!isSocketOpen() || !state.activeSessionId) {
    return;
  }
  ws.send(JSON.stringify(makeSessionStart(state.activeSessionId)));
}

function connect() {
  if (ws && ws.readyState === WebSocket.CONNECTING) {
    return;
  }
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.close();
  }

  state.wsUrl = elements.wsUrl.value.trim() || DEFAULT_WS_URL;
  saveState();
  setConnectionState("connecting", "Connecting...");

  ws = new WebSocket(state.wsUrl);

  ws.addEventListener("open", () => {
    setConnectionState("connected", "Connected");
    bindActiveSession();
  });

  ws.addEventListener("close", () => {
    for (const pending of pendingTraceRequests.values()) {
      pending.reject(new Error("WebSocket disconnected before trace response arrived."));
    }
    pendingTraceRequests.clear();
    setConnectionState("disconnected", "Disconnected");
  });

  ws.addEventListener("error", () => {
    setConnectionState("disconnected", "Connection error");
  });

  ws.addEventListener("message", (messageEvent) => {
    const event = parseEvent(messageEvent.data);
    handleEvent(event);
  });
}

function appendMessage(sessionId, message) {
  ensureSession(sessionId);
  const stored = {
    id: message.id || randomId("msg-"),
    timestamp: message.timestamp || new Date().toISOString(),
    ...message,
  };
  state.messagesBySession[sessionId].push(stored);
  if (stored.kind !== "progress") {
    touchSessionFromMessage(sessionId, stored);
  }
  saveState();
  renderTranscript();
}

function updateMessage(sessionId, predicate, updater) {
  const items = state.messagesBySession[sessionId] || [];
  let changed = false;
  state.messagesBySession[sessionId] = items.map((item) => {
    if (!predicate(item)) {
      return item;
    }
    changed = true;
    return updater(item);
  });
  if (changed) {
    saveState();
    renderTranscript();
  }
}

function handleEvent(event) {
  const sessionId = event.sessionId || state.activeSessionId;
  if (!sessionId) {
    return;
  }

  switch (event.eventType) {
    case "session.ack":
      return;
    case "message.accepted":
      updateMessage(
        sessionId,
        (item) => item.kind === "user" && item.turnId === event.turnId,
        (item) => ({ ...item, status: "accepted" }),
      );
      return;
    case "debug.trace.detail": {
      const requestId =
        typeof event.payload?.request_id === "string" ? event.payload.request_id : null;
      const pending = requestId ? pendingTraceRequests.get(requestId) : null;
      if (requestId) {
        pendingTraceRequests.delete(requestId);
      }
      if (event.payload?.found && event.payload?.trace && event.traceId) {
        state.tracesById[event.traceId] = event.payload.trace;
        upsertTraceSummary({
          trace_id: event.payload.trace.trace_id || event.traceId,
          turn_id: event.payload.trace.turn_id || null,
          session_key: event.payload.trace.session_key || event.sessionId || null,
          created_at: event.payload.trace.created_at || null,
          request_summary: event.payload.trace.request_summary || "",
          completed: Boolean(event.payload.trace.completed),
          error_count: Array.isArray(event.payload.trace.errors)
            ? event.payload.trace.errors.length
            : 0,
        });
      }
      if (pending) {
        pending.resolve(event.payload?.trace || null);
      }
      if (event.traceId && state.activeTraceId === event.traceId) {
        renderDebugPanel();
      }
      return;
    }
    case "progress": {
      const text = extractText(event);
      const existing = (state.messagesBySession[sessionId] || []).find(
        (item) => item.kind === "progress" && item.turnId === event.turnId,
      );
      if (existing) {
        updateMessage(
          sessionId,
          (item) => item.id === existing.id,
          (item) => ({ ...item, text }),
        );
      } else {
        appendMessage(sessionId, {
          kind: "progress",
          roleLabel: "progress",
          text,
          turnId: event.turnId,
          traceId: event.traceId,
        });
      }
      return;
    }
    case "assistant.final": {
      const transcription = event.metadata?.transcription;
      if (transcription) {
        updateMessage(
          sessionId,
          (item) => item.kind === "user" && item.turnId === event.turnId && Boolean(item.voiceAudioPath),
          (item) => ({ ...item, transcription }),
        );
      }
      appendMessage(sessionId, {
        kind: "assistant",
        roleLabel: "assistant",
        text: extractText(event),
        media: extractMedia(event),
        turnId: event.turnId,
        traceId: event.traceId,
      });
      saveState();
      renderTranscript();
      return;
    }
    case "turn.complete":
      saveState();
      renderTranscript();
      return;
    case "error":
      appendMessage(sessionId, {
        kind: "error",
        roleLabel: "error",
        text: extractText(event) || event.payload?.message || "Unknown error",
        turnId: event.turnId,
        traceId: event.traceId,
      });
      return;
    default:
      return;
  }
}

function renderChatList() {
  elements.chatList.innerHTML = "";
  for (const session of state.sessions) {
    const row = document.createElement("div");
    row.className = "chat-item-row";

    const button = document.createElement("button");
    button.className = `chat-item ${session.id === state.activeSessionId ? "active" : ""}`;
    button.type = "button";
    const title = document.createElement("span");
    title.className = "chat-item-title";
    title.textContent = session.title;
    button.appendChild(title);

    const meta = document.createElement("span");
    meta.className = "chat-item-meta";
    meta.textContent = session.preview || session.updatedAt || session.id;
    button.appendChild(meta);
    button.addEventListener("click", () => switchChat(session.id));

    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "button button-subtle icon-button chat-delete-btn";
    deleteBtn.setAttribute("aria-label", `Delete ${session.title}`);
    deleteBtn.setAttribute("title", "Delete chat");
    deleteBtn.innerHTML = `
      <svg class="icon-button-svg" viewBox="0 0 24 24" aria-hidden="true">
        <path
          d="M9 4h6l1 2h4v2H4V6h4l1-2Zm-2 6h2v8H7v-8Zm4 0h2v8h-2v-8Zm4 0h2v8h-2v-8Z"
          fill="currentColor"
        />
      </svg>
    `;
    deleteBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      deleteSession(session.id).catch((error) => {
        setChatListStatus("disconnected", error.message || "Failed to delete chat.");
        render();
      });
    });

    row.appendChild(button);
    row.appendChild(deleteBtn);
    elements.chatList.appendChild(row);
  }
}

function renderAttachmentPreview() {
  if (!state.pendingFiles.length) {
    elements.attachmentPreview.classList.add("hidden");
    elements.attachmentPreview.innerHTML = "";
    return;
  }

  elements.attachmentPreview.classList.remove("hidden");
  elements.attachmentPreview.innerHTML = "";
  for (const file of state.pendingFiles) {
    const chip = document.createElement("div");
    chip.className = "attachment-chip";
    chip.innerHTML = `
      <img src="${file.previewUrl}" alt="${file.name}" />
      <span>${file.name}</span>
    `;
    elements.attachmentPreview.appendChild(chip);
  }
}

function renderHeader() {
  const session = state.sessions.find((item) => item.id === state.activeSessionId);
  if (state.currentView !== "chat") {
    const isInspector = state.currentView === "inspector";
    elements.activeChatTitle.textContent = isInspector ? "Inspector" : "Settings";
    elements.activeChatMeta.textContent = "Read-only";
    elements.traceToggleBtn.disabled = true;
    elements.traceToggleBtn.classList.remove("active");
    elements.traceToggleLabel.textContent = "Trace Off";
    elements.traceToggleBtn.setAttribute("aria-label", "Trace toggle unavailable in inspector view");
    elements.traceToggleBtn.setAttribute("title", "Trace toggle unavailable in inspector view");
    elements.inspectBtn.classList.toggle("active", isInspector);
    elements.settingsBtn.setAttribute("aria-label", "Back to chat");
    elements.settingsBtn.setAttribute("title", "Back to chat");
    elements.settingsBtnIcon.innerHTML = `
      <path
        d="M14.5 5 7.5 12l7 7 1.4-1.4L10.3 12l5.6-5.6L14.5 5Z"
        fill="currentColor"
      />
    `;
    return;
  }
  elements.activeChatTitle.textContent = session ? session.title : "No chat selected";
  elements.activeChatMeta.textContent = session ? session.id : "";
  const traceEnabled = isSessionTraceEnabled(session);
  elements.traceToggleBtn.disabled = !session;
  elements.traceToggleBtn.classList.toggle("active", traceEnabled);
  elements.traceToggleLabel.textContent = traceEnabled ? "Trace On" : "Trace Off";
  elements.traceToggleBtn.setAttribute(
    "aria-label",
    traceEnabled ? "Disable trace for this chat" : "Enable trace for this chat",
  );
  elements.traceToggleBtn.setAttribute(
    "title",
    traceEnabled
      ? "Trace is enabled for future turns in this chat"
      : "Trace is disabled for future turns in this chat",
  );
  elements.inspectBtn.classList.remove("active");
  elements.settingsBtn.setAttribute("aria-label", "Settings");
  elements.settingsBtn.setAttribute("title", "Settings");
  elements.settingsBtnIcon.innerHTML = `
    <path
      d="M10.5 2h3l.6 2.4a7.8 7.8 0 0 1 1.9.8l2.1-1.2 2.1 2.1-1.2 2.1c.3.6.6 1.2.8 1.9L22 10.5v3l-2.4.6a7.8 7.8 0 0 1-.8 1.9l1.2 2.1-2.1 2.1-2.1-1.2c-.6.3-1.2.6-1.9.8L13.5 22h-3l-.6-2.4a7.8 7.8 0 0 1-1.9-.8l-2.1 1.2-2.1-2.1 1.2-2.1a7.8 7.8 0 0 1-.8-1.9L2 13.5v-3l2.4-.6c.2-.7.5-1.3.8-1.9L4 6l2.1-2.1 2.1 1.2c.6-.3 1.2-.6 1.9-.8L10.5 2Zm1.5 6.2A3.8 3.8 0 1 0 12 15.8a3.8 3.8 0 0 0 0-7.6Z"
      fill="currentColor"
    />
  `;
}

function toggleActiveSessionTrace() {
  const session = findSession(state.activeSessionId);
  if (!session) {
    return;
  }
  session.traceEnabled = !isSessionTraceEnabled(session);
  saveState();
  renderHeader();
}

function setSettingsStatus(kind, text) {
  elements.settingsStatus.textContent = text;
  elements.settingsStatus.className = `status ${kind}`;
}

function setKnowledgeStatus(kind, text) {
  elements.knowledgeStatus.textContent = text;
  elements.knowledgeStatus.className = `status ${kind}`;
}

function setMemoryStatus(kind, text) {
  elements.memoryStatus.textContent = text;
  elements.memoryStatus.className = `status ${kind}`;
}

function getDebugPanelSessionId() {
  const activeTrace = state.activeTraceId ? state.tracesById[state.activeTraceId] : null;
  return activeTrace?.session_key || state.activeSessionId || null;
}

function getTraceListStatus(sessionId) {
  return (
    state.traceListStatusBySession[sessionId] || {
      kind: "disconnected",
      text: "Recent traces not loaded.",
    }
  );
}

function setTraceListStatus(sessionId, kind, text) {
  if (!sessionId) {
    return;
  }
  state.traceListStatusBySession[sessionId] = { kind, text };
  renderDebugTraceNav();
}

function summarizeTraceListItem(item) {
  const summary = String(item?.request_summary || "").trim();
  if (!summary) {
    return "No request summary captured.";
  }
  return summary.length > 96 ? `${summary.slice(0, 93)}...` : summary;
}

function formatTraceTimestamp(value) {
  if (!value) {
    return "";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function upsertTraceSummary(summary) {
  if (!summary || typeof summary !== "object") {
    return;
  }
  const sessionId = typeof summary.session_key === "string" ? summary.session_key : null;
  const traceId = typeof summary.trace_id === "string" ? summary.trace_id : null;
  if (!sessionId || !traceId) {
    return;
  }

  const existing = Array.isArray(state.traceSummariesBySession[sessionId])
    ? [...state.traceSummariesBySession[sessionId]]
    : [];
  const index = existing.findIndex((item) => item.trace_id === traceId);
  if (index >= 0) {
    existing[index] = { ...existing[index], ...summary };
  } else {
    existing.push(summary);
  }
  existing.sort((a, b) =>
    String(a.created_at || "").localeCompare(String(b.created_at || "")),
  );
  state.traceSummariesBySession[sessionId] = existing;
}

async function loadRecentTraces(sessionId, { force = false } = {}) {
  if (!sessionId) {
    return [];
  }
  const cached = state.traceSummariesBySession[sessionId];
  if (!force && Array.isArray(cached)) {
    return cached;
  }

  setTraceListStatus(sessionId, "connecting", "Loading recent traces...");

  try {
    const endpoint = new URL("/debug/turn_traces", window.location.origin);
    endpoint.searchParams.set("session_key", sessionId);
    endpoint.searchParams.set("limit", "50");
    const response = await fetch(endpoint, {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) {
      throw new Error(`Failed to load recent traces (${response.status})`);
    }
    const payload = await response.json();
    const traces = Array.isArray(payload.traces) ? payload.traces : [];
    state.traceSummariesBySession[sessionId] = traces;
    setTraceListStatus(
      sessionId,
      "connected",
      traces.length
        ? `${traces.length} recent trace${traces.length === 1 ? "" : "s"}`
        : "No recent traces for this chat.",
    );
    return traces;
  } catch (error) {
    setTraceListStatus(
      sessionId,
      "disconnected",
      error.message || "Failed to load recent traces.",
    );
    throw error;
  }
}

function refreshActiveTraceList() {
  const sessionId = getDebugPanelSessionId();
  if (!sessionId) {
    return;
  }
  loadRecentTraces(sessionId, { force: true }).catch(() => {
    // status is already rendered via loadRecentTraces
  });
}

async function loadCompressionTraces(sessionId, { force = false } = {}) {
  if (!sessionId) return [];
  if (!force && Array.isArray(compressionTracesBySession[sessionId])) {
    return compressionTracesBySession[sessionId];
  }
  elements.debugCompressionStatus.textContent = "Loading...";
  elements.debugCompressionStatus.className = "status connecting";
  try {
    const endpoint = new URL("/debug/compression_traces", window.location.origin);
    endpoint.searchParams.set("session_key", sessionId);
    endpoint.searchParams.set("limit", "20");
    const response = await fetch(endpoint, {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = await response.json();
    const traces = Array.isArray(payload.traces) ? payload.traces : [];
    compressionTracesBySession[sessionId] = traces;
    elements.debugCompressionStatus.textContent = traces.length
      ? `${traces.length} compression run${traces.length === 1 ? "" : "s"}`
      : "No compression runs for this session.";
    elements.debugCompressionStatus.className = "status connected";
    return traces;
  } catch (err) {
    elements.debugCompressionStatus.textContent = err.message || "Failed to load.";
    elements.debugCompressionStatus.className = "status disconnected";
    return [];
  }
}

async function loadCompressionTraceDetail(sessionId, compressionId) {
  const key = `${sessionId}::${compressionId}`;
  if (compressionTraceDetailById[key]) return compressionTraceDetailById[key];
  try {
    const endpoint = new URL("/debug/compression_traces/detail", window.location.origin);
    endpoint.searchParams.set("session_key", sessionId);
    endpoint.searchParams.set("compression_id", compressionId);
    const response = await fetch(endpoint, {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = await response.json();
    if (payload.found && payload.trace) {
      compressionTraceDetailById[key] = payload.trace;
      return payload.trace;
    }
    return null;
  } catch {
    return null;
  }
}

async function renderCompressionSection(sessionId, force = false) {
  if (!sessionId) {
    elements.debugCompressionDivider.classList.add("hidden");
    elements.debugCompressionSection.classList.add("hidden");
    return;
  }
  elements.debugCompressionDivider.classList.remove("hidden");
  elements.debugCompressionSection.classList.remove("hidden");

  const traces = await loadCompressionTraces(sessionId, { force });
  elements.debugCompressionList.innerHTML = "";

  if (!traces.length) return;

  for (const summary of [...traces].reverse()) {
    const id = summary.compression_id;
    const row = document.createElement("div");
    row.className = "compression-trace-row";

    const date = typeof summary.started_at === "string" ? summary.started_at.slice(0, 16).replace("T", " ") : "?";
    const ok = summary.success ? "✓" : "✗";
    const okClass = summary.success ? "ok" : "err";
    const items = typeof summary.produced_item_count === "number" ? summary.produced_item_count : "?";
    const turns = typeof summary.target_turn_count === "number" ? summary.target_turn_count : "?";
    const ms = typeof summary.latency_ms === "number" ? `${Math.round(summary.latency_ms)}ms` : "";

    row.innerHTML = `<span class="compression-trace-status ${okClass}">${ok}</span><span class="compression-trace-label">${date} &nbsp; ${turns}→${items} items &nbsp; ${ms}</span>`;

    row.addEventListener("click", async () => {
      const already = row.nextElementSibling?.classList.contains("compression-trace-detail");
      elements.debugCompressionList.querySelectorAll(".compression-trace-detail").forEach((el) => el.remove());
      elements.debugCompressionList.querySelectorAll(".compression-trace-row").forEach((el) => el.classList.remove("active"));
      if (already) return;
      row.classList.add("active");
      const detail = document.createElement("div");
      detail.className = "compression-trace-detail";
      detail.textContent = "Loading…";
      row.after(detail);
      const data = await loadCompressionTraceDetail(sessionId, id);
      detail.textContent = "";
      if (data) {
        detail.appendChild(renderDebugObject(data));
      } else {
        detail.textContent = "Detail not found.";
      }
    });

    elements.debugCompressionList.appendChild(row);
  }
}

function renderDebugTraceNav() {
  const sessionId = getDebugPanelSessionId();
  if (!state.activeTraceId || !sessionId) {
    elements.debugTraceNav.classList.add("hidden");
    elements.debugTraceDivider.classList.add("hidden");
    elements.debugTraceSelect.innerHTML = "";
    elements.debugTraceSelect.disabled = true;
    elements.debugTraceListStatus.textContent = "Recent traces not loaded.";
    elements.debugTraceListStatus.className = "status disconnected";
    return;
  }

  elements.debugTraceNav.classList.remove("hidden");
  elements.debugTraceDivider.classList.remove("hidden");
  const status = getTraceListStatus(sessionId);
  elements.debugTraceListStatus.textContent = status.text;
  elements.debugTraceListStatus.className = `status ${status.kind}`;
  elements.debugTraceSelect.innerHTML = "";

  const summaries = Array.isArray(state.traceSummariesBySession[sessionId])
    ? state.traceSummariesBySession[sessionId]
    : [];
  if (!summaries.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "Open a turn trace to populate recent history";
    elements.debugTraceSelect.appendChild(option);
    elements.debugTraceSelect.disabled = true;
    return;
  }

  elements.debugTraceSelect.disabled = false;
  for (const item of summaries) {
    const traceId = typeof item.trace_id === "string" ? item.trace_id : null;
    if (!traceId) {
      continue;
    }
    const option = document.createElement("option");
    option.value = traceId;
    option.selected = traceId === state.activeTraceId;
    option.textContent = formatTraceSelectLabel(item);
    elements.debugTraceSelect.appendChild(option);
  }
}

function formatTraceSelectTurn(value) {
  if (!value) {
    return "";
  }
  const text = String(value);
  if (text.startsWith("turn-") && text.length > 13) {
    return text.slice(0, 13);
  }
  return text.length > 13 ? `${text.slice(0, 13)}...` : text;
}

function formatTraceSelectLabel(item) {
  const parts = [];
  const time = formatTraceTimestamp(item.created_at);
  if (time) {
    parts.push(time);
  }
  const turn = formatTraceSelectTurn(item.turn_id || item.trace_id || "");
  if (turn) {
    parts.push(turn);
  }
  const summary = summarizeTraceListItem(item);
  if (summary) {
    parts.push(summary);
  }
  const label = parts.join(" · ");
  return label.length > 100 ? `${label.slice(0, 97)}...` : label;
}

function setDebugSelectionMeta(sessionKey, turnId, traceId) {
  elements.debugSessionMeta.textContent = `session: ${sessionKey || "-"}`;
  elements.debugTurnMeta.textContent = `turn: ${turnId || "-"}`;
  elements.debugTraceMeta.textContent = `trace: ${traceId || "-"}`;
}

function showDebugPanelNote(message, kind = "neutral") {
  elements.debugContent.innerHTML = "";
  if (!message) {
    return;
  }
  const note = document.createElement("p");
  note.className = `debug-panel-note${kind === "error" ? " error" : ""}`;
  note.textContent = message;
  elements.debugContent.appendChild(note);
}

function formatDebugLabel(value) {
  return String(value).replaceAll("_", " ");
}

function createDebugJsonBlock(value) {
  const pre = document.createElement("pre");
  pre.className = "debug-code";
  pre.textContent = JSON.stringify(value, null, 2);
  return pre;
}

function createDebugStringBlock(value) {
  const pre = document.createElement("pre");
  pre.className = "debug-string-block";
  pre.textContent = value;
  return pre;
}

function createDebugInlineText(value) {
  const span = document.createElement("span");
  span.className = "debug-inline-text";
  span.textContent = value;
  return span;
}

function createDebugScalar(value) {
  const code = document.createElement("code");
  code.className = "debug-inline-code";
  code.textContent = value === null ? "null" : String(value);
  return code;
}

function isMessageLike(value) {
  return Boolean(
    value &&
      typeof value === "object" &&
      typeof value.role === "string" &&
      ("content" in value || "tool_calls" in value || "metadata" in value),
  );
}

function renderDebugMessageCard(message) {
  const card = document.createElement("details");
  card.className = "debug-message-card";

  const header = document.createElement("summary");
  header.className = "debug-message-header";

  const role = document.createElement("span");
  role.className = `debug-role-badge role-${message.role || "unknown"}`;
  role.textContent = message.role || "unknown";
  header.appendChild(role);

  if (typeof message.message_id === "string" && message.message_id) {
    const id = document.createElement("code");
    id.className = "debug-message-id";
    id.textContent = message.message_id;
    header.appendChild(id);
  }

  const preview = document.createElement("span");
  preview.className = "debug-message-preview";
  if (typeof message.content === "string" && message.content.trim()) {
    const normalized = message.content.replaceAll(/\s+/g, " ").trim();
    preview.textContent = normalized.length > 96 ? `${normalized.slice(0, 96)}...` : normalized;
  } else if (Array.isArray(message.tool_calls) && message.tool_calls.length) {
    preview.textContent = `${message.tool_calls.length} tool call${
      message.tool_calls.length === 1 ? "" : "s"
    }`;
  } else if (message.metadata && Object.keys(message.metadata).length) {
    preview.textContent = "metadata";
  } else {
    preview.textContent = "details";
  }
  header.appendChild(preview);

  card.appendChild(header);

  const body = document.createElement("div");
  body.className = "debug-message-body";

  if (typeof message.content === "string" && message.content) {
    body.appendChild(createDebugStringBlock(message.content));
  }

  if (Array.isArray(message.content) && message.content.length) {
    const contentJson = document.createElement("div");
    contentJson.className = "debug-subsection";
    const title = document.createElement("div");
    title.className = "debug-subsection-title";
    title.textContent = "content blocks";
    contentJson.appendChild(title);
    contentJson.appendChild(createDebugJsonBlock(message.content));
    body.appendChild(contentJson);
  }

  if (Array.isArray(message.tool_calls) && message.tool_calls.length) {
    const tools = document.createElement("div");
    tools.className = "debug-subsection";
    const title = document.createElement("div");
    title.className = "debug-subsection-title";
    title.textContent = "tool calls";
    tools.appendChild(title);
    tools.appendChild(createDebugJsonBlock(message.tool_calls));
    body.appendChild(tools);
  }

  if (message.metadata && Object.keys(message.metadata).length) {
    const meta = document.createElement("div");
    meta.className = "debug-subsection";
    const title = document.createElement("div");
    title.className = "debug-subsection-title";
    title.textContent = "metadata";
    meta.appendChild(title);
    meta.appendChild(createDebugJsonBlock(message.metadata));
    body.appendChild(meta);
  }

  const remainder = { ...message };
  delete remainder.role;
  delete remainder.content;
  delete remainder.message_id;
  delete remainder.tool_calls;
  delete remainder.metadata;
  if (Object.keys(remainder).length) {
    const extra = document.createElement("div");
    extra.className = "debug-subsection";
    const title = document.createElement("div");
    title.className = "debug-subsection-title";
    title.textContent = "extra";
    extra.appendChild(title);
    extra.appendChild(createDebugJsonBlock(remainder));
    body.appendChild(extra);
  }

  card.appendChild(body);

  return card;
}

function renderDebugMessageList(messages) {
  const wrapper = document.createElement("div");
  wrapper.className = "debug-message-list";
  for (const message of messages) {
    wrapper.appendChild(renderDebugMessageCard(message));
  }
  return wrapper;
}

function isComplexDebugValue(value) {
  if (typeof value === "string") {
    return value.length > 120 || value.includes("\n");
  }
  if (Array.isArray(value)) {
    return value.length > 0;
  }
  return Boolean(value && typeof value === "object" && Object.keys(value).length);
}

function renderDebugFieldValue(value, key, depth = 0) {
  if (typeof value === "string") {
    if (!value.includes("\n") && value.length <= 160) {
      return createDebugInlineText(value);
    }
    return createDebugStringBlock(value);
  }
  if (typeof value === "number" || typeof value === "boolean" || value === null) {
    return createDebugScalar(value);
  }
  if (Array.isArray(value)) {
    if (!value.length) {
      return createDebugScalar("[]");
    }
    if (value.every(isMessageLike)) {
      return renderDebugMessageList(value);
    }
    if (value.every((item) => typeof item === "string")) {
      const list = document.createElement("ul");
      list.className = "debug-list";
      for (const item of value) {
        const li = document.createElement("li");
        li.appendChild(createDebugStringBlock(item));
        list.appendChild(li);
      }
      return list;
    }
    if (depth >= 1) {
      return createDebugJsonBlock(value);
    }
    const container = document.createElement("div");
    container.className = "debug-array";
    value.forEach((item, index) => {
      const row = document.createElement("div");
      row.className = "debug-array-item";
      const label = document.createElement("div");
      label.className = "debug-field-label";
      label.textContent = `${formatDebugLabel(key || "item")} ${index + 1}`;
      row.appendChild(label);
      row.appendChild(renderDebugFieldValue(item, `${key || "item"}_${index}`, depth + 1));
      container.appendChild(row);
    });
    return container;
  }
  if (value && typeof value === "object") {
    if (isMessageLike(value)) {
      return renderDebugMessageCard(value);
    }
    if (depth >= 2) {
      return createDebugJsonBlock(value);
    }
    return renderDebugObject(value, depth + 1);
  }
  return createDebugScalar(String(value));
}

function renderDebugObject(payload, depth = 0, options = {}) {
  const container = document.createElement("div");
  container.className = "debug-object";
  for (const [key, value] of Object.entries(payload || {})) {
    const labelText = options.labelOverrides?.[key] || formatDebugLabel(key);
    const descriptionText = options.descriptionOverrides?.[key] || "";
    const shouldCollapse =
      depth === 0 && options.collapsibleTopLevelFields && isComplexDebugValue(value);

    if (shouldCollapse) {
      const details = document.createElement("details");
      details.className = "debug-field debug-field-fold";
      details.open = Boolean(options.openTopLevelFields);

      const summary = document.createElement("summary");
      summary.className = "debug-field-summary";
      summary.textContent = labelText;
      details.appendChild(summary);

      if (descriptionText) {
        const description = document.createElement("p");
        description.className = "debug-field-description";
        description.textContent = descriptionText;
        details.appendChild(description);
      }

      const valueNode = document.createElement("div");
      valueNode.className = "debug-field-value";
      valueNode.appendChild(renderDebugFieldValue(value, key, depth));
      details.appendChild(valueNode);

      container.appendChild(details);
      continue;
    }

    const row = document.createElement("div");
    row.className = "debug-field";

    const label = document.createElement("div");
    label.className = "debug-field-label";
    label.textContent = labelText;
    row.appendChild(label);

    if (descriptionText) {
      const description = document.createElement("p");
      description.className = "debug-field-description";
      description.textContent = descriptionText;
      row.appendChild(description);
    }

    const valueNode = document.createElement("div");
    valueNode.className = "debug-field-value";
    valueNode.appendChild(renderDebugFieldValue(value, key, depth));
    row.appendChild(valueNode);

    container.appendChild(row);
  }
  if (!container.children.length) {
    container.appendChild(createDebugScalar("{}"));
  }
  return container;
}

function formatBudgetNumber(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "-";
  }
  return new Intl.NumberFormat().format(Math.round(value));
}

function formatBudgetPercent(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "-";
  }
  return `${(value * 100).toFixed(1)}%`;
}

function asFiniteNumber(value) {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) {
      return parsed;
    }
  }
  return undefined;
}

function readPath(obj, path) {
  let current = obj;
  for (const part of path) {
    if (!current || typeof current !== "object" || !(part in current)) {
      return undefined;
    }
    current = current[part];
  }
  return current;
}

function firstNumber(obj, paths) {
  if (!obj || typeof obj !== "object") {
    return undefined;
  }
  for (const path of paths) {
    const value = asFiniteNumber(readPath(obj, path));
    if (value !== undefined) {
      return value;
    }
  }
  return undefined;
}

function extractUsageMetrics(usage = {}, normalizedUsage = {}) {
  const promptTokens =
    firstNumber(normalizedUsage, [["prompt_tokens"], ["input_tokens"]]) ??
    firstNumber(usage, [
      ["prompt_tokens"],
      ["input_tokens"],
      ["prompt_token_count"],
      ["promptTokenCount"],
      ["usage_metadata", "prompt_token_count"],
      ["usageMetadata", "promptTokenCount"],
    ]);
  const completionTokens =
    firstNumber(normalizedUsage, [["completion_tokens"], ["output_tokens"]]) ??
    firstNumber(usage, [
      ["completion_tokens"],
      ["output_tokens"],
      ["candidates_token_count"],
      ["candidatesTokenCount"],
      ["usage_metadata", "candidates_token_count"],
      ["usageMetadata", "candidatesTokenCount"],
    ]);
  const totalTokens =
    firstNumber(normalizedUsage, [["total_tokens"]]) ??
    firstNumber(usage, [
      ["total_tokens"],
      ["total_token_count"],
      ["totalTokenCount"],
      ["usage_metadata", "total_token_count"],
      ["usageMetadata", "totalTokenCount"],
    ]);
  const cacheReadInputTokens =
    firstNumber(normalizedUsage, [["cache_read_input_tokens"]]) ??
    firstNumber(usage, [
      ["cache_read_input_tokens"],
      ["cacheReadInputTokens"],
    ]);
  const cacheCreationInputTokens =
    firstNumber(normalizedUsage, [["cache_creation_input_tokens"]]) ??
    firstNumber(usage, [
      ["cache_creation_input_tokens"],
      ["cacheCreationInputTokens"],
    ]);
  const cachedTokens =
    firstNumber(normalizedUsage, [["cached_tokens"]]) ??
    firstNumber(usage, [
      ["cached_tokens"],
      ["prompt_tokens_details", "cached_tokens"],
      ["promptTokensDetails", "cachedTokens"],
      ["cached_content_token_count"],
      ["cachedContentTokenCount"],
      ["usage_metadata", "cached_content_token_count"],
      ["usageMetadata", "cachedContentTokenCount"],
    ]) ??
    cacheReadInputTokens;
  const uncachedPromptTokens =
    firstNumber(normalizedUsage, [["uncached_prompt_tokens"]]) ??
    (promptTokens !== undefined && cachedTokens !== undefined
      ? Math.max(promptTokens - cachedTokens, 0)
      : undefined);
  const cacheHitRatio =
    firstNumber(normalizedUsage, [["cache_hit_ratio"]]) ??
    (promptTokens !== undefined && promptTokens > 0 && cachedTokens !== undefined
      ? cachedTokens / promptTokens
      : undefined);

  return {
    promptTokens,
    completionTokens,
    totalTokens,
    cachedTokens,
    uncachedPromptTokens,
    cacheHitRatio,
    cacheReadInputTokens,
    cacheCreationInputTokens,
  };
}

function formatLatencyMs(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "-";
  }
  if (value >= 1000) {
    return `${(value / 1000).toFixed(2)}s`;
  }
  return `${Math.round(value)}ms`;
}

const providerCallMetricHelp = {
  Latency: "Elapsed time from sending this model request to receiving its response.",
  Prompt:
    "Input tokens sent to the model, including system prompt, history, current message, memory, skills, and tool schemas.",
  Cached:
    "Input tokens served from the provider prompt/context cache when the provider reports this metric.",
  "Cache write":
    "Input tokens written into an explicit prompt/context cache, mostly reported by providers with manual cache controls.",
  Uncached:
    "Prompt tokens not reported as cache hits; usually Prompt minus Cached.",
  "Cache hit":
    "Cached input tokens divided by total prompt tokens for this provider call.",
  Completion: "Output tokens generated by the model, including text or tool-call JSON.",
  Total: "Total tokens for this provider call, usually Prompt + Completion.",
  Tools: "Number of tools advertised to the model in this request.",
  "Tool calls": "Number of tool calls the model actually requested in this provider call.",
};

const promptBudgetMetricHelp = {
  "Prompt tokens": "Actual input tokens reported by the provider.",
  Estimated: "Input tokens estimated by nanobot from characters and content type.",
  Unattributed:
    "Actual prompt tokens minus estimated attributed components; usually provider framing overhead or estimation error.",
  Completion: providerCallMetricHelp.Completion,
};

const promptComponentHelp = [
  [
    "tool_schemas",
    "JSON function schemas for all tools advertised to the model on this provider call.",
  ],
  ["system.base", "nanobot's core identity, runtime, and baseline behavior instructions."],
  [
    "system.profile",
    "Bootstrap/profile instructions loaded from AGENTS.md and related local guidance.",
  ],
  [
    "system.memory.l2",
    "Retrieved long-term or abstract memory added to the system prompt for this turn.",
  ],
  [
    "system.reference.snippets",
    "Exact reference snippets selected during preflight for grounded answers.",
  ],
  [
    "system.reference.status",
    "A grounding status note when exact references were needed but not found.",
  ],
  [
    "system.skills.active",
    "Always-on skill instructions loaded directly into the system prompt.",
  ],
  [
    "system.skills.list",
    "The available skill catalog and instructions for loading a skill with read_skill.",
  ],
  ["history.l1.user", "Recent user messages carried forward from session history."],
  [
    "history.l1.assistant",
    "Recent assistant replies carried forward from session history.",
  ],
  [
    "history.l1.tool_calls",
    "Assistant tool-call requests from recent session history.",
  ],
  [
    "history.l1.tool_results",
    "Tool outputs from recent session history; often the biggest history component.",
  ],
  [
    "current.runtime_context",
    "Current turn metadata such as time, timezone, location, channel, and chat id.",
  ],
  ["current.user", "The current user's message after runtime context is separated out."],
  ["current.media", "Current turn media attachments; image tokens are not char-estimated."],
  [
    "current.tool_calls",
    "Tool-call requests produced earlier in this same ReAct turn.",
  ],
  [
    "current.tool_results",
    "Tool outputs already appended earlier in this same ReAct turn.",
  ],
  ["current.assistant", "Assistant text already appended in this same turn."],
  ["system.", "System prompt section."],
  ["history.l1.", "Recent persisted session history included in the prompt."],
  ["current.", "Messages and metadata from the current in-flight turn."],
];

function getPromptComponentHelp(name) {
  const componentName = String(name || "");
  const match = promptComponentHelp.find(
    ([key]) => componentName === key || (key.endsWith(".") && componentName.startsWith(key)),
  );
  return match ? match[1] : "Prompt component included in this provider call.";
}

function renderPromptComponentName(name) {
  const code = document.createElement("code");
  code.className = "debug-inline-code prompt-component-name ui-tooltip";
  code.textContent = name || "-";
  const tooltip = getPromptComponentHelp(name);
  code.dataset.tooltip = tooltip;
  code.title = tooltip;
  code.tabIndex = 0;
  code.setAttribute("aria-label", `${name || "component"}: ${tooltip}`);
  return code;
}

function renderPromptBudgetMetric(label, value, tooltip = "") {
  const item = document.createElement("div");
  item.className = "prompt-budget-metric";

  const labelNode = document.createElement("span");
  labelNode.className = "prompt-budget-metric-label";
  labelNode.textContent = label;
  if (tooltip) {
    labelNode.classList.add("ui-tooltip");
    labelNode.dataset.tooltip = tooltip;
    labelNode.title = tooltip;
    labelNode.tabIndex = 0;
  }
  item.appendChild(labelNode);

  const valueNode = document.createElement("strong");
  valueNode.className = "prompt-budget-metric-value";
  valueNode.textContent = value;
  item.appendChild(valueNode);

  return item;
}

function renderPromptBudgetTable(components) {
  const tableWrap = document.createElement("div");
  tableWrap.className =
    "prompt-budget-table-wrap prompt-budget-table-wrap--flush";

  const table = document.createElement("table");
  table.className = "prompt-budget-table";

  const thead = document.createElement("thead");
  const header = document.createElement("tr");
  for (const label of ["Component", "Tokens", "%", "Chars", "Msgs"]) {
    const th = document.createElement("th");
    th.textContent = label;
    header.appendChild(th);
  }
  thead.appendChild(header);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  const rows = [...(components || [])].sort(
    (a, b) => (b.estimated_tokens || 0) - (a.estimated_tokens || 0),
  );
  for (const component of rows) {
    const tr = document.createElement("tr");
    const cells = [
      formatBudgetNumber(component.estimated_tokens),
      formatBudgetPercent(component.percent ?? component.percent_estimated),
      formatBudgetNumber(component.chars),
      formatBudgetNumber(component.message_count),
    ];
    const nameCell = document.createElement("th");
    nameCell.scope = "row";
    nameCell.appendChild(renderPromptComponentName(component.name));
    tr.appendChild(nameCell);
    cells.forEach((value) => {
      const cell = document.createElement("td");
      cell.textContent = value;
      tr.appendChild(cell);
    });
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  tableWrap.appendChild(table);
  return tableWrap;
}

function renderPromptBudgetToolSchemas(components) {
  const toolComponent = (components || []).find(
    (component) => component && component.name === "tool_schemas",
  );
  const tools = toolComponent?.metadata?.tools;
  if (!Array.isArray(tools) || !tools.length) {
    return null;
  }

  const details = document.createElement("details");
  details.className = "prompt-budget-tool-schemas";

  const summary = document.createElement("summary");
  summary.textContent = `Tool schemas (${tools.length})`;
  details.appendChild(summary);

  const tableWrap = document.createElement("div");
  tableWrap.className = "prompt-budget-table-wrap";

  const table = document.createElement("table");
  table.className = "prompt-budget-table prompt-budget-tool-table";

  const thead = document.createElement("thead");
  const header = document.createElement("tr");
  for (const label of ["Tool", "Tokens", "Chars", "Desc", "Params", "Preview"]) {
    const th = document.createElement("th");
    th.textContent = label;
    header.appendChild(th);
  }
  thead.appendChild(header);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  const rows = [...tools].sort(
    (a, b) => (b.estimated_tokens || 0) - (a.estimated_tokens || 0),
  );
  for (const tool of rows) {
    const tr = document.createElement("tr");
    const cells = [
      tool.name || "-",
      formatBudgetNumber(tool.estimated_tokens),
      formatBudgetNumber(tool.chars),
      formatBudgetNumber(tool.description_chars),
      formatBudgetNumber(tool.parameter_chars),
      tool.description_preview || "",
    ];
    cells.forEach((value, index) => {
      const cell = document.createElement(index === 0 ? "th" : "td");
      cell.textContent = value;
      if (index === 0) {
        cell.scope = "row";
      }
      tr.appendChild(cell);
    });
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  tableWrap.appendChild(table);
  details.appendChild(tableWrap);

  return details;
}

function renderPromptBudgetTopMessages(messages) {
  if (!Array.isArray(messages) || !messages.length) {
    return null;
  }

  const details = document.createElement("details");
  details.className = "prompt-budget-top";

  const summary = document.createElement("summary");
  summary.textContent = "Top messages";
  details.appendChild(summary);

  const list = document.createElement("ol");
  list.className = "prompt-budget-top-list";
  for (const message of messages) {
    const item = document.createElement("li");
    const messageDetails = document.createElement("details");
    messageDetails.className = "prompt-budget-top-message";

    const messageSummary = document.createElement("summary");
    messageSummary.appendChild(renderPromptComponentName(message.component || "component"));
    messageSummary.appendChild(
      document.createTextNode(` ${formatBudgetNumber(message.chars)} chars`),
    );
    if (message.message_id) {
      messageSummary.appendChild(document.createTextNode(" "));
      const id = document.createElement("code");
      id.className = "debug-inline-code";
      id.textContent = message.message_id;
      messageSummary.appendChild(id);
    }
    messageDetails.appendChild(messageSummary);

    const messageText = message.text || message.preview;
    if (messageText) {
      const preview = document.createElement("div");
      preview.className = "prompt-budget-preview";
      preview.textContent = messageText;
      messageDetails.appendChild(preview);
    }
    item.appendChild(messageDetails);
    list.appendChild(item);
  }
  details.appendChild(list);
  return details;
}

function renderPromptBudgetContents(budget) {
  const wrapper = document.createElement("div");
  wrapper.className = "prompt-budget-contents";

  if (!budget || typeof budget !== "object") {
    const empty = document.createElement("p");
    empty.className = "debug-panel-note";
    empty.textContent =
      "No prompt budget was recorded for this provider call.";
    wrapper.appendChild(empty);
    return wrapper;
  }

  const metrics = document.createElement("div");
  metrics.className = "prompt-budget-metrics";
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Prompt tokens",
      formatBudgetNumber(budget.provider_prompt_tokens),
      promptBudgetMetricHelp["Prompt tokens"],
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Estimated",
      formatBudgetNumber(budget.estimated_prompt_tokens),
      promptBudgetMetricHelp.Estimated,
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Unattributed",
      formatBudgetNumber(budget.unattributed_tokens),
      promptBudgetMetricHelp.Unattributed,
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Completion",
      formatBudgetNumber(budget.provider_completion_tokens),
      promptBudgetMetricHelp.Completion,
    ),
  );
  wrapper.appendChild(metrics);

  if (Array.isArray(budget.components) && budget.components.length) {
    wrapper.appendChild(renderPromptBudgetTable(budget.components));
  }

  const toolSchemas = renderPromptBudgetToolSchemas(budget.components);
  if (toolSchemas) {
    wrapper.appendChild(toolSchemas);
  }

  const topMessages = renderPromptBudgetTopMessages(budget.top_messages);
  if (topMessages) {
    wrapper.appendChild(topMessages);
  }

  if (Array.isArray(budget.warnings) && budget.warnings.length) {
    const warnings = document.createElement("ul");
    warnings.className = "prompt-budget-warnings";
    for (const warning of budget.warnings) {
      const item = document.createElement("li");
      item.textContent = warning;
      warnings.appendChild(item);
    }
    wrapper.appendChild(warnings);
  }

  return wrapper;
}

function renderProviderPayload(payload) {
  const messages = payload?.new_messages;
  if (!Array.isArray(messages)) {
    return null;
  }

  const details = document.createElement("details");
  details.className = "provider-call-payload";

  const summary = document.createElement("summary");
  const count = payload.new_message_count ?? messages.length;
  summary.textContent = `Messages added this call (${count})`;
  details.appendChild(summary);

  const description = document.createElement("p");
  description.className = "provider-call-payload-note";
  if (!messages.length) {
    description.textContent =
      "No new messages this call — same as the assembled context above.";
    details.appendChild(description);
    return details;
  }
  description.textContent =
    "Tool steps appended this ReAct iteration. Full prompt = assembled context + each call's additions.";
  details.appendChild(description);
  details.appendChild(renderDebugMessageList(messages));
  return details;
}

function renderProviderUsageDetails(usage, normalizedUsage) {
  const hasUsage = usage && typeof usage === "object" && Object.keys(usage).length;
  const hasNormalized =
    normalizedUsage &&
    typeof normalizedUsage === "object" &&
    Object.keys(normalizedUsage).length;
  if (!hasUsage && !hasNormalized) {
    return null;
  }

  const details = document.createElement("details");
  details.className = "provider-call-usage";

  const summary = document.createElement("summary");
  summary.textContent = "Usage details";
  details.appendChild(summary);

  details.appendChild(
    createDebugJsonBlock({
      normalized: normalizedUsage || {},
      raw: usage || {},
    }),
  );
  return details;
}

function renderProviderCallCard(call, index) {
  const details = document.createElement("details");
  details.className = "provider-call-card";
  details.open = index === 0;

  const summary = document.createElement("summary");
  summary.className = "provider-call-summary";

  const title = document.createElement("span");
  title.className = "provider-call-title";
  title.textContent = `Provider call ${call.iteration || index + 1}`;
  summary.appendChild(title);

  const meta = document.createElement("span");
  meta.className = "provider-call-meta";
  meta.textContent = [
    call.provider,
    call.model,
    call.finish_reason ? `finish=${call.finish_reason}` : "",
    `latency=${formatLatencyMs(call.latency_ms)}`,
  ]
    .filter(Boolean)
    .join(" / ");
  summary.appendChild(meta);
  details.appendChild(summary);

  const body = document.createElement("div");
  body.className = "provider-call-body";

  const usage = call.usage || {};
  const normalizedUsage = call.usage_normalized || {};
  const usageMetrics = extractUsageMetrics(usage, normalizedUsage);
  const metrics = document.createElement("div");
  metrics.className = "provider-call-metrics";
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Latency",
      formatLatencyMs(call.latency_ms),
      providerCallMetricHelp.Latency,
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Prompt",
      formatBudgetNumber(usageMetrics.promptTokens),
      providerCallMetricHelp.Prompt,
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Cached",
      formatBudgetNumber(usageMetrics.cachedTokens),
      providerCallMetricHelp.Cached,
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Cache write",
      formatBudgetNumber(usageMetrics.cacheCreationInputTokens),
      providerCallMetricHelp["Cache write"],
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Uncached",
      formatBudgetNumber(usageMetrics.uncachedPromptTokens),
      providerCallMetricHelp.Uncached,
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Cache hit",
      formatBudgetPercent(usageMetrics.cacheHitRatio),
      providerCallMetricHelp["Cache hit"],
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Completion",
      formatBudgetNumber(usageMetrics.completionTokens),
      providerCallMetricHelp.Completion,
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Total",
      formatBudgetNumber(usageMetrics.totalTokens),
      providerCallMetricHelp.Total,
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Tools",
      formatBudgetNumber(call.tool_count),
      providerCallMetricHelp.Tools,
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Tool calls",
      formatBudgetNumber(call.tool_call_count),
      providerCallMetricHelp["Tool calls"],
    ),
  );
  body.appendChild(metrics);

  const usageDetails = renderProviderUsageDetails(usage, normalizedUsage);
  if (usageDetails) {
    body.appendChild(usageDetails);
  }

  if (Array.isArray(call.tool_call_names) && call.tool_call_names.length) {
    const tools = document.createElement("div");
    tools.className = "provider-call-tool-names";
    tools.textContent = `Tool calls: ${call.tool_call_names.join(", ")}`;
    body.appendChild(tools);
  }

  if (call.content_preview) {
    const preview = document.createElement("div");
    preview.className = "provider-call-content-preview";
    preview.textContent = call.content_preview;
    body.appendChild(preview);
  }

  const providerPayload = renderProviderPayload(call.provider_payload);
  if (providerPayload) {
    body.appendChild(providerPayload);
  }

  const budgetTitle = document.createElement("h5");
  budgetTitle.className = "provider-call-subtitle";
  budgetTitle.textContent = "Prompt budget";
  body.appendChild(budgetTitle);
  body.appendChild(renderPromptBudgetContents(call.prompt_budget));

  const raw = { ...call };
  delete raw.prompt_budget;
  const rawDetails = document.createElement("details");
  rawDetails.className = "provider-call-raw";
  const rawSummary = document.createElement("summary");
  rawSummary.textContent = "Call fields";
  rawDetails.appendChild(rawSummary);
  rawDetails.appendChild(createDebugJsonBlock(raw));
  body.appendChild(rawDetails);

  details.appendChild(body);
  return details;
}

function renderProviderCalls(providerCalls) {
  const wrapper = document.createElement("div");
  wrapper.className = "provider-call-list";

  const calls = Array.isArray(providerCalls) ? providerCalls.filter(Boolean) : [];
  if (!calls.length) {
    const empty = document.createElement("p");
    empty.className = "debug-panel-note";
    empty.textContent = "No provider calls were recorded for this trace.";
    wrapper.appendChild(empty);
    return wrapper;
  }

  calls.forEach((call, index) => {
    wrapper.appendChild(renderProviderCallCard(call, index));
  });
  return wrapper;
}

function renderRoutingDecision(payload) {
  const wrapper = document.createElement("div");
  wrapper.className = "routing-decision";

  const routing = payload?.routing || null;
  const finalEvent = payload?.final_event || null;
  if (!routing) {
    const empty = document.createElement("p");
    empty.className = "debug-panel-note";
    empty.textContent =
      "No Stage-0 routing decision was recorded for this trace.";
    wrapper.appendChild(empty);
    return wrapper;
  }

  const metrics = document.createElement("div");
  metrics.className = "provider-call-metrics";
  metrics.appendChild(
    renderPromptBudgetMetric("Path", routing.path || "-", "Selected runtime path."),
  );
  metrics.appendChild(
    renderPromptBudgetMetric("Mode", routing.mode || "-", "Router execution mode."),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Executed",
      routing.executed ? "yes" : "no",
      "Whether this route produced the final answer without falling through.",
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Latency",
      formatLatencyMs(routing.latency_ms),
      "Time spent making the routing decision.",
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Intents",
      Array.isArray(routing.intents) && routing.intents.length
        ? routing.intents.join(", ")
        : "-",
      "Intent labels matched by the router.",
    ),
  );
  metrics.appendChild(
    renderPromptBudgetMetric(
      "Version",
      routing.rule_engine_version ?? "-",
      "Rule engine version that produced this decision.",
    ),
  );
  wrapper.appendChild(metrics);

  const detailRows = [
    ["Normalized text", routing.normalized_text],
    ["Matched rules", routing.matched_rules],
    ["Reasons", routing.reasons],
    ["Blocked reasons", routing.blocked_reasons],
    ["Route ID", routing.route_id],
  ];
  if (finalEvent?.content) {
    detailRows.unshift(["Final answer", finalEvent.content]);
  }

  const details = document.createElement("div");
  details.className = "routing-detail-list";
  for (const [label, value] of detailRows) {
    const row = document.createElement("div");
    row.className = "routing-detail-row";

    const labelNode = document.createElement("span");
    labelNode.className = "routing-detail-label";
    labelNode.textContent = label;
    row.appendChild(labelNode);

    const valueNode = document.createElement("span");
    valueNode.className = "routing-detail-value";
    if (Array.isArray(value)) {
      valueNode.textContent = value.length ? value.join(", ") : "-";
    } else {
      valueNode.textContent = value || "-";
    }
    row.appendChild(valueNode);
    details.appendChild(row);
  }
  wrapper.appendChild(details);

  return wrapper;
}

function renderRetrievalAttempts(payload) {
  const attempts = Array.isArray(payload)
    ? payload.filter(Boolean)
    : Array.isArray(payload?.attempts)
    ? payload.attempts.filter(Boolean)
    : [];
  const summary = payload && !Array.isArray(payload) ? payload.summary || {} : {};
  const wrapper = document.createElement("div");
  wrapper.className = "retrieval-attempt-list";

  if (!attempts.length) {
    const empty = document.createElement("p");
    empty.className = "debug-panel-note";
    empty.textContent = "No Knowledge or Memory search was performed in this turn.";
    wrapper.appendChild(empty);
    return wrapper;
  }

  if (summary.answer_after_retrieval === true) {
    const note = document.createElement("p");
    note.className = "retrieval-summary-note";
    note.textContent = `The final answer was produced after ${attempts.length} retrieval attempt${attempts.length === 1 ? "" : "s"}.`;
    wrapper.appendChild(note);
  }

  attempts.forEach((attempt, index) => {
    const card = document.createElement("article");
    card.className = "retrieval-attempt";

    const header = document.createElement("div");
    header.className = "retrieval-attempt-header";
    const title = document.createElement("strong");
    title.textContent = `${String(attempt.store || "retrieval")} search`;
    header.appendChild(title);
    const status = document.createElement("span");
    status.className = `retrieval-attempt-status ${attempt.ok ? "ok" : "error"}`;
    status.textContent = String(attempt.status || (attempt.ok ? "ok" : "error"));
    header.appendChild(status);
    card.appendChild(header);

    const metrics = document.createElement("div");
    metrics.className = "provider-call-metrics";
    metrics.appendChild(
      renderPromptBudgetMetric("Hits", formatBudgetNumber(attempt.hit_count), "Returned search matches."),
    );
    metrics.appendChild(
      renderPromptBudgetMetric("Latency", formatLatencyMs(attempt.duration_ms), "Tool execution time."),
    );
    metrics.appendChild(
      renderPromptBudgetMetric("Iteration", formatBudgetNumber(attempt.iteration), "Agent-loop iteration that requested this search."),
    );
    card.appendChild(metrics);

    const detailRows = [
      ["Query", attempt.query],
      ["Entity type", attempt.entity_type],
      ["Subject entity ID", attempt.subject_entity_id],
      ["Predicates", Array.isArray(attempt.predicates) ? attempt.predicates.join(", ") : ""],
      ["Entities", attempt.entity_count],
      ["Properties", attempt.property_count],
      ["Relations", attempt.relation_count],
      ["Error", attempt.error],
    ].filter(([, value]) => value !== null && value !== undefined && value !== "");
    if (detailRows.length) {
      const details = document.createElement("div");
      details.className = "routing-detail-list retrieval-attempt-details";
      for (const [label, value] of detailRows) {
        const row = document.createElement("div");
        row.className = "routing-detail-row";
        const labelNode = document.createElement("span");
        labelNode.className = "routing-detail-label";
        labelNode.textContent = label;
        row.appendChild(labelNode);
        const valueNode = document.createElement("span");
        valueNode.className = "routing-detail-value";
        valueNode.textContent = formatKnowledgeValue(value) || "-";
        row.appendChild(valueNode);
        details.appendChild(row);
      }
      card.appendChild(details);
    }

    card.dataset.retrievalIndex = String(index);
    wrapper.appendChild(card);
  });
  return wrapper;
}

function renderDebugSectionBody(title, payload) {
  if (title === "Routing") {
    return renderRoutingDecision(payload);
  }
  if (title === "Provider Calls") {
    return renderProviderCalls(payload);
  }
  if (title === "Retrieval") {
    return renderRetrievalAttempts(payload);
  }
  if (title === "Assembled Context" && payload && typeof payload === "object") {
    return renderDebugObject(payload, 0, {
      collapsibleTopLevelFields: true,
      labelOverrides: {
        runtime_messages: "Internal runtime messages",
        provider_messages: "Provider payload messages",
        system_prompt_preview: "System prompt preview",
      },
      descriptionOverrides: {
        runtime_messages: "nanobot's canonical context before provider-specific normalization.",
        provider_messages: "The final message payload shape sent to the model provider.",
        system_prompt_preview: "A shortened preview of the first system message in this assembled context.",
      },
    });
  }
  return renderDebugFieldValue(payload, title.toLowerCase().replaceAll(" ", "_"));
}

function setDebugSectionViewMode(title, mode) {
  debugSectionViewModes[title] = mode;
  renderDebugPanel();
}

function createDebugModeToggle(title) {
  const group = document.createElement("div");
  group.className = "debug-mode-toggle";

  for (const mode of ["rendered", "raw"]) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `debug-mode-btn ${
      debugSectionViewModes[title] === mode ? "active" : ""
    }`;
    button.textContent = mode === "rendered" ? "Rendered" : "Raw";
    button.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      event.stopPropagation();
    });
    button.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      setDebugSectionViewMode(title, mode);
    });
    group.appendChild(button);
  }

  return group;
}

function setSettingsSectionViewMode(title, mode) {
  settingsSectionViewModes[title] = mode;
  if (state.currentView === "inspector" && state.inspectorSection === "knowledge") {
    renderKnowledgeView();
    return;
  }
  renderSettingsView();
}

function createSettingsModeToggle(title) {
  const group = document.createElement("div");
  group.className = "debug-mode-toggle";

  for (const mode of ["rendered", "raw"]) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `debug-mode-btn ${
      settingsSectionViewModes[title] === mode ? "active" : ""
    }`;
    button.textContent = mode === "rendered" ? "Rendered" : "Raw";
    button.addEventListener("click", (event) => {
      event.preventDefault();
      setSettingsSectionViewMode(title, mode);
    });
    group.appendChild(button);
  }

  return group;
}

function createSettingsSection(title, payload, renderedNode, { summaryNode = null } = {}) {
  const section = document.createElement("section");
  section.className = "panel settings-panel";

  const header = document.createElement("div");
  header.className = "panel-header";

  const titleWrap = document.createElement("div");
  titleWrap.className = "knowledge-section-title";
  const heading = document.createElement("h2");
  heading.textContent = title;
  titleWrap.appendChild(heading);
  if (summaryNode) {
    titleWrap.appendChild(summaryNode);
  }
  header.appendChild(titleWrap);
  header.appendChild(createSettingsModeToggle(title));

  section.appendChild(header);
  if (settingsSectionViewModes[title] === "raw") {
    section.appendChild(createDebugJsonBlock(payload));
  } else {
    section.appendChild(renderedNode);
  }
  return section;
}

function stopFoldSummaryToggle(node) {
  node.addEventListener("pointerdown", (event) => {
    event.stopPropagation();
  });
  node.addEventListener("click", (event) => {
    event.stopPropagation();
  });
}

function createFoldableSettingsSection(
  title,
  payload,
  renderedNode,
  { className = "", summaryNode = null, actionsNode = null } = {},
) {
  const details = document.createElement("details");
  details.className = `panel settings-panel knowledge-fold-section ${className}`.trim();
  details.open = Boolean(settingsSectionOpenStates[title]);
  details.addEventListener("toggle", () => {
    settingsSectionOpenStates[title] = details.open;
  });

  const summary = document.createElement("summary");
  summary.className = "knowledge-fold-summary";

  const titleWrap = document.createElement("div");
  titleWrap.className = "knowledge-fold-title";
  const heading = document.createElement("h2");
  heading.textContent = title;
  titleWrap.appendChild(heading);
  if (summaryNode) {
    titleWrap.appendChild(summaryNode);
  }
  summary.appendChild(titleWrap);

  const actions = actionsNode || createSettingsModeToggle(title);
  const actionWrap = document.createElement("div");
  actionWrap.className = "knowledge-fold-actions";
  actionWrap.appendChild(actions);
  stopFoldSummaryToggle(actionWrap);
  summary.appendChild(actionWrap);
  details.appendChild(summary);

  if (settingsSectionViewModes[title] === "raw") {
    details.appendChild(createDebugJsonBlock(payload));
  } else {
    details.appendChild(renderedNode);
  }
  return details;
}

function renderDebugPanel() {
  const traceId = state.activeTraceId;
  if (!traceId) {
    applyDebugLayout(false);
    renderDebugTraceNav();
    setDebugSelectionMeta(state.activeSessionId, null, null);
    showDebugPanelNote("");
    renderCompressionSection(state.activeSessionId).catch(() => {});
    return;
  }

  applyDebugLayout(true);
  renderDebugTraceNav();
  const trace = state.tracesById[traceId];
  if (!trace) {
    setDebugSelectionMeta(state.activeSessionId, null, traceId);
    showDebugPanelNote("Loading trace...");
    return;
  }

  setDebugSelectionMeta(
    trace.session_key || state.activeSessionId,
    trace.turn_id || "-",
    trace.trace_id || traceId,
  );
  const sections = [
    ["Request", trace.request || {}],
    [
      "Routing",
      { routing: trace.routing || null, final_event: trace.final_event || null },
    ],
    ["Preflight", trace.preflight || {}],
    ["Assembled Context", trace.assembled_context || {}],
    ["Provider Calls", trace.provider_calls || []],
    ["Tool Steps", trace.tool_steps || []],
    [
      "Retrieval",
      {
        attempts: trace.retrieval || [],
        summary: trace.retrieval_summary || {},
      },
    ],
    ["Final Event", trace.final_event || {}],
    ["Errors", trace.errors || []],
  ];

  renderCompressionSection(state.activeSessionId).catch(() => {});

  elements.debugContent.innerHTML = "";
  for (const [title, payload] of sections) {
    const details = document.createElement("details");
    details.className = "debug-section";
    details.open = Boolean(debugSectionOpenStates[title]);
    details.addEventListener("toggle", () => {
      debugSectionOpenStates[title] = details.open;
    });
    const summary = document.createElement("summary");
    summary.className = "debug-section-summary";

    const summaryTitle = document.createElement("span");
    summaryTitle.className = "debug-section-title";
    summaryTitle.textContent = title;
    summary.appendChild(summaryTitle);

    summary.appendChild(createDebugModeToggle(title));
    details.appendChild(summary);
    const description = document.createElement("p");
    description.className = "debug-section-description";
    description.textContent = debugSectionDescriptions[title] || "";
    details.appendChild(description);
    if (debugSectionViewModes[title] === "raw") {
      details.appendChild(createDebugJsonBlock(payload));
    } else {
      details.appendChild(renderDebugSectionBody(title, payload));
    }
    elements.debugContent.appendChild(details);
  }
}

function renderSettingsView() {
  const payload = state.settingsData;
  elements.settingsContent.innerHTML = "";

  if (!payload) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = "No settings loaded yet.";
    elements.settingsContent.appendChild(empty);
    return;
  }

  const note = document.createElement("p");
  note.className = "settings-note";
  note.textContent =
    "This view is read-only. Sensitive config values such as API keys are redacted before rendering.";
  elements.settingsContent.appendChild(note);

  const runtimeSection = document.createElement("section");
  elements.settingsContent.appendChild(
    createSettingsSection(
      "Runtime",
      {
        config_path: payload.config_path || "",
        config_exists: Boolean(payload.config_exists),
        workspace_path: payload.workspace_path || "",
      },
      renderDebugObject({
        config_path: payload.config_path || "",
        config_exists: Boolean(payload.config_exists),
        workspace_path: payload.workspace_path || "",
      }),
    ),
  );

  elements.settingsContent.appendChild(
    createSettingsSection(
      "Config",
      payload.config || {},
      renderDebugObject(payload.config || {}, 0, {
        collapsibleTopLevelFields: true,
      }),
    ),
  );

  const files = Array.isArray(payload.bootstrap_files) ? payload.bootstrap_files : [];
  let filesRendered;
  if (!files.length) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = "No bootstrap files were found.";
    filesRendered = empty;
  } else {
    const list = document.createElement("div");
    list.className = "settings-file-list";
    for (const entry of files) {
      const details = document.createElement("details");
      details.className = "settings-file-card";

      const summary = document.createElement("summary");
      summary.className = "settings-file-summary";

      const name = document.createElement("span");
      name.className = "settings-file-name";
      name.textContent = entry.name || "file";
      summary.appendChild(name);

      const status = document.createElement("span");
      status.className = `settings-file-status ${entry.exists ? "exists" : "missing"}`;
      status.textContent = entry.exists ? "present" : "missing";
      summary.appendChild(status);

      details.appendChild(summary);
      details.appendChild(renderDebugObject({ path: entry.path || "" }));

      if (entry.exists) {
        details.appendChild(createDebugStringBlock(entry.content || ""));
      }

      list.appendChild(details);
    }
    filesRendered = list;
  }
  elements.settingsContent.appendChild(
    createSettingsSection("Bootstrap Files", files, filesRendered),
  );
}

function formatKnowledgeValue(value) {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value) || typeof value === "object") {
    return JSON.stringify(value);
  }
  return String(value);
}

function createKnowledgeTable(columns, rows, emptyText, options = {}) {
  if (!rows.length) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = emptyText;
    return empty;
  }

  const wrap = document.createElement("div");
  wrap.className = [
    "knowledge-table-wrap",
    options.wrapClassName || "",
    options.stickyFirstColumn ? "knowledge-table-wrap-sticky-first" : "",
  ].filter(Boolean).join(" ");
  const table = document.createElement("table");
  table.className = [
    "knowledge-table",
    options.tableClassName || "",
    options.stickyFirstColumn ? "knowledge-table-sticky-first" : "",
  ].filter(Boolean).join(" ");

  const thead = document.createElement("thead");
  const headerRow = document.createElement("tr");
  for (const column of columns) {
    const th = document.createElement("th");
    th.textContent = column.label;
    headerRow.appendChild(th);
  }
  thead.appendChild(headerRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  for (const row of rows) {
    const tr = document.createElement("tr");
    const rowId = options.getRowId?.(row);
    if (options.onSelect && rowId) {
      const selectionKeys = {
        entity: "entityId",
        property: "propertyId",
        relation: "relationId",
        temporal: "overrideId",
        card: "cardId",
        change: "changeId",
      };
      const selectionKey = selectionKeys[options.itemType] || "entityId";
      const selected = state.knowledgeSelection?.[selectionKey] === rowId;
      tr.classList.add("knowledge-table-row-clickable");
      tr.classList.toggle("selected", selected);
      tr.tabIndex = 0;
      tr.setAttribute("role", "button");
      tr.setAttribute("aria-pressed", selected ? "true" : "false");
      tr.addEventListener("click", () => options.onSelect(row));
      tr.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          options.onSelect(row);
        }
      });
    }
    for (const column of columns) {
      const td = document.createElement("td");
      const value = column.render ? column.render(row) : row[column.key];
      td.textContent = formatKnowledgeValue(value);
      td.title = td.textContent;
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  wrap.appendChild(table);
  return wrap;
}

function findSelectedKnowledgeItem(type, rows) {
  const selectionKeys = {
    entity: "entityId",
    property: "propertyId",
    relation: "relationId",
    temporal: "overrideId",
    card: "cardId",
    change: "changeId",
  };
  const selectionKey = selectionKeys[type] || "entityId";
  const selectionId = state.knowledgeSelection?.[selectionKey];
  if (!selectionId) {
    return null;
  }
  const item = rows.find((row) => {
    if (type === "property") return row.item_id === selectionId;
    if (type === "relation") return row.item_id === selectionId;
    if (type === "temporal") return row.override_id === selectionId;
    if (type === "card") return row.entity?.entity_id === selectionId;
    if (type === "change") return row.change_id === selectionId;
    return row.entity_id === selectionId;
  });
  return item ? { type, item } : null;
}

function setKnowledgeSelection(type, id) {
  const selectionKeys = {
    entity: "entityId",
    property: "propertyId",
    relation: "relationId",
    temporal: "overrideId",
    card: "cardId",
    change: "changeId",
  };
  state.knowledgeSelection = {
    entityId: state.knowledgeSelection?.entityId || null,
    propertyId: state.knowledgeSelection?.propertyId || null,
    relationId: state.knowledgeSelection?.relationId || null,
    overrideId: state.knowledgeSelection?.overrideId || null,
    cardId: state.knowledgeSelection?.cardId || null,
    changeId: state.knowledgeSelection?.changeId || null,
    [selectionKeys[type] || "entityId"]: id,
  };
  renderKnowledgeView();
  window.requestAnimationFrame(() => {
    document.getElementById(`knowledge-detail-card-${type}`)?.scrollIntoView({
      block: "nearest",
      behavior: "smooth",
    });
  });
}

function createKnowledgeCardField(label, value) {
  const row = document.createElement("div");
  row.className = "knowledge-card-field";

  const labelEl = document.createElement("span");
  labelEl.className = "knowledge-card-label";
  labelEl.textContent = label;
  row.appendChild(labelEl);

  const valueEl = document.createElement("span");
  valueEl.className = "knowledge-card-value";
  valueEl.textContent = formatKnowledgeValue(value) || "-";
  valueEl.title = valueEl.textContent;
  row.appendChild(valueEl);

  return row;
}

function createKnowledgeLongTextBlock(label, value) {
  const text = formatKnowledgeValue(value);
  if (!text) {
    return null;
  }

  const block = document.createElement("section");
  block.className = "knowledge-long-text-block";

  const heading = document.createElement("h4");
  heading.textContent = label;
  block.appendChild(heading);

  const body = document.createElement("p");
  body.textContent = text;
  block.appendChild(body);

  return block;
}

function createMemoryPreTextBlock(label, value) {
  const text = formatKnowledgeValue(value);
  if (!text) {
    return null;
  }

  const block = document.createElement("section");
  block.className = "knowledge-long-text-block memory-pre-text-block";

  const heading = document.createElement("h4");
  heading.textContent = label;
  block.appendChild(heading);

  const body = document.createElement("pre");
  body.textContent = text;
  block.appendChild(body);

  return block;
}

function hasMemoryDebugPayload(payload) {
  if (payload === null || payload === undefined || payload === "") {
    return false;
  }
  if (Array.isArray(payload)) {
    return payload.length > 0;
  }
  if (typeof payload === "object") {
    return Object.values(payload).some((value) => hasMemoryDebugPayload(value));
  }
  return true;
}

function createMemoryDebugDetails(label, payload, options = {}) {
  if (!hasMemoryDebugPayload(payload)) {
    return null;
  }

  const details = document.createElement("details");
  details.className = "knowledge-card-raw memory-debug-details";
  details.open = Boolean(options.open);

  const summary = document.createElement("summary");
  summary.textContent = label;
  details.appendChild(summary);
  details.appendChild(
    renderDebugObject(payload, 0, { collapsibleTopLevelFields: true }),
  );
  return details;
}

function createKnowledgeMiniCard(title, rows, className = "") {
  const card = document.createElement("div");
  card.className = `knowledge-mini-card ${className}`.trim();

  const heading = document.createElement("h4");
  heading.textContent = title || "-";
  heading.title = heading.textContent;
  card.appendChild(heading);

  for (const [label, value] of rows) {
    const row = document.createElement("div");
    row.className = "knowledge-mini-card-row";

    const labelEl = document.createElement("span");
    labelEl.className = "knowledge-mini-card-label";
    labelEl.textContent = label;
    row.appendChild(labelEl);

    const valueEl = document.createElement("span");
    valueEl.className = "knowledge-mini-card-value";
    valueEl.textContent = formatKnowledgeValue(value) || "-";
    valueEl.title = valueEl.textContent;
    row.appendChild(valueEl);

    card.appendChild(row);
  }

  return card;
}

function createKnowledgeCardSection(title, items, emptyText, renderItem) {
  const section = document.createElement("section");
  section.className = "knowledge-card-section";

  const heading = document.createElement("h4");
  heading.textContent = title;
  section.appendChild(heading);

  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "knowledge-card-section-empty";
    empty.textContent = emptyText;
    section.appendChild(empty);
    return section;
  }

  const grid = document.createElement("div");
  grid.className = "knowledge-mini-card-grid";
  for (const item of items) {
    grid.appendChild(renderItem(item));
  }
  section.appendChild(grid);
  return section;
}

function renderKnowledgeEntityCardAllFields(item) {
  const details = document.createElement("details");
  details.className = "knowledge-card-raw";

  const summary = document.createElement("summary");
  summary.textContent = "All fields";
  details.appendChild(summary);

  details.appendChild(renderDebugObject(item, 0, { collapsibleTopLevelFields: true }));
  return details;
}

function createKnowledgePropertyCard(property) {
  return createKnowledgeMiniCard(
    property.key,
    [
      ["Value", property.value],
      ["Type", property.value_type],
      ["Sensitivity", property.sensitivity],
      ["Updated", property.updated_at],
    ],
    "property",
  );
}

function createKnowledgeRelationCard(relation, direction) {
  const peer = direction === "outgoing"
    ? relation.object_entity
    : relation.subject;
  const peerId = direction === "outgoing"
    ? relation.object_entity_id
    : relation.subject_entity_id;
  const peerLabel = peer?.canonical_name || peerId || "";
  return createKnowledgeMiniCard(
    relation.relation_type,
    [
      [direction === "outgoing" ? "Target" : "Source", peerLabel],
      ["Entity ID", peerId],
      ["Sensitivity", relation.sensitivity],
      ["Updated", relation.updated_at],
    ],
    "relation",
  );
}

async function hardDeleteKnowledgeItem(type, item) {
  const isProperty = type === "property";
  const isRelation = type === "relation";
  const isKnowledgeItem = isProperty || isRelation;
  const id = isKnowledgeItem ? item?.item_id : item?.entity_id;
  if (!id) {
    return;
  }
  const label = isProperty
    ? `${item.entity_label || item.entity_name || item.entity_id || "Property"} · ${item.key || ""}`
    : isRelation
    ? `${item.subject_label || item.subject_name || item.subject_entity_id || "Relation"} · ${item.relation_type || ""} · ${item.object_label || item.object_name || item.object_entity_id || ""}`
    : item.canonical_name || item.entity_id || "Entity";
  const prompt = isKnowledgeItem
    ? `Hard delete this knowledge item?\n\n${label}\n\nThis physically removes the current property/relation from the local knowledge database.`
    : `Hard delete this entity?\n\n${label}\n\nThis also physically removes every property/relation attached to this entity.`;
  if (!window.confirm(prompt)) {
    return;
  }

  const endpoint = isKnowledgeItem
    ? "/debug/knowledge/delete_item"
    : "/debug/knowledge/delete_entity";
  const body = isKnowledgeItem ? { item_id: id } : { entity_id: id };
  setKnowledgeStatus("connecting", "Deleting...");
  try {
    const response = await fetch(endpoint, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
      },
      cache: "no-store",
      body: JSON.stringify(body),
    });
    if (!response.ok) {
      throw new Error(`Failed to delete knowledge item (${response.status})`);
    }
    const result = await response.json();
    state.knowledgeSelection = {
      entityId: isKnowledgeItem ? state.knowledgeSelection?.entityId || null : null,
      propertyId: isProperty ? null : state.knowledgeSelection?.propertyId || null,
      relationId: isRelation ? null : state.knowledgeSelection?.relationId || null,
      overrideId: state.knowledgeSelection?.overrideId || null,
      cardId: state.knowledgeSelection?.cardId || null,
      changeId: state.knowledgeSelection?.changeId || null,
    };
    await loadKnowledge();
    setKnowledgeStatus(
      "connected",
      result.deleted ? "Deleted" : "No matching knowledge row",
    );
  } catch (error) {
    setKnowledgeStatus("disconnected", error.message || "Failed to delete knowledge item.");
  }
}

function renderKnowledgeDetailCard(selected) {
  if (!selected) {
    return null;
  }

  const { type, item } = selected;
  const isProperty = type === "property";
  const isRelation = type === "relation";
  const isKnowledgeItem = isProperty || isRelation;
  const isCard = type === "card";
  const isChange = type === "change";
  const isTemporal = type === "temporal";
  const isDetailItem = isKnowledgeItem || isTemporal;
  const cardEntity = isCard ? item.entity || {} : null;
  const title = isCard
    ? cardEntity.canonical_name || cardEntity.entity_id || "Entity Card"
    : isChange
    ? `${item.operation || "change"} · ${item.key || item.target_id || ""}`
    : isTemporal
    ? `${item.subject_label || item.subject_entity_id || "Temporal"} · ${item.predicate || ""}`
    : isProperty
    ? `${item.entity_label || item.entity_name || item.entity_id || "Property"} · ${item.key || ""}`
    : isRelation
    ? `${item.subject_label || item.subject_name || item.subject_entity_id || "Relation"} · ${item.relation_type || ""}`
    : item.canonical_name || item.entity_id || "Entity";
  const subtitle = isCard
    ? `${cardEntity.entity_type || "entity"} card · ${cardEntity.namespace_id || "default namespace"}`
    : isChange
    ? `${item.target_type || "target"} · ${item.target_id || ""}`
    : isTemporal
    ? `${item.temporal_status || "temporal"} ${item.kind || "override"} · ${item.namespace_id || "default namespace"}`
    : isProperty
    ? `${item.sensitivity || "normal"} property · ${item.namespace_id || "default namespace"}`
    : isRelation
    ? `${item.sensitivity || "normal"} relation · ${item.namespace_id || "default namespace"}`
    : `${item.entity_type || "entity"} · ${item.namespace_id || "default namespace"}`;
  const fields = isCard
    ? [
        ["Entity ID", cardEntity.entity_id],
        ["Type", cardEntity.entity_type],
        ["Name", cardEntity.canonical_name],
        ["Aliases", cardEntity.aliases],
        ["Properties", item.counts?.properties ?? 0],
        ["Outgoing", item.counts?.outgoing_relations ?? 0],
        ["Incoming", item.counts?.incoming_relations ?? 0],
      ]
    : isChange
    ? [
        ["Change ID", item.change_id],
        ["Operation", item.operation],
        ["Key", item.key],
        ["Target Type", item.target_type],
        ["Target ID", item.target_id],
        ["Actor", item.actor_user_id],
        ["Source Turn", item.source_turn_id],
        ["Source Item", item.source_item_id],
        ["Created", item.created_at],
        ["Before", item.before],
        ["After", item.after],
      ]
    : isTemporal
    ? [
        ["Override ID", item.override_id],
        ["Status", item.temporal_status],
        ["Kind", item.kind],
        ["Subject Name", item.subject_label],
        ["Subject Entity ID", item.subject_entity_id],
        ["Predicate", item.predicate],
        ["Slot Key", item.slot_key],
        ["Value", item.value],
        ["Object Name", item.object_label],
        ["Object Entity ID", item.object_entity_id],
        ["Effective From", item.effective_from],
        ["Effective To", item.effective_to],
        ["Sensitivity", item.sensitivity],
        ["Owner", item.owner_user_id],
        ["Source Turn", item.source_turn_id],
        ["Source Item", item.source_item_id],
        ["Created", item.created_at],
        ["Updated", item.updated_at],
      ]
    : isProperty
    ? [
        ["Property ID", item.property_id || item.item_id],
        ["Entity Name", item.entity_label || item.entity_name],
        ["Entity ID", item.entity_id],
        ["Key", item.key],
        ["Value", item.value],
        ["Value Type", item.value_type],
        ["Sensitivity", item.sensitivity],
        ["Confidence", item.confidence],
        ["Owner", item.owner_user_id],
        ["Source Turn", item.source_turn_id],
        ["Source Item", item.source_item_id],
        ["Valid From", item.valid_from],
        ["Updated", item.updated_at],
      ]
    : isRelation
    ? [
        ["Relation ID", item.relation_id || item.item_id],
        ["Subject Name", item.subject_label || item.subject_name],
        ["Subject Entity ID", item.subject_entity_id],
        ["Relation Type", item.relation_type],
        ["Object Name", item.object_label || item.object_name],
        ["Object Entity ID", item.object_entity_id],
        ["Sensitivity", item.sensitivity],
        ["Confidence", item.confidence],
        ["Owner", item.owner_user_id],
        ["Source Turn", item.source_turn_id],
        ["Source Item", item.source_item_id],
        ["Valid From", item.valid_from],
        ["Updated", item.updated_at],
      ]
    : [
        ["Entity ID", item.entity_id],
        ["Type", item.entity_type],
        ["Name", item.canonical_name],
        ["Aliases", item.aliases],
        ["Tags", item.tags],
        ["Owner", item.owner_user_id],
        ["Source Turn", item.source_turn_id],
        ["Source Item", item.source_item_id],
        ["Updated", item.updated_at],
      ];

  const card = document.createElement("article");
  card.id = `knowledge-detail-card-${type}`;
  card.className = `knowledge-detail-card ${isDetailItem ? "item" : "entity"}`;

  const header = document.createElement("div");
  header.className = "knowledge-detail-header";
  const titleWrap = document.createElement("div");
  const eyebrow = document.createElement("p");
  eyebrow.className = "eyebrow";
  eyebrow.textContent = isCard
    ? "Selected Entity Card"
    : isChange
    ? "Selected Change"
    : isTemporal
    ? "Selected Temporal Override"
    : isProperty
    ? "Selected Property"
    : isRelation
    ? "Selected Relation"
    : "Selected Entity";
  titleWrap.appendChild(eyebrow);
  const heading = document.createElement("h3");
  heading.textContent = title;
  titleWrap.appendChild(heading);
  const subtitleEl = document.createElement("p");
  subtitleEl.className = "knowledge-detail-subtitle";
  subtitleEl.textContent = subtitle;
  titleWrap.appendChild(subtitleEl);
  header.appendChild(titleWrap);

  const actions = document.createElement("div");
  actions.className = "knowledge-detail-actions";

  if (!isCard && !isChange && !isTemporal) {
    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "button button-danger";
    deleteBtn.textContent = "Hard delete";
    deleteBtn.title = isKnowledgeItem
      ? "Permanently delete this property/relation from the local knowledge database."
      : "Permanently delete this entity and every attached property/relation from the local knowledge database.";
    deleteBtn.addEventListener("click", () => {
      hardDeleteKnowledgeItem(type, item).catch((error) => {
        setKnowledgeStatus("disconnected", error.message || "Failed to delete knowledge item.");
      });
    });
    actions.appendChild(deleteBtn);
  }

  const clearBtn = document.createElement("button");
  clearBtn.type = "button";
  clearBtn.className = "button button-subtle";
  clearBtn.textContent = "Clear";
  clearBtn.addEventListener("click", () => {
    state.knowledgeSelection = {
      entityId: state.knowledgeSelection?.entityId || null,
      propertyId: state.knowledgeSelection?.propertyId || null,
      relationId: state.knowledgeSelection?.relationId || null,
      overrideId: state.knowledgeSelection?.overrideId || null,
      cardId: state.knowledgeSelection?.cardId || null,
      changeId: state.knowledgeSelection?.changeId || null,
      [type === "property"
        ? "propertyId"
        : type === "relation"
        ? "relationId"
        : type === "temporal"
        ? "overrideId"
        : type === "card"
        ? "cardId"
        : type === "change"
        ? "changeId"
        : "entityId"]: null,
    };
    renderKnowledgeView();
  });
  actions.appendChild(clearBtn);
  header.appendChild(actions);
  card.appendChild(header);

  const grid = document.createElement("div");
  grid.className = "knowledge-card-grid";
  for (const [label, value] of fields) {
    grid.appendChild(createKnowledgeCardField(label, value));
  }
  card.appendChild(grid);

  const longTextSource = isCard
    ? cardEntity
    : !isKnowledgeItem && !isChange && !isTemporal
    ? item
    : null;
  if (longTextSource) {
    const longTextWrap = document.createElement("div");
    longTextWrap.className = "knowledge-long-text-grid";
    for (const [label, value] of [
      ["Description", longTextSource.description],
      ["Summary", longTextSource.summary],
    ]) {
      const block = createKnowledgeLongTextBlock(label, value);
      if (block) {
        longTextWrap.appendChild(block);
      }
    }
    if (longTextWrap.childNodes.length) {
      card.appendChild(longTextWrap);
    }
  }

  if (isCard) {
    const properties = Array.isArray(item.properties) ? item.properties : [];
    const outgoing = Array.isArray(item.outgoing_relations)
      ? item.outgoing_relations
      : [];
    const incoming = Array.isArray(item.incoming_relations)
      ? item.incoming_relations
      : [];
    card.appendChild(createKnowledgeCardSection(
      "Properties",
      properties,
      "No properties on this entity card.",
      createKnowledgePropertyCard,
    ));
    card.appendChild(createKnowledgeCardSection(
      "Outgoing Relations",
      outgoing,
      "No outgoing relations on this entity card.",
      (relation) => createKnowledgeRelationCard(relation, "outgoing"),
    ));
    card.appendChild(createKnowledgeCardSection(
      "Incoming Relations",
      incoming,
      "No incoming relations on this entity card.",
      (relation) => createKnowledgeRelationCard(relation, "incoming"),
    ));
  }

  if (isCard) {
    card.appendChild(renderKnowledgeEntityCardAllFields(item));
  } else {
    const raw = document.createElement("details");
    raw.className = "knowledge-card-raw";
    const summary = document.createElement("summary");
    summary.textContent = "All fields";
    raw.appendChild(summary);
    raw.appendChild(renderDebugObject(item, 0, { collapsibleTopLevelFields: true }));
    card.appendChild(raw);
  }

  return card;
}

function createKnowledgeSectionBody(detailCard, tableNode) {
  const body = document.createElement("div");
  body.className = "knowledge-section-body";
  if (detailCard) {
    body.appendChild(detailCard);
  }
  body.appendChild(tableNode);
  return body;
}

function createKnowledgeRuntimeSection(payload) {
  const counts = payload.counts || {};
  const details = document.createElement("details");
  details.className = "panel settings-panel knowledge-runtime-section";

  const summary = document.createElement("summary");
  summary.className = "knowledge-runtime-summary";

  const titleWrap = document.createElement("div");
  titleWrap.className = "knowledge-section-title knowledge-runtime-title";
  const heading = document.createElement("h2");
  heading.textContent = "Runtime";
  titleWrap.appendChild(heading);

  const badges = document.createElement("div");
  badges.className = "knowledge-runtime-badges";
  for (const [label, value] of [
    ["entities", counts.entities ?? 0],
    ["properties", counts.properties ?? 0],
    ["relations", counts.relations ?? 0],
    ["cards", counts.entity_cards ?? 0],
    ["temporal", counts.temporal_overrides ?? 0],
    ["types", counts.entity_types ?? 0],
    ["predicates", counts.predicates ?? 0],
    ["changes", counts.changes ?? 0],
  ]) {
    const badge = document.createElement("span");
    badge.className = "knowledge-runtime-badge";
    badge.textContent = `${label} ${value}`;
    badges.appendChild(badge);
  }
  titleWrap.appendChild(badges);
  summary.appendChild(titleWrap);
  details.appendChild(summary);

  const runtimePayload = {
    db_path: payload.db_path || "",
    db_exists: Boolean(payload.db_exists),
    workspace_path: payload.workspace_path || "",
    include_sensitive: Boolean(payload.include_sensitive),
  };
  const body = document.createElement("div");
  body.className = "knowledge-runtime-body";
  body.appendChild(renderDebugObject(runtimePayload));
  details.appendChild(body);

  return details;
}

function createKnowledgeBadge(label, value, className = "") {
  const badge = document.createElement("span");
  badge.className = `knowledge-runtime-badge knowledge-doctor-badge ${className}`.trim();
  badge.textContent = `${label} ${value ?? 0}`;
  return badge;
}

function createKnowledgeDoctorSummaryBadges(payload) {
  if (!payload?.report_exists || !payload.report) {
    return null;
  }
  const summary = payload?.report?.summary || {};
  const badges = document.createElement("div");
  badges.className = "knowledge-runtime-badges knowledge-doctor-summary-badges";
  badges.appendChild(createKnowledgeBadge("total", summary.total, "total"));
  badges.appendChild(createKnowledgeBadge("errors", summary.error, "error"));
  badges.appendChild(createKnowledgeBadge("warnings", summary.warning, "warning"));
  badges.appendChild(createKnowledgeBadge("info", summary.info, "info"));
  return badges;
}

function createKnowledgeDoctorControls(reportPayload) {
  const controls = document.createElement("div");
  controls.className = "knowledge-doctor-controls";

  const includeInfoLabel = document.createElement("label");
  includeInfoLabel.className = "pref-inline";
  const includeInfo = document.createElement("input");
  includeInfo.type = "checkbox";
  includeInfo.checked = Boolean(reportPayload?.report?.include_info);
  includeInfoLabel.appendChild(includeInfo);
  const includeInfoText = document.createElement("span");
  includeInfoText.textContent = "Include info checks";
  includeInfoLabel.appendChild(includeInfoText);
  controls.appendChild(includeInfoLabel);

  const runButton = document.createElement("button");
  runButton.type = "button";
  runButton.className = "button button-primary";
  runButton.textContent = "Run Doctor";
  runButton.addEventListener("click", () => {
    runKnowledgeDoctor({ includeInfo: includeInfo.checked }).catch((error) => {
      setKnowledgeStatus("disconnected", error.message || "Failed to run doctor.");
    });
  });
  controls.appendChild(runButton);

  return controls;
}

function createKnowledgeDoctorIssue(issue) {
  const severity = issue?.severity || "info";
  const details = document.createElement("details");
  details.className = `knowledge-doctor-issue ${severity}`;

  const summary = document.createElement("summary");
  summary.className = "knowledge-doctor-issue-summary";

  const titleWrap = document.createElement("div");
  titleWrap.className = "knowledge-doctor-issue-title";
  const titleLine = document.createElement("div");
  titleLine.className = "knowledge-doctor-issue-title-line";
  const severityBadge = document.createElement("span");
  severityBadge.className = `knowledge-doctor-severity ${severity}`;
  severityBadge.textContent = severity;
  titleLine.appendChild(severityBadge);
  const title = document.createElement("strong");
  title.textContent = issue?.title || issue?.kind || "Knowledge issue";
  titleLine.appendChild(title);
  titleWrap.appendChild(titleLine);

  const description = document.createElement("p");
  description.textContent = issue?.summary || "";
  titleWrap.appendChild(description);
  summary.appendChild(titleWrap);

  const meta = document.createElement("div");
  meta.className = "knowledge-doctor-issue-meta";
  for (const [label, values] of [
    ["kind", issue?.kind],
    ["entities", Array.isArray(issue?.entity_ids) ? issue.entity_ids.length : 0],
    ["facts", Array.isArray(issue?.fact_ids) ? issue.fact_ids.length : 0],
  ]) {
    const item = document.createElement("span");
    item.textContent = `${label}: ${values ?? "-"}`;
    meta.appendChild(item);
  }
  summary.appendChild(meta);
  details.appendChild(summary);

  const body = document.createElement("div");
  body.className = "knowledge-doctor-issue-body";
  body.appendChild(renderDebugObject(
    {
      issue_id: issue?.issue_id || "",
      kind: issue?.kind || "",
      entity_ids: issue?.entity_ids || [],
      fact_ids: issue?.fact_ids || [],
      evidence: issue?.evidence || {},
      suggestions: issue?.suggestions || [],
    },
    0,
    { collapsibleTopLevelFields: true },
  ));
  details.appendChild(body);

  return details;
}

function createKnowledgeDoctorBody(payload) {
  const body = document.createElement("div");
  body.className = "knowledge-doctor-body";

  if (!payload) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = "Doctor report not loaded yet.";
    body.appendChild(empty);
    return body;
  }

  if (payload.error) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = payload.error;
    body.appendChild(empty);
    return body;
  }

  if (!payload.enabled) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = "Knowledge store is disabled in config.";
    body.appendChild(empty);
    return body;
  }

  const report = payload.report;
  if (!payload.report_exists || !report) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = "No persisted doctor report yet. Run Doctor to generate one.";
    body.appendChild(empty);
    return body;
  }

  const meta = document.createElement("div");
  meta.className = "knowledge-doctor-report-meta";
  const generated = document.createElement("p");
  generated.textContent = `Generated: ${report.generated_at || "-"}`;
  meta.appendChild(generated);
  const reportPath = document.createElement("p");
  reportPath.textContent = `Report: ${report.report_path || payload.latest_path || "-"}`;
  meta.appendChild(reportPath);
  body.appendChild(meta);

  const issues = Array.isArray(report.issues) ? report.issues : [];
  if (!issues.length) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = "No doctor issues in the latest report.";
    body.appendChild(empty);
    return body;
  }

  const list = document.createElement("div");
  list.className = "knowledge-doctor-issue-list";
  for (const issue of issues) {
    list.appendChild(createKnowledgeDoctorIssue(issue));
  }
  body.appendChild(list);
  return body;
}

function createKnowledgeDoctorSection(payload) {
  const badges = createKnowledgeDoctorSummaryBadges(payload);

  const actions = document.createElement("div");
  actions.className = "knowledge-doctor-header-actions";
  actions.appendChild(createKnowledgeDoctorControls(payload));
  actions.appendChild(createSettingsModeToggle("Doctor"));
  return createFoldableSettingsSection(
    "Doctor",
    payload || {},
    createKnowledgeDoctorBody(payload),
    {
      className: "knowledge-doctor-section",
      summaryNode: badges,
      actionsNode: actions,
    },
  );
}

function renderInspectorTabs() {
  const showingKnowledge = state.inspectorSection === "knowledge";
  elements.inspectorTabKnowledge.classList.toggle("active", showingKnowledge);
  elements.inspectorTabKnowledge.setAttribute(
    "aria-selected",
    showingKnowledge ? "true" : "false",
  );
  elements.inspectorTabMemory.classList.toggle("active", !showingKnowledge);
  elements.inspectorTabMemory.setAttribute(
    "aria-selected",
    showingKnowledge ? "false" : "true",
  );
  elements.knowledgePanel.classList.toggle("hidden", !showingKnowledge);
  elements.memoryPanel.classList.toggle("hidden", showingKnowledge);
}

function renderKnowledgeView() {
  renderInspectorTabs();
  const payload = state.knowledgeData;
  elements.knowledgeContent.innerHTML = "";

  if (!payload) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = "No knowledge snapshot loaded yet.";
    elements.knowledgeContent.appendChild(empty);
    return;
  }

  if (!payload.enabled) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = "Knowledge store is disabled in config.";
    elements.knowledgeContent.appendChild(empty);
    return;
  }

  const note = document.createElement("p");
  note.className = "settings-note";
  note.textContent = payload.include_sensitive
    ? "Showing entity cards with private/secret details, plus relations, temporal overrides, and changes. Hard delete is for local debug cleanup only."
    : "Showing entity cards with public/normal details. Temporal override rows remain visible, but private/secret values are redacted.";
  elements.knowledgeContent.appendChild(note);

  const relations = Array.isArray(payload.relations) ? payload.relations : [];
  const entityCards = Array.isArray(payload.entity_cards) ? payload.entity_cards : [];
  const temporalOverrides = Array.isArray(payload.temporal_overrides)
    ? payload.temporal_overrides
    : [];
  const predicates = Array.isArray(payload.predicates) ? payload.predicates : [];
  const changes = Array.isArray(payload.changes) ? payload.changes : [];
  let selectedRelation = findSelectedKnowledgeItem("relation", relations);
  let selectedCard = findSelectedKnowledgeItem("card", entityCards);
  let selectedTemporal = findSelectedKnowledgeItem("temporal", temporalOverrides);
  let selectedChange = findSelectedKnowledgeItem("change", changes);
  if (state.knowledgeSelection?.relationId && !selectedRelation) {
    state.knowledgeSelection.relationId = null;
    selectedRelation = null;
  }
  if (state.knowledgeSelection?.cardId && !selectedCard) {
    state.knowledgeSelection.cardId = null;
    selectedCard = null;
  }
  if (state.knowledgeSelection?.overrideId && !selectedTemporal) {
    state.knowledgeSelection.overrideId = null;
    selectedTemporal = null;
  }
  if (state.knowledgeSelection?.changeId && !selectedChange) {
    state.knowledgeSelection.changeId = null;
    selectedChange = null;
  }

  elements.knowledgeContent.appendChild(createKnowledgeRuntimeSection(payload));
  elements.knowledgeContent.appendChild(
    createKnowledgeDoctorSection(state.knowledgeDoctorData),
  );

  const entityCardColumns = [
    {
      key: "entity_id",
      label: "Entity ID",
      render: (row) => row.entity?.entity_id || "",
    },
    {
      key: "entity_type",
      label: "Type",
      render: (row) => row.entity?.entity_type || "",
    },
    {
      key: "canonical_name",
      label: "Name",
      render: (row) => row.entity?.canonical_name || "",
    },
    {
      key: "description",
      label: "Description",
      render: (row) => row.entity?.description || "",
    },
    {
      key: "summary",
      label: "Summary",
      render: (row) => row.entity?.summary || "",
    },
    {
      key: "properties",
      label: "Properties",
      render: (row) => row.counts?.properties ?? 0,
    },
    {
      key: "outgoing_relations",
      label: "Outgoing",
      render: (row) => row.counts?.outgoing_relations ?? 0,
    },
    {
      key: "incoming_relations",
      label: "Incoming",
      render: (row) => row.counts?.incoming_relations ?? 0,
    },
  ];
  const entityCardsBadge = document.createElement("div");
  entityCardsBadge.className = "knowledge-runtime-badges";
  entityCardsBadge.appendChild(
    createKnowledgeBadge("entities", entityCards.length, "total"),
  );
  elements.knowledgeContent.appendChild(
    createSettingsSection(
      "Entity Cards",
      entityCards,
      createKnowledgeSectionBody(
        renderKnowledgeDetailCard(selectedCard),
        createKnowledgeTable(
          entityCardColumns,
          entityCards,
          "No entity cards found.",
          {
            itemType: "card",
            getRowId: (row) => row.entity?.entity_id,
            onSelect: (row) => setKnowledgeSelection("card", row.entity?.entity_id),
          },
        ),
      ),
      { summaryNode: entityCardsBadge },
    ),
  );

  const relationColumns = [
    { key: "relation_id", label: "Relation ID" },
    {
      key: "subject_label",
      label: "Subject Name",
      render: (row) => row.subject_label || row.subject_name,
    },
    { key: "subject_entity_id", label: "Subject Entity ID" },
    { key: "relation_type", label: "Relation Type" },
    {
      key: "object_label",
      label: "Object Name",
      render: (row) => row.object_label || row.object_name,
    },
    { key: "object_entity_id", label: "Object Entity ID" },
    { key: "sensitivity", label: "Sensitivity" },
    { key: "namespace_id", label: "Namespace" },
    { key: "source_turn_id", label: "Source Turn" },
    { key: "updated_at", label: "Updated" },
  ];
  const relationsBadge = document.createElement("div");
  relationsBadge.className = "knowledge-runtime-badges";
  relationsBadge.appendChild(
    createKnowledgeBadge("relations", relations.length, "total"),
  );
  elements.knowledgeContent.appendChild(
    createSettingsSection(
      "Relations",
      relations,
      createKnowledgeSectionBody(
        renderKnowledgeDetailCard(selectedRelation),
        createKnowledgeTable(
          relationColumns,
          relations,
          "No active relations found.",
          {
            itemType: "relation",
            getRowId: (row) => row.item_id,
            onSelect: (row) => setKnowledgeSelection("relation", row.item_id),
          },
        ),
      ),
      { summaryNode: relationsBadge },
    ),
  );

  const temporalColumns = [
    { key: "temporal_status", label: "Status" },
    {
      key: "subject_label",
      label: "Subject",
      render: (row) => row.subject_label || row.subject_entity_id,
    },
    { key: "predicate", label: "Predicate" },
    {
      key: "value",
      label: "Value / Object",
      render: (row) =>
        row.kind === "relation"
          ? row.object_label || row.object_entity_id
          : row.value,
    },
    { key: "effective_from", label: "Effective From" },
    { key: "effective_to", label: "Effective To" },
    { key: "sensitivity", label: "Sensitivity" },
    { key: "override_id", label: "Override ID" },
    { key: "source_item_id", label: "Source Item" },
    { key: "updated_at", label: "Updated" },
  ];
  const temporalBadges = document.createElement("div");
  temporalBadges.className = "knowledge-runtime-badges";
  temporalBadges.appendChild(
    createKnowledgeBadge("total", temporalOverrides.length, "total"),
  );
  temporalBadges.appendChild(
    createKnowledgeBadge("active", payload.counts?.temporal_active, "total"),
  );
  temporalBadges.appendChild(
    createKnowledgeBadge("scheduled", payload.counts?.temporal_scheduled, "total"),
  );
  temporalBadges.appendChild(
    createKnowledgeBadge("expired", payload.counts?.temporal_expired, "total"),
  );
  elements.knowledgeContent.appendChild(
    createFoldableSettingsSection(
      "Temporal Overrides",
      temporalOverrides,
      createKnowledgeSectionBody(
        renderKnowledgeDetailCard(selectedTemporal),
        createKnowledgeTable(
          temporalColumns,
          temporalOverrides,
          "No retained temporal overrides found.",
          {
            itemType: "temporal",
            getRowId: (row) => row.override_id,
            onSelect: (row) => setKnowledgeSelection("temporal", row.override_id),
          },
        ),
      ),
      { summaryNode: temporalBadges },
    ),
  );

  const entityTypeColumns = [
    { key: "entity_type", label: "Entity Type" },
    { key: "tier", label: "Tier" },
    { key: "status", label: "Status" },
    {
      key: "aliases",
      label: "Aliases",
      render: (row) => (Array.isArray(row.aliases) ? row.aliases.join(", ") : ""),
    },
    { key: "description", label: "Description" },
  ];
  const entityTypes = Array.isArray(payload.entity_types) ? payload.entity_types : [];
  elements.knowledgeContent.appendChild(
    createFoldableSettingsSection(
      "Entity Types",
      entityTypes,
      createKnowledgeTable(
        entityTypeColumns,
        entityTypes,
        "No entity types found.",
      ),
    ),
  );

  const predicateColumns = [
    { key: "predicate", label: "Predicate" },
    { key: "tier", label: "Tier" },
    { key: "value_type", label: "Value Type" },
    { key: "cardinality", label: "Cardinality" },
    { key: "default_sensitivity", label: "Sensitivity" },
    { key: "inverse_predicate", label: "Inverse" },
    {
      key: "auto_inverse",
      label: "Auto Inverse",
      render: (row) => (row.auto_inverse ? "true" : "false"),
    },
    {
      key: "aliases",
      label: "Aliases",
      render: (row) => (Array.isArray(row.aliases) ? row.aliases.join(", ") : ""),
    },
    { key: "description", label: "Description" },
    {
      key: "examples",
      label: "Examples",
      render: (row) => (Array.isArray(row.examples) ? row.examples.join("; ") : ""),
    },
  ];
  const predicatesBadge = document.createElement("div");
  predicatesBadge.className = "knowledge-runtime-badges";
  predicatesBadge.appendChild(
    createKnowledgeBadge("predicates", predicates.length, "total"),
  );
  elements.knowledgeContent.appendChild(
    createFoldableSettingsSection(
      "Predicates",
      predicates,
      createKnowledgeTable(
        predicateColumns,
        predicates,
        "No predicates found.",
        {
          wrapClassName: "knowledge-table-wrap-predicates",
          tableClassName: "knowledge-table-predicates",
          stickyFirstColumn: true,
        },
      ),
      { summaryNode: predicatesBadge },
    ),
  );

  const changeColumns = [
    { key: "change_id", label: "Change ID" },
    { key: "operation", label: "Operation" },
    { key: "key", label: "Key" },
    { key: "target_type", label: "Target Type" },
    { key: "target_id", label: "Target ID" },
    { key: "actor_user_id", label: "Actor" },
    { key: "source_turn_id", label: "Source Turn" },
    { key: "created_at", label: "Created" },
  ];
  const changesBadge = document.createElement("div");
  changesBadge.className = "knowledge-runtime-badges";
  changesBadge.appendChild(createKnowledgeBadge("changes", changes.length, "total"));
  elements.knowledgeContent.appendChild(
    createFoldableSettingsSection(
      "Changes",
      changes,
      createKnowledgeSectionBody(
        renderKnowledgeDetailCard(selectedChange),
        createKnowledgeTable(changeColumns, changes, "No knowledge changes found.", {
          itemType: "change",
          getRowId: (row) => row.change_id,
          onSelect: (row) => setKnowledgeSelection("change", row.change_id),
        }),
      ),
      { summaryNode: changesBadge },
    ),
  );
}

function createMemoryRuntimeSection(payload) {
  const counts = payload.counts || {};
  const badges = document.createElement("div");
  badges.className = "knowledge-runtime-badges";
  for (const [label, value] of [
    ["memories", counts.memory_items ?? 0],
    ["sources", counts.source_items ?? 0],
    ["sessions", counts.sessions ?? 0],
    ["compression", counts.compression_runs ?? 0],
  ]) {
    badges.appendChild(createKnowledgeBadge(label, value, "total"));
  }

  const body = document.createElement("div");
  body.className = "knowledge-runtime-body";
  body.appendChild(renderDebugObject({
    enabled: Boolean(payload.enabled),
    db_path: payload.db_path || "",
    db_exists: Boolean(payload.db_exists),
    workspace_path: payload.workspace_path || "",
  }));

  return createFoldableSettingsSection(
    "Memory Runtime",
    {
      enabled: Boolean(payload.enabled),
      db_path: payload.db_path || "",
      db_exists: Boolean(payload.db_exists),
      workspace_path: payload.workspace_path || "",
      counts,
    },
    body,
    { summaryNode: badges },
  );
}

function createMemoryTable(columns, rows, emptyText, options = {}) {
  if (!rows.length) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = emptyText;
    return empty;
  }

  const wrap = document.createElement("div");
  wrap.className = [
    "knowledge-table-wrap",
    options.wrapClassName || "",
  ].filter(Boolean).join(" ");
  const table = document.createElement("table");
  table.className = [
    "knowledge-table",
    options.tableClassName || "",
  ].filter(Boolean).join(" ");

  const thead = document.createElement("thead");
  const headerRow = document.createElement("tr");
  for (const column of columns) {
    const th = document.createElement("th");
    th.textContent = column.label;
    headerRow.appendChild(th);
  }
  thead.appendChild(headerRow);
  table.appendChild(thead);

  const selectionKeys = {
    item: "itemId",
    source: "sourceItemId",
    compression: "compressionId",
  };
  const selectionKey = selectionKeys[options.itemType] || "itemId";

  const tbody = document.createElement("tbody");
  for (const row of rows) {
    const tr = document.createElement("tr");
    const rowId = options.getRowId?.(row);
    if (options.onSelect && rowId) {
      const selected = state.memorySelection?.[selectionKey] === rowId;
      tr.classList.add("knowledge-table-row-clickable");
      tr.classList.toggle("selected", selected);
      tr.tabIndex = 0;
      tr.setAttribute("role", "button");
      tr.setAttribute("aria-pressed", selected ? "true" : "false");
      tr.addEventListener("click", () => options.onSelect(row));
      tr.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          options.onSelect(row);
        }
      });
    }
    for (const column of columns) {
      const td = document.createElement("td");
      const value = column.render ? column.render(row) : row[column.key];
      td.textContent = formatKnowledgeValue(value);
      td.title = td.textContent;
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  wrap.appendChild(table);
  return wrap;
}

function findSelectedMemoryItem(type, rows) {
  const selectionKeys = {
    item: "itemId",
    source: "sourceItemId",
    compression: "compressionId",
  };
  const selectionId = state.memorySelection?.[selectionKeys[type]];
  if (!selectionId) {
    return null;
  }
  const item = rows.find((row) => {
    if (type === "source") return row.source_item_id === selectionId;
    if (type === "compression") return row.compression_id === selectionId;
    return row.memory_id === selectionId;
  });
  return item ? { type, item } : null;
}

function setMemorySelection(type, id) {
  const selectionKeys = {
    item: "itemId",
    source: "sourceItemId",
    compression: "compressionId",
  };
  state.memorySelection = {
    itemId: state.memorySelection?.itemId || null,
    sourceItemId: state.memorySelection?.sourceItemId || null,
    compressionId: state.memorySelection?.compressionId || null,
    [selectionKeys[type] || "itemId"]: id,
  };
  renderMemoryView();
  window.requestAnimationFrame(() => {
    document.getElementById(`memory-detail-card-${type}`)?.scrollIntoView({
      block: "nearest",
      behavior: "smooth",
    });
  });
}

function formatCompressionPromptMessages(messages) {
  if (!Array.isArray(messages) || !messages.length) {
    return "";
  }
  return messages
    .map((message, index) => {
      if (!message || typeof message !== "object") {
        return "";
      }
      const role = String(message.role || `message ${index + 1}`).toUpperCase();
      const content = formatKnowledgeValue(message.content);
      if (!content) {
        return `[${index + 1}] ${role}`;
      }
      return `[${index + 1}] ${role}\n${content}`;
    })
    .filter(Boolean)
    .join("\n\n---\n\n");
}

function buildCompressionSourcePayload(item) {
  return {
    prev_turns: Array.isArray(item.prev_turns) ? item.prev_turns : [],
    target_turns: Array.isArray(item.target_turns) ? item.target_turns : [],
    lookahead_turns: Array.isArray(item.lookahead_turns) ? item.lookahead_turns : [],
    l2_context: Array.isArray(item.l2_context) ? item.l2_context : [],
  };
}

function createCompressionQualityMetric(label, value) {
  const metric = document.createElement("div");
  metric.className = "compression-quality-metric";

  const valueEl = document.createElement("strong");
  valueEl.textContent = formatKnowledgeValue(value) || "0";
  metric.appendChild(valueEl);

  const labelEl = document.createElement("span");
  labelEl.textContent = label;
  metric.appendChild(labelEl);
  return metric;
}

function compactRows(rows) {
  return rows.filter(([, value]) => value !== null && value !== undefined && value !== "");
}

function createCompressionQualitySection(item) {
  const quality = item?.quality;
  if (!quality || quality.available !== true) {
    return null;
  }

  const targetTurns = Array.isArray(quality.target_turns) ? quality.target_turns : [];
  const producedMemories = Array.isArray(quality.produced_memories)
    ? quality.produced_memories
    : [];
  const filteredCandidates = Array.isArray(quality.filtered_candidates)
    ? quality.filtered_candidates
    : [];
  const knowledgeWrites = Array.isArray(quality.related_knowledge_writes)
    ? quality.related_knowledge_writes
    : [];

  const section = document.createElement("section");
  section.className = "compression-quality";

  const header = document.createElement("div");
  header.className = "compression-quality-header";
  const heading = document.createElement("h4");
  heading.textContent = "Compression Quality";
  header.appendChild(heading);
  const hint = document.createElement("p");
  hint.textContent = "Memory decisions and related Knowledge Store writes for this batch.";
  header.appendChild(hint);
  section.appendChild(header);

  const metrics = document.createElement("div");
  metrics.className = "compression-quality-metrics";
  metrics.appendChild(createCompressionQualityMetric("target turns", targetTurns.length));
  metrics.appendChild(createCompressionQualityMetric("produced", producedMemories.length));
  metrics.appendChild(createCompressionQualityMetric("filtered", filteredCandidates.length));
  metrics.appendChild(createCompressionQualityMetric("knowledge writes", knowledgeWrites.length));
  section.appendChild(metrics);

  section.appendChild(
    createKnowledgeCardSection(
      "Target Turns",
      targetTurns,
      "No target-turn detail was recorded.",
      (turn, index) => createKnowledgeMiniCard(
        `Turn ${index + 1}`,
        compactRows([
          ["Source item", turn.source_item_id],
          ["Preview", turn.preview],
        ]),
        "compression-quality-card target",
      ),
    ),
  );

  section.appendChild(
    createKnowledgeCardSection(
      "Produced Memories",
      producedMemories,
      "No memory item was produced for these turns.",
      (memory, index) => createKnowledgeMiniCard(
        `Memory ${index + 1}`,
        compactRows([
          ["Text", memory?.text ?? memory?.memory ?? memory?.content],
          ["Citations", Array.isArray(memory?.citations) ? memory.citations.join(", ") : ""],
        ]),
        "compression-quality-card produced",
      ),
    ),
  );

  section.appendChild(
    createKnowledgeCardSection(
      "Filtered Candidates",
      filteredCandidates,
      "No candidate was filtered by the write guardrails.",
      (candidate, index) => createKnowledgeMiniCard(
        candidate?.drop_reason || `Candidate ${index + 1}`,
        compactRows([
          ["Text", candidate?.text ?? candidate?.memory ?? candidate?.content],
          ["Reason", candidate?.drop_reason],
          ["Citations", Array.isArray(candidate?.citations) ? candidate.citations.join(", ") : ""],
        ]),
        "compression-quality-card filtered",
      ),
    ),
  );

  section.appendChild(
    createKnowledgeCardSection(
      "Related Knowledge Writes",
      knowledgeWrites,
      "No Knowledge Store write occurred in these target turns.",
      (write, index) => {
        const title = write?.predicate
          || (write?.entity_type ? `entity:${write.entity_type}` : "Knowledge write")
          || `Write ${index + 1}`;
        return createKnowledgeMiniCard(
          title,
          compactRows([
            ["Operation", write?.operation],
            ["Kind", write?.kind],
            ["Status", write?.status],
            ["Sensitivity", write?.sensitivity ?? write?.default_sensitivity],
            ["Entity ID", write?.entity_id],
            ["Subject", write?.subject_entity_id],
            ["Object", write?.object_entity_id],
            ["Source item", write?.source_item_id],
          ]),
          "compression-quality-card knowledge",
        );
      },
    ),
  );

  return section;
}

function renderMemoryDetailCard(selected) {
  if (!selected) {
    return null;
  }
  const { type, item } = selected;
  const isSource = type === "source";
  const isCompression = type === "compression";
  const title = isSource
    ? item.preview || item.source_item_id || "Source Item"
    : isCompression
    ? item.target_preview || item.produced_preview || item.compression_id || "Compression Run"
    : item.text || item.memory_id || "Memory Item";
  const subtitle = isSource
    ? `${item.source_type || "source"} · ${item.session_key || item.session_id || ""}`
    : isCompression
    ? `${item.success ? "success" : "failed"} · ${item.session_key || ""}`
    : `${item.memory_level || "memory"} · ${item.memory_kind || "memory"}`;
  const fields = isSource
    ? [
        ["Source Item ID", item.source_item_id],
        ["Session", item.session_key || item.session_id],
        ["Type", item.source_type],
        ["Messages", item.message_count],
        ["Created", item.created_at],
      ]
    : isCompression
    ? [
        ["Compression ID", item.compression_id],
        ["Session", item.session_key],
        ["Success", item.success],
        ["Target Turns", item.target_turn_count],
        ["Produced Items", item.produced_item_count],
        ["Filtered Items", item.filtered_item_count],
        ["Latency ms", item.latency_ms],
        ["Model", item.model],
        ["Trace", item.trace_status || (item.has_trace ? "available" : "unknown")],
        ["Started", item.started_at],
        ["Finished", item.finished_at],
        ["Error", item.error],
      ]
    : [
        ["Memory ID", item.memory_id],
        ["Level", item.memory_level],
        ["Kind", item.memory_kind],
        ["Session", item.session_key || item.session_id],
        ["Source Item", item.source_item_id],
        ["Created", item.created_at],
      ];

  const card = document.createElement("article");
  card.className = `knowledge-detail-card item memory-detail-card ${type}`.trim();
  card.id = `memory-detail-card-${type}`;

  const header = document.createElement("div");
  header.className = "knowledge-detail-header";
  const titleWrap = document.createElement("div");
  const eyebrow = document.createElement("p");
  eyebrow.className = "eyebrow";
  eyebrow.textContent = type === "item" ? "Memory Item" : isSource ? "Source Item" : "Compression Run";
  titleWrap.appendChild(eyebrow);
  const heading = document.createElement("h3");
  heading.textContent = formatKnowledgeValue(title) || "Memory Detail";
  titleWrap.appendChild(heading);
  const subtitleEl = document.createElement("p");
  subtitleEl.className = "knowledge-detail-subtitle";
  subtitleEl.textContent = subtitle;
  titleWrap.appendChild(subtitleEl);
  header.appendChild(titleWrap);
  card.appendChild(header);

  const grid = document.createElement("div");
  grid.className = "knowledge-card-grid";
  for (const [label, value] of fields) {
    grid.appendChild(createKnowledgeCardField(label, value));
  }
  card.appendChild(grid);

  const longText = type === "item"
    ? createKnowledgeLongTextBlock("Memory Text", item.text)
    : isSource
    ? createKnowledgeLongTextBlock("Source Preview", item.preview)
    : createKnowledgeLongTextBlock("Target Turns", item.target_preview);
  if (longText) {
    card.appendChild(longText);
  }
  if (isCompression) {
    if (item.has_trace === false) {
      const missing = createKnowledgeLongTextBlock(
        "Compression Trace",
        "Full compression trace detail is not available. This can happen when tracing was disabled, the trace file was deleted, or only an index summary exists. The memory inspector can still show summary fields safely.",
      );
      if (missing) {
        card.appendChild(missing);
      }
    }

    const quality = createCompressionQualitySection(item);
    if (quality) {
      card.appendChild(quality);
    }

    const sourcePayload = buildCompressionSourcePayload(item);
    const sourceDetail = createMemoryDebugDetails(
      "Raw Compression Source",
      sourcePayload,
    );
    if (sourceDetail) {
      card.appendChild(sourceDetail);
    }

    const promptText = formatCompressionPromptMessages(item.prompt_messages);
    const promptBlock = createMemoryPreTextBlock("Final Compression Prompt", promptText);
    if (promptBlock) {
      card.appendChild(promptBlock);
    }

    const rawOutput = createMemoryPreTextBlock("Raw LLM Output", item.raw_llm_output);
    if (rawOutput) {
      card.appendChild(rawOutput);
    }

    for (const [label, value] of [
      ["Produced Memories", item.produced_preview],
      ["Filtered Candidates", item.filtered_preview],
    ]) {
      const block = createKnowledgeLongTextBlock(label, value);
      if (block) {
        card.appendChild(block);
      }
    }

    const parsedDetail = createMemoryDebugDetails("Parsed Compression Items", {
      produced_items: Array.isArray(item.produced_items) ? item.produced_items : [],
      filtered_items: Array.isArray(item.filtered_items) ? item.filtered_items : [],
    });
    if (parsedDetail) {
      card.appendChild(parsedDetail);
    }
  }

  const raw = document.createElement("details");
  raw.className = "knowledge-card-raw";
  const summary = document.createElement("summary");
  summary.textContent = "All fields";
  raw.appendChild(summary);
  raw.appendChild(renderDebugObject(item, 0, { collapsibleTopLevelFields: true }));
  card.appendChild(raw);
  return card;
}

function createMemorySectionBadge(label, value) {
  const badges = document.createElement("div");
  badges.className = "knowledge-runtime-badges";
  badges.appendChild(createKnowledgeBadge(label, value, "total"));
  return badges;
}

function getMemorySessionOptions(payload) {
  const seen = new Set();
  const options = [];
  const addOption = (sessionKey, sessionId) => {
    const key = String(sessionKey || sessionId || "").trim();
    if (!key || seen.has(key)) {
      return;
    }
    seen.add(key);
    options.push({
      value: key,
      label: key,
      sessionId: sessionId || "",
    });
  };

  for (const session of Array.isArray(payload.sessions) ? payload.sessions : []) {
    addOption(session.session_key, session.session_id);
  }
  for (const row of Array.isArray(payload.memory_items) ? payload.memory_items : []) {
    addOption(row.session_key, row.session_id);
  }
  for (const row of Array.isArray(payload.source_items) ? payload.source_items : []) {
    addOption(row.session_key, row.session_id);
  }
  for (const row of Array.isArray(payload.compression_runs) ? payload.compression_runs : []) {
    addOption(row.session_key, "");
  }
  return options;
}

function memoryRowMatchesSession(row, sessionKey) {
  if (!sessionKey || sessionKey === "__all__") {
    return true;
  }
  return row.session_key === sessionKey || row.session_id === sessionKey;
}

function createMemorySessionFilter(payload, options) {
  const wrapper = document.createElement("div");
  wrapper.className = "memory-filter-bar";

  const label = document.createElement("label");
  label.className = "memory-session-filter";

  const labelText = document.createElement("span");
  labelText.textContent = "Session";
  label.appendChild(labelText);

  const select = document.createElement("select");
  select.className = "memory-session-select";

  const all = document.createElement("option");
  all.value = "__all__";
  all.textContent = "All sessions";
  select.appendChild(all);

  for (const option of options) {
    const el = document.createElement("option");
    el.value = option.value;
    el.textContent = option.sessionId
      ? `${option.label} · ${option.sessionId}`
      : option.label;
    select.appendChild(el);
  }
  select.value = state.memorySessionFilter || "";
  select.addEventListener("change", () => {
    state.memorySessionFilter = select.value;
    loadMemory();
  });
  label.appendChild(select);
  wrapper.appendChild(label);

  const counts = payload.counts || {};
  const summary = document.createElement("span");
  summary.className = "memory-filter-summary";
  summary.textContent = state.memorySessionFilter && state.memorySessionFilter !== "__all__"
    ? `Filtered to ${state.memorySessionFilter}`
    : `${counts.memory_items ?? 0} memories across ${counts.sessions ?? 0} sessions`;
  wrapper.appendChild(summary);

  return wrapper;
}

function renderMemoryView() {
  renderInspectorTabs();
  const payload = state.memoryData;
  elements.memoryContent.innerHTML = "";

  if (!payload) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = "No memory snapshot loaded yet.";
    elements.memoryContent.appendChild(empty);
    return;
  }

  if (!payload.enabled) {
    const empty = document.createElement("p");
    empty.className = "settings-empty";
    empty.textContent = "Memstore is disabled in config.";
    elements.memoryContent.appendChild(empty);
    return;
  }

  const note = document.createElement("p");
  note.className = "settings-note";
  note.textContent =
    "Memory is shown as compressed semantic items plus their source turns. Click a row to inspect the stored text, lineage fields, and raw payload.";
  elements.memoryContent.appendChild(note);

  const sessionOptions = getMemorySessionOptions(payload);
  const sessionValues = new Set(sessionOptions.map((option) => option.value));
  sessionValues.add("__all__");
  if (!state.memorySessionFilter && payload.selected_session_key) {
    state.memorySessionFilter =
      payload.selected_session_key === "all" ? "__all__" : payload.selected_session_key;
  }
  if (state.memorySessionFilter && !sessionValues.has(state.memorySessionFilter)) {
    state.memorySessionFilter =
      payload.default_session_key && sessionValues.has(payload.default_session_key)
        ? payload.default_session_key
        : "";
  }
  elements.memoryContent.appendChild(
    createMemorySessionFilter(payload, sessionOptions),
  );

  const allMemoryItems = Array.isArray(payload.memory_items) ? payload.memory_items : [];
  const allSourceItems = Array.isArray(payload.source_items) ? payload.source_items : [];
  const allCompressionRuns = Array.isArray(payload.compression_runs)
    ? payload.compression_runs
    : [];
  const memoryItems = allMemoryItems.filter((row) =>
    memoryRowMatchesSession(row, state.memorySessionFilter),
  );
  const sourceItems = allSourceItems.filter((row) =>
    memoryRowMatchesSession(row, state.memorySessionFilter),
  );
  const compressionRuns = allCompressionRuns.filter((row) =>
    memoryRowMatchesSession(row, state.memorySessionFilter),
  );
  let selectedMemory = findSelectedMemoryItem("item", memoryItems);
  let selectedSource = findSelectedMemoryItem("source", sourceItems);
  let selectedCompression = findSelectedMemoryItem("compression", compressionRuns);
  if (state.memorySelection?.itemId && !selectedMemory) {
    state.memorySelection.itemId = null;
    selectedMemory = null;
  }
  if (state.memorySelection?.sourceItemId && !selectedSource) {
    state.memorySelection.sourceItemId = null;
    selectedSource = null;
  }
  if (state.memorySelection?.compressionId && !selectedCompression) {
    state.memorySelection.compressionId = null;
    selectedCompression = null;
  }

  elements.memoryContent.appendChild(createMemoryRuntimeSection(payload));

  const memoryColumns = [
    { key: "text", label: "Memory Text" },
    { key: "memory_level", label: "Level" },
    { key: "memory_kind", label: "Kind" },
    { key: "session_key", label: "Session" },
    { key: "source_item_id", label: "Source Item" },
    { key: "created_at", label: "Created" },
  ];
  elements.memoryContent.appendChild(
    createFoldableSettingsSection(
      "Memory Items",
      memoryItems,
      createKnowledgeSectionBody(
        renderMemoryDetailCard(selectedMemory),
        createMemoryTable(memoryColumns, memoryItems, "No memory items found.", {
          itemType: "item",
          getRowId: (row) => row.memory_id,
          onSelect: (row) => setMemorySelection("item", row.memory_id),
        }),
      ),
      { summaryNode: createMemorySectionBadge("memories", memoryItems.length) },
    ),
  );

  const sourceColumns = [
    { key: "preview", label: "Preview" },
    { key: "session_key", label: "Session" },
    { key: "message_count", label: "Messages" },
    { key: "source_type", label: "Type" },
    { key: "source_item_id", label: "Source Item ID" },
    { key: "created_at", label: "Created" },
  ];
  elements.memoryContent.appendChild(
    createFoldableSettingsSection(
      "Source Items",
      sourceItems,
      createKnowledgeSectionBody(
        renderMemoryDetailCard(selectedSource),
        createMemoryTable(sourceColumns, sourceItems, "No source items found.", {
          itemType: "source",
          getRowId: (row) => row.source_item_id,
          onSelect: (row) => setMemorySelection("source", row.source_item_id),
        }),
      ),
      { summaryNode: createMemorySectionBadge("sources", sourceItems.length) },
    ),
  );

  const compressionColumns = [
    { key: "target_preview", label: "Target Turns" },
    { key: "produced_preview", label: "Produced Memories" },
    { key: "filtered_preview", label: "Filtered Candidates" },
    { key: "session_key", label: "Session" },
    {
      key: "success",
      label: "Status",
      render: (row) => (row.success ? "ok" : "error"),
    },
    { key: "target_turn_count", label: "Turns" },
    { key: "produced_item_count", label: "Items" },
    { key: "filtered_item_count", label: "Filtered" },
    { key: "latency_ms", label: "Latency ms" },
    { key: "started_at", label: "Started" },
  ];
  elements.memoryContent.appendChild(
    createFoldableSettingsSection(
      "Compression Runs",
      compressionRuns,
      createKnowledgeSectionBody(
        renderMemoryDetailCard(selectedCompression),
        createMemoryTable(
          compressionColumns,
          compressionRuns,
          "No compression runs found.",
          {
            itemType: "compression",
            getRowId: (row) => row.compression_id,
            onSelect: (row) => setMemorySelection("compression", row.compression_id),
          },
        ),
      ),
      { summaryNode: createMemorySectionBadge("runs", compressionRuns.length) },
    ),
  );
}

async function loadSettings() {
  setSettingsStatus("connecting", "Loading settings...");
  try {
    const response = await fetch("/debug/settings", {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) {
      throw new Error(`Failed to load settings (${response.status})`);
    }
    state.settingsData = await response.json();
    setSettingsStatus("connected", "Loaded");
    renderSettingsView();
  } catch (error) {
    state.settingsData = null;
    setSettingsStatus("disconnected", error.message || "Failed to load settings.");
    renderSettingsView();
  }
}

async function loadKnowledge() {
  setKnowledgeStatus("connecting", "Loading knowledge...");
  try {
    const endpoint = new URL("/debug/knowledge", window.location.origin);
    endpoint.searchParams.set(
      "include_sensitive",
      elements.knowledgeIncludeSensitive.checked ? "true" : "false",
    );
    const response = await fetch(endpoint.toString(), {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) {
      throw new Error(`Failed to load knowledge (${response.status})`);
    }
    state.knowledgeData = await response.json();
    try {
      const doctorResponse = await fetch("/debug/knowledge/doctor/report", {
        method: "GET",
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!doctorResponse.ok) {
        throw new Error(`Failed to load doctor report (${doctorResponse.status})`);
      }
      state.knowledgeDoctorData = await doctorResponse.json();
    } catch (doctorError) {
      state.knowledgeDoctorData = {
        error: doctorError.message || "Failed to load doctor report.",
      };
    }
    setKnowledgeStatus("connected", "Loaded");
    renderKnowledgeView();
  } catch (error) {
    state.knowledgeData = null;
    state.knowledgeDoctorData = null;
    setKnowledgeStatus("disconnected", error.message || "Failed to load knowledge.");
    renderKnowledgeView();
  }
}

async function loadMemory() {
  setMemoryStatus("connecting", "Loading memory...");
  try {
    const endpoint = new URL("/debug/memory", window.location.origin);
    if (state.memorySessionFilter) {
      endpoint.searchParams.set(
        "session_key",
        state.memorySessionFilter === "__all__" ? "all" : state.memorySessionFilter,
      );
    }
    const response = await fetch(endpoint.toString(), {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) {
      throw new Error(`Failed to load memory (${response.status})`);
    }
    state.memoryData = await response.json();
    setMemoryStatus("connected", "Loaded");
    renderMemoryView();
  } catch (error) {
    state.memoryData = null;
    setMemoryStatus("disconnected", error.message || "Failed to load memory.");
    renderMemoryView();
  }
}

async function runKnowledgeDoctor({ includeInfo = false } = {}) {
  setKnowledgeStatus("connecting", "Running doctor...");
  const response = await fetch("/debug/knowledge/doctor/run", {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    cache: "no-store",
    body: JSON.stringify({ include_info: includeInfo }),
  });
  if (!response.ok) {
    throw new Error(`Failed to run doctor (${response.status})`);
  }
  state.knowledgeDoctorData = await response.json();
  setKnowledgeStatus("connected", "Doctor report generated");
  renderKnowledgeView();
}

async function openSettingsView() {
  state.currentView = "settings";
  state.activeTraceId = null;
  render();
  await loadSettings();
}

async function openInspectorView(section = "knowledge") {
  state.currentView = "inspector";
  state.inspectorSection = section;
  state.activeTraceId = null;
  render();
  if (state.inspectorSection === "knowledge") {
    await loadKnowledge();
  } else if (state.inspectorSection === "memory") {
    await loadMemory();
  }
}

async function selectInspectorSection(section) {
  state.inspectorSection = section;
  render();
  if (section === "knowledge") {
    await loadKnowledge();
  } else if (section === "memory") {
    await loadMemory();
  }
}

function openChatView() {
  state.currentView = "chat";
  render();
}

function toggleSettingsView() {
  if (state.currentView !== "chat") {
    openChatView();
    return;
  }
  openSettingsView().catch((error) => {
    setSettingsStatus("disconnected", error.message || "Failed to load settings.");
  });
}

function applyDebugLayout(isOpen) {
  if (!isOpen) {
    elements.debugResizer.classList.add("hidden");
    elements.debugPanel.classList.add("hidden");
    elements.debugPanel.style.width = "";
    return;
  }

  const width = loadDebugPanelWidth();
  elements.debugPanel.style.width = `${width}px`;
  elements.debugResizer.classList.remove("hidden");
  elements.debugPanel.classList.remove("hidden");
}

function showDebugPanelShell(title, statusText) {
  applyDebugLayout(true);
  setDebugSelectionMeta(getDebugPanelSessionId() || state.activeSessionId, null, title);
  showDebugPanelNote(statusText, statusText && statusText !== "Loading trace..." ? "error" : "neutral");
}

async function requestTrace(traceId) {
  if (state.tracesById[traceId]) {
    return state.tracesById[traceId];
  }
  if (!isSocketOpen()) {
    throw new Error("WebSocket is not connected.");
  }

  const requestId = randomId("trace-req-");
  const promise = new Promise((resolve, reject) => {
    pendingTraceRequests.set(requestId, { resolve, reject });
    window.setTimeout(() => {
      if (!pendingTraceRequests.has(requestId)) {
        return;
      }
      pendingTraceRequests.delete(requestId);
      reject(new Error("Timed out waiting for trace response."));
    }, 5000);
  });

  ws.send(
    JSON.stringify(
      makeTraceGet({
        sessionId: state.activeSessionId,
        traceId,
        requestId,
      }),
    ),
  );

  return promise;
}

async function openTrace(traceId, turnId, sessionId = state.activeSessionId) {
  state.activeTraceId = traceId;
  if (sessionId) {
    loadRecentTraces(sessionId).catch(() => {
      // keep the trace panel usable even if the recent-list fetch fails
    });
  }
  showDebugPanelShell(turnId ? `${turnId}` : traceId, "Loading trace...");
  renderDebugTraceNav();
  await requestTrace(traceId);
  renderDebugPanel();
}

function bindSidebarResizer() {
  let dragging = false;

  const onMove = (event) => {
    if (!dragging) return;
    const shellRect = elements.shell.getBoundingClientRect();
    const desiredWidth = event.clientX - shellRect.left;
    setSidebarWidth(desiredWidth);
  };

  const stopDragging = () => {
    if (!dragging) return;
    dragging = false;
    elements.sidebarResizer.classList.remove("dragging");
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", stopDragging);
  };

  elements.sidebarResizer.addEventListener("pointerdown", (event) => {
    dragging = true;
    elements.sidebarResizer.classList.add("dragging");
    elements.sidebarResizer.setPointerCapture?.(event.pointerId);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", stopDragging);
    event.preventDefault();
  });
}

function bindDebugResizer() {
  let dragging = false;

  const onMove = (event) => {
    if (!dragging) {
      return;
    }
    const shellRect = elements.contentShell.getBoundingClientRect();
    const desiredWidth = shellRect.right - event.clientX;
    setDebugPanelWidth(desiredWidth);
  };

  const stopDragging = () => {
    if (!dragging) {
      return;
    }
    dragging = false;
    elements.debugResizer.classList.remove("dragging");
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", stopDragging);
  };

  elements.debugResizer.addEventListener("pointerdown", (event) => {
    if (window.innerWidth <= 960) {
      return;
    }
    dragging = true;
    elements.debugResizer.classList.add("dragging");
    elements.debugResizer.setPointerCapture?.(event.pointerId);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", stopDragging);
    event.preventDefault();
  });
}

function render() {
  elements.wsUrl.value = state.wsUrl;
  elements.chatListStatus.textContent = state.chatListStatus.text;
  elements.chatListStatus.className = `status ${state.chatListStatus.kind}`;
  renderChatList();
  renderHeader();
  const showingSettings = state.currentView === "settings";
  const showingInspector = state.currentView === "inspector";
  const showingUtilityView = showingSettings || showingInspector;
  elements.chatView.classList.toggle("hidden", showingUtilityView);
  elements.settingsView.classList.toggle("hidden", !showingSettings);
  elements.inspectorView.classList.toggle("hidden", !showingInspector);
  if (showingSettings) {
    renderSettingsView();
    applyDebugLayout(false);
    return;
  }
  if (showingInspector) {
    renderInspectorTabs();
    if (state.inspectorSection === "knowledge") {
      renderKnowledgeView();
    } else if (state.inspectorSection === "memory") {
      renderMemoryView();
    }
    applyDebugLayout(false);
    return;
  }
  renderTranscript();
  renderAttachmentPreview();
  renderDebugPanel();
}

function extractTranscriptContent(content) {
  if (typeof content === "string") {
    return { text: content, media: [] };
  }
  if (!Array.isArray(content)) {
    return { text: "", media: [] };
  }

  const textParts = [];
  const media = [];
  for (const item of content) {
    if (!item || typeof item !== "object") {
      continue;
    }
    if (item.type === "text" && typeof item.text === "string") {
      textParts.push(item.text);
    } else if (
      item.type === "image_url" &&
      item.image_url &&
      typeof item.image_url.url === "string"
    ) {
      media.push(item.image_url.url);
    }
  }
  return { text: textParts.join("\n\n"), media };
}

function transcriptEntryToUiMessage(entry) {
  const { text, media } = extractTranscriptContent(entry.content);
  const role = typeof entry.role === "string" ? entry.role : "unknown";
  if (role === "system") {
    return null;
  }
  const metadata = entry.metadata && typeof entry.metadata === "object" ? entry.metadata : {};
  const turnId =
    typeof entry.turn_id === "string"
      ? entry.turn_id
      : typeof metadata.turn_id === "string"
        ? metadata.turn_id
        : null;
  const traceId =
    typeof entry.trace_id === "string"
      ? entry.trace_id
      : typeof metadata.trace_id === "string"
        ? metadata.trace_id
        : null;
  return {
    id: entry.message_id || randomId("msg-"),
    kind: role,
    roleLabel: role,
    text,
    media,
    timestamp: entry.timestamp || new Date().toISOString(),
    toolCalls: Array.isArray(entry.tool_calls) ? entry.tool_calls : [],
    toolCallId: typeof entry.tool_call_id === "string" ? entry.tool_call_id : null,
    name: typeof entry.name === "string" ? entry.name : null,
    metadata,
    turnId,
    traceId,
  };
}

function hasVisibleContent(entry) {
  return Boolean(
    (typeof entry.text === "string" && entry.text.trim()) || (Array.isArray(entry.media) && entry.media.length),
  );
}

function isAssistantToolCallEntry(entry) {
  return entry.kind === "assistant" && Array.isArray(entry.toolCalls) && entry.toolCalls.length > 0;
}

function isFinalAssistantEntry(entry) {
  return entry.kind === "assistant" && !isAssistantToolCallEntry(entry) && hasVisibleContent(entry);
}

function createTurnCard(baseEntry) {
  return {
    id: baseEntry.turnId || baseEntry.id || randomId("turn-"),
    turnId: baseEntry.turnId || null,
    traceId: baseEntry.traceId || null,
    startedAt: baseEntry.timestamp || null,
    completedAt: null,
    userMessage: null,
    processItems: [],
    finalMessage: null,
  };
}

function collectToolNames(entry) {
  if (entry.kind === "tool" && entry.name) {
    return [entry.name];
  }
  if (!Array.isArray(entry.toolCalls) || !entry.toolCalls.length) {
    return [];
  }
  return entry.toolCalls
    .map((toolCall) => toolCall?.function?.name || toolCall?.name || "")
    .filter(Boolean);
}

function summarizeProcessItem(entry) {
  if (entry.kind === "progress") {
    return summarizeMessageText(entry.text || "Working...", "Working...");
  }
  if (entry.kind === "tool") {
    return entry.name ? `Tool: ${entry.name}` : "Tool activity";
  }
  if (isAssistantToolCallEntry(entry)) {
    const toolNames = collectToolNames(entry);
    if (toolNames.length) {
      return `Assistant requested ${toolNames.join(", ")}`;
    }
    return "Assistant requested tool calls";
  }
  if (entry.kind === "error") {
    return summarizeMessageText(entry.text || "Error", "Error");
  }
  if (hasVisibleContent(entry)) {
    return summarizeMessageText(entry.text || "", "Intermediate activity");
  }
  return "Intermediate activity";
}

function buildProcessSummary(turn) {
  const toolNames = new Set();
  for (const item of turn.processItems) {
    for (const name of collectToolNames(item)) {
      toolNames.add(name);
    }
  }
  if (toolNames.size) {
    return `Used tools: ${Array.from(toolNames).join(", ")}`;
  }
  if (turn.processItems.length) {
    return summarizeProcessItem(turn.processItems[turn.processItems.length - 1]);
  }
  return "Intermediate activity";
}

function buildTurnCards(messages) {
  const turns = [];
  let currentTurn = null;

  const ensureTurn = (entry) => {
    if (currentTurn) {
      return currentTurn;
    }
    currentTurn = createTurnCard(entry);
    return currentTurn;
  };

  for (const entry of messages) {
    if (entry.kind === "user") {
      if (currentTurn) {
        turns.push(currentTurn);
      }
      currentTurn = createTurnCard(entry);
      currentTurn.userMessage = entry;
      continue;
    }

    const turn = ensureTurn(entry);
    turn.turnId = turn.turnId || entry.turnId || null;
    turn.traceId = turn.traceId || entry.traceId || null;

    if (entry.kind === "error") {
      turn.finalMessage = entry;
      turn.completedAt = entry.timestamp || turn.completedAt;
      continue;
    }

    if (isFinalAssistantEntry(entry)) {
      if (turn.finalMessage && turn.finalMessage.kind === "assistant") {
        turn.processItems.push(turn.finalMessage);
      }
      turn.finalMessage = entry;
      turn.completedAt = entry.timestamp || turn.completedAt;
      continue;
    }

    turn.processItems.push(entry);
  }

  if (currentTurn) {
    turns.push(currentTurn);
  }
  return turns;
}

function normalizeTraceMatchText(value) {
  return String(value || "").replaceAll(/\s+/g, " ").trim();
}

function traceSummaryMatchesUserText(summary, userText) {
  const summaryText = normalizeTraceMatchText(summary?.request_summary);
  const normalizedUserText = normalizeTraceMatchText(userText);
  if (!summaryText || !normalizedUserText) {
    return false;
  }
  if (summaryText === normalizedUserText) {
    return true;
  }
  if (summaryText.endsWith("...")) {
    return normalizedUserText.startsWith(summaryText.slice(0, -3));
  }
  return summaryText.length >= 40 && normalizedUserText.startsWith(summaryText);
}

function hydrateRecoveredTraceIds(messages, traceSummaries) {
  if (!Array.isArray(traceSummaries) || !traceSummaries.length) {
    return messages;
  }

  const nextMessages = messages.map((message) => ({ ...message }));
  const availableSummaries = traceSummaries.filter(
    (summary) => summary && typeof summary.trace_id === "string" && summary.trace_id,
  );

  for (const turn of buildTurnCards(nextMessages)) {
    if (turn.traceId) {
      continue;
    }

    let summaryIndex = -1;
    if (turn.turnId) {
      summaryIndex = availableSummaries.findIndex((summary) => summary.turn_id === turn.turnId);
    }
    if (summaryIndex < 0) {
      summaryIndex = availableSummaries.findIndex((summary) =>
        traceSummaryMatchesUserText(summary, turn.userMessage?.text || ""),
      );
    }
    if (summaryIndex < 0) {
      continue;
    }

    const [summary] = availableSummaries.splice(summaryIndex, 1);
    const traceId = summary.trace_id;
    const turnId = typeof summary.turn_id === "string" ? summary.turn_id : turn.turnId;
    for (const item of [turn.userMessage, ...turn.processItems, turn.finalMessage]) {
      if (!item) {
        continue;
      }
      item.turnId = item.turnId || turnId || null;
      item.traceId = item.traceId || traceId;
    }
  }

  return nextMessages;
}

function messageMergeSlot(message) {
  if (message.kind === "assistant" && isAssistantToolCallEntry(message)) {
    return "assistant-tool";
  }
  if (message.kind === "assistant" && isFinalAssistantEntry(message)) {
    return "assistant-final";
  }
  if (message.kind === "tool") {
    return `tool:${message.toolCallId || message.name || ""}`;
  }
  return message.kind || "unknown";
}

function messageStableKey(message) {
  if (!message) {
    return null;
  }
  if (message.turnId) {
    return [
      "turn",
      message.turnId,
      messageMergeSlot(message),
      normalizeTraceMatchText(message.text).slice(0, 160),
    ].join(":");
  }
  return message.id ? `id:${message.id}` : null;
}

function messageTurnSlotKey(message) {
  if (!message?.turnId) {
    return null;
  }
  return `turn:${message.turnId}:${messageMergeSlot(message)}`;
}

function mergeRecoveredMessage(remote, local) {
  const merged = {
    ...local,
    ...remote,
    turnId: remote.turnId || local.turnId || null,
    traceId: remote.traceId || local.traceId || null,
  };
  if ((!Array.isArray(remote.media) || !remote.media.length) && Array.isArray(local.media)) {
    merged.media = local.media;
  }
  if (local.voiceAudioPath && !remote.voiceAudioPath) {
    merged.voiceAudioPath = local.voiceAudioPath;
  }
  if (local.transcription && !remote.transcription) {
    merged.transcription = local.transcription;
  }
  if (!remote.status) {
    delete merged.status;
  }
  return merged;
}

function compareMessagesByTimestamp(a, b) {
  const aTime = new Date(a.timestamp || 0).getTime();
  const bTime = new Date(b.timestamp || 0).getTime();
  if (Number.isFinite(aTime) && Number.isFinite(bTime) && aTime !== bTime) {
    return aTime - bTime;
  }
  return 0;
}

function mergeRecoveredMessages(sessionId, recoveredMessages) {
  const existingMessages = state.messagesBySession[sessionId] || [];
  if (!existingMessages.length) {
    return recoveredMessages;
  }

  const merged = recoveredMessages.map((message) => ({ ...message }));
  const indexByStableKey = new Map();
  const indexByTurnSlotKey = new Map();
  const remember = (message, index) => {
    const stableKey = messageStableKey(message);
    if (stableKey && !indexByStableKey.has(stableKey)) {
      indexByStableKey.set(stableKey, index);
    }
    const turnSlotKey = messageTurnSlotKey(message);
    if (turnSlotKey && !indexByTurnSlotKey.has(turnSlotKey)) {
      indexByTurnSlotKey.set(turnSlotKey, index);
    }
  };

  merged.forEach(remember);

  for (const localMessage of existingMessages) {
    const stableKey = messageStableKey(localMessage);
    const turnSlotKey = messageTurnSlotKey(localMessage);
    const stableIndex = stableKey ? indexByStableKey.get(stableKey) : undefined;
    const turnSlotIndex = turnSlotKey ? indexByTurnSlotKey.get(turnSlotKey) : undefined;
    const existingIndex = stableIndex ?? turnSlotIndex;

    if (typeof existingIndex === "number") {
      merged[existingIndex] = mergeRecoveredMessage(merged[existingIndex], localMessage);
      remember(merged[existingIndex], existingIndex);
      continue;
    }

    const nextIndex = merged.length;
    merged.push(localMessage);
    remember(localMessage, nextIndex);
  }

  merged.sort(compareMessagesByTimestamp);
  return merged;
}

function createTurnDebugButton(traceId, turnId) {
  const debugBtn = document.createElement("button");
  debugBtn.className = "message-debug-btn";
  debugBtn.type = "button";
  debugBtn.textContent = "Debug";
  debugBtn.addEventListener("click", () => {
    openTrace(traceId, turnId).catch((error) => {
      showDebugPanelShell(turnId || traceId, error.message || "Failed to load trace.");
    });
  });
  return debugBtn;
}

function renderConversationBubble(
  entry,
  {
    traceId = null,
    turnId = null,
    showDebug = false,
    bodyPrefixExtras = [],
    bodyExtras = [],
  } = {},
) {
  const node = elements.messageTemplate.content.firstElementChild.cloneNode(true);
  node.classList.add(entry.kind);
  const meta = node.querySelector(".message-meta");
  const metaMain = document.createElement("div");
  metaMain.className = "message-meta-main";
  metaMain.innerHTML = `
    <span>${entry.roleLabel || entry.kind}</span>
    <span>${new Date(entry.timestamp).toLocaleTimeString()}</span>
  `;
  meta.appendChild(metaMain);

  const metaActions = document.createElement("div");
  metaActions.className = "message-meta-actions";
  if (showDebug && traceId) {
    metaActions.appendChild(createTurnDebugButton(traceId, turnId));
  }
  meta.appendChild(metaActions);

  const body = node.querySelector(".message-body");
  for (const extraNode of bodyPrefixExtras) {
    body.appendChild(extraNode);
  }
  if (entry.text) {
    const textBlock = document.createElement("div");
    textBlock.className = "message-text";
    textBlock.textContent = entry.text;
    body.appendChild(textBlock);
  }
  for (const item of entry.media || []) {
    const img = document.createElement("img");
    img.src = item.previewUrl || item;
    img.alt = "attachment preview";
    body.appendChild(img);
  }
  if (entry.voiceAudioPath) {
    body.appendChild(renderVoiceAudioPlayer(entry.voiceAudioPath, entry.transcription));
  }
  if (entry.status) {
    const status = document.createElement("div");
    status.className = "message-meta";
    status.textContent = `status: ${entry.status}`;
    body.appendChild(status);
  }
  for (const extraNode of bodyExtras) {
    body.appendChild(extraNode);
  }
  return node;
}

function renderProcessItem(entry) {
  const item = document.createElement("div");
  item.className = `process-item ${entry.kind || "unknown"}`;

  const meta = document.createElement("div");
  meta.className = "process-item-meta";

  const label = document.createElement("span");
  label.className = `process-item-label role-${entry.kind || "unknown"}`;
  if (entry.kind === "progress") {
    label.textContent = "progress";
  } else if (entry.kind === "tool" && entry.name) {
    label.textContent = `tool: ${entry.name}`;
  } else if (isAssistantToolCallEntry(entry)) {
    const names = collectToolNames(entry);
    label.textContent = names.length ? `assistant tool call: ${names.join(", ")}` : "assistant tool call";
  } else {
    label.textContent = entry.roleLabel || entry.kind || "process";
  }
  meta.appendChild(label);

  const time = document.createElement("span");
  time.className = "process-item-time";
  time.textContent = new Date(entry.timestamp).toLocaleTimeString();
  meta.appendChild(time);

  item.appendChild(meta);

  if (entry.text) {
    const body = document.createElement("div");
    body.className = "process-item-body";
    body.textContent = entry.text;
    item.appendChild(body);
  }

  if (Array.isArray(entry.media) && entry.media.length) {
    const mediaWrap = document.createElement("div");
    mediaWrap.className = "process-item-media";
    for (const media of entry.media) {
      const img = document.createElement("img");
      img.src = media.previewUrl || media;
      img.alt = "attachment preview";
      mediaWrap.appendChild(img);
    }
    item.appendChild(mediaWrap);
  }

  return item;
}

function renderProcessFold(turn, { showDebug = false } = {}) {
  const details = document.createElement("details");
  details.className = "turn-process";

  const summary = document.createElement("summary");
  summary.className = "turn-process-summary";

  const summaryMain = document.createElement("span");
  summaryMain.className = "turn-process-summary-main";

  const badge = document.createElement("span");
  badge.className = "turn-process-badge";
  badge.textContent = turn.finalMessage ? "Process" : "Running";
  summaryMain.appendChild(badge);

  const text = document.createElement("span");
  text.className = "turn-process-summary-text";
  text.textContent = buildProcessSummary(turn);
  summaryMain.appendChild(text);

  summary.appendChild(summaryMain);

  const count = document.createElement("span");
  count.className = "turn-process-count";
  count.textContent = `${turn.processItems.length} step${turn.processItems.length === 1 ? "" : "s"}`;
  summary.appendChild(count);

  details.appendChild(summary);

  const body = document.createElement("div");
  body.className = "turn-process-body";
  if (showDebug && turn.traceId) {
    const actions = document.createElement("div");
    actions.className = "turn-process-actions";
    actions.appendChild(createTurnDebugButton(turn.traceId, turn.turnId));
    body.appendChild(actions);
  }
  for (const item of turn.processItems) {
    body.appendChild(renderProcessItem(item));
  }
  details.appendChild(body);
  return details;
}

function renderTranscript() {
  const sessionId = state.activeSessionId;
  const messages = sessionId ? state.messagesBySession[sessionId] || [] : [];
  const turns = buildTurnCards(messages);
  elements.transcript.innerHTML = "";

  for (const turn of turns) {
    const card = document.createElement("section");
    card.className = "turn-card";

    if (turn.userMessage) {
      const showDebug = !turn.finalMessage && !turn.processItems.length && Boolean(turn.traceId);
      card.appendChild(
        renderConversationBubble(turn.userMessage, {
          traceId: turn.traceId,
          turnId: turn.turnId,
          showDebug,
        }),
      );
    }

    if (turn.processItems.length) {
      if (turn.finalMessage) {
        const assistantNode = renderConversationBubble(turn.finalMessage, {
          traceId: turn.traceId,
          turnId: turn.turnId,
          showDebug: Boolean(turn.traceId),
          bodyPrefixExtras: [renderProcessFold(turn, { showDebug: false })],
        });
        card.appendChild(assistantNode);
      } else {
        const showDebug = Boolean(turn.traceId);
        card.appendChild(renderProcessFold(turn, { showDebug }));
      }
    } else if (turn.finalMessage) {
      card.appendChild(
        renderConversationBubble(turn.finalMessage, {
          traceId: turn.traceId,
          turnId: turn.turnId,
          showDebug: Boolean(turn.traceId),
        }),
      );
    }

    elements.transcript.appendChild(card);
  }

  elements.transcript.scrollTop = elements.transcript.scrollHeight;
}

function shouldReplaceDefaultPlaceholder(remoteSessions) {
  if (!remoteSessions.length || state.sessions.length !== 1) {
    return false;
  }
  const session = state.sessions[0];
  const messages = state.messagesBySession[session.id] || [];
  return messages.length === 0 && isSyntheticChatTitle(session.title);
}

function mergeRecoveredSessions(remoteSessions) {
  const existingById = new Map(state.sessions.map((session) => [session.id, session]));
  const mergedRemote = remoteSessions.map((session) => ({
    ...existingById.get(session.id),
    ...session,
    source: "recovered",
    loadedFromBackend: Boolean(existingById.get(session.id)?.loadedFromBackend),
  }));

  const remoteIds = new Set(mergedRemote.map((session) => session.id));
  const localSessions = state.sessions.filter((session) => !remoteIds.has(session.id));
  const keepLocalSessions = shouldReplaceDefaultPlaceholder(mergedRemote)
    ? localSessions.filter((session) => (state.messagesBySession[session.id] || []).length)
    : localSessions;

  state.sessions = [...mergedRemote, ...keepLocalSessions];
  sortSessions();
}

async function loadRecoverableSessions() {
  setChatListStatus("connecting", "Loading chats...");
  try {
    const response = await fetch("/debug/sessions", {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) {
      throw new Error(`Failed to load chats (${response.status})`);
    }
    const payload = await response.json();
    state.recoveredChatsWorkspacePath =
      typeof payload.workspace_path === "string" ? payload.workspace_path : "";
    const remoteSessions = Array.isArray(payload.sessions)
      ? payload.sessions.map((session) => ({
          id: session.key,
          title: session.title || session.key,
          preview: session.preview || "",
          createdAt: session.created_at || new Date().toISOString(),
          updatedAt: session.updated_at || session.created_at || new Date().toISOString(),
        }))
      : [];
    mergeRecoveredSessions(remoteSessions);

    if (remoteSessions.length) {
      const activeMessages = state.activeSessionId
        ? state.messagesBySession[state.activeSessionId] || []
        : [];
      const activeSessionIsPlaceholder =
        state.activeSessionId &&
        isSyntheticChatTitle(findSession(state.activeSessionId)?.title || "") &&
        activeMessages.length === 0;
      if (!state.activeSessionId || activeSessionIsPlaceholder) {
        state.activeSessionId = remoteSessions[0].id;
      }
    }

    if (remoteSessions.length) {
      setChatListStatus(
        "connected",
        `Loaded ${remoteSessions.length} chat${remoteSessions.length === 1 ? "" : "s"} from transcript history`,
      );
    } else if (state.recoveredChatsWorkspacePath) {
      setChatListStatus(
        "connected",
        `No transcript-backed chats found in ${state.recoveredChatsWorkspacePath}`,
      );
    } else {
      setChatListStatus("connected", "No transcript-backed chats found in the configured workspace");
    }
    saveState();
    render();

    const activeSession = findSession(state.activeSessionId);
    if (
      activeSession &&
      activeSession.source === "recovered"
    ) {
      await loadRecoveredSession(activeSession.id);
    }
  } catch (error) {
    setChatListStatus("disconnected", error.message || "Failed to load chats.");
    render();
  }
}

async function loadRecoveredSession(sessionId) {
  const response = await fetch(`/debug/sessions/${encodeURIComponent(sessionId)}`, {
    method: "GET",
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(`Failed to load chat (${response.status})`);
  }

  const payload = await response.json();
  const session = payload.session || {};
  const entries = Array.isArray(session.entries) ? session.entries : [];
  const recoveredMessages = entries
    .map(transcriptEntryToUiMessage)
    .filter((entry) => entry !== null);
  let traceSummaries = [];
  try {
    traceSummaries = await loadRecentTraces(sessionId, { force: true });
  } catch {
    traceSummaries = [];
  }
  const hydratedMessages = hydrateRecoveredTraceIds(recoveredMessages, traceSummaries);

  state.messagesBySession[sessionId] = mergeRecoveredMessages(sessionId, hydratedMessages);
  upsertSession({
    id: sessionId,
    title: session.title || sessionId,
    preview: session.preview || "",
    createdAt: session.created_at || new Date().toISOString(),
    updatedAt: session.updated_at || session.created_at || new Date().toISOString(),
    source: "recovered",
    loadedFromBackend: true,
    traceEnabled: isSessionTraceEnabled(findSession(sessionId)),
  });
  saveState();
  render();
}

function loadVoiceMode() {
  return window.localStorage.getItem(VOICE_MODE_KEY) || "confirm";
}

function saveVoiceMode(mode) {
  window.localStorage.setItem(VOICE_MODE_KEY, mode);
}

async function stageAudio(blob, sessionId) {
  const endpoint = new URL("/upload/audio", window.location.origin);
  if (sessionId) endpoint.searchParams.set("session_id", sessionId);
  const response = await fetch(endpoint, {
    method: "POST",
    headers: { "Content-Type": blob.type || "audio/webm" },
    body: blob,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.error || `Audio upload failed (${response.status})`);
  }
  return response.json();
}

async function stageFile(file) {
  const sessionId = state.activeSessionId;
  const endpoint = new URL("/debug/upload", window.location.origin);
  endpoint.searchParams.set("filename", file.name);
  if (sessionId) endpoint.searchParams.set("session_id", sessionId);

  const response = await fetch(endpoint, {
    method: "POST",
    headers: {
      "Content-Type": file.type || "application/octet-stream",
      "X-Filename": file.name,
    },
    body: file,
  });

  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.error || `Upload failed (${response.status})`);
  }

  return response.json();
}

function voicePathToUrl(audioPath) {
  const match = String(audioPath || "").match(/user_data\/(.+)$/);
  return match ? `/user_data/${match[1]}` : null;
}

function renderVoiceAudioPlayer(audioPath, transcription) {
  const wrapper = document.createElement("div");
  wrapper.className = "voice-message";

  const url = voicePathToUrl(audioPath);
  if (url) {
    const audio = document.createElement("audio");
    audio.controls = true;
    audio.preload = "none";
    audio.src = url;
    audio.className = "voice-audio";
    wrapper.appendChild(audio);
  } else {
    const fallback = document.createElement("span");
    fallback.className = "voice-message-fallback";
    fallback.textContent = "Voice message";
    wrapper.appendChild(fallback);
  }

  if (transcription) {
    const details = document.createElement("details");
    details.className = "voice-transcription";
    const summary = document.createElement("summary");
    summary.className = "voice-transcription-summary";
    summary.textContent = "Transcription";
    details.appendChild(summary);
    const text = document.createElement("p");
    text.className = "voice-transcription-text";
    text.textContent = transcription;
    details.appendChild(text);
    wrapper.appendChild(details);
  }

  return wrapper;
}

async function sendVoiceMessage(audioPath) {
  const sessionId = state.activeSessionId;
  if (!sessionId) return;
  if (!isSocketOpen()) {
    appendMessage(sessionId, {
      kind: "error",
      roleLabel: "error",
      text: "WebSocket is not connected.",
    });
    return;
  }
  const turnId = randomId("turn-");
  const traceEnabled = isSessionTraceEnabled(findSession(sessionId));
  const traceId = traceEnabled ? randomId("trace-") : null;

  appendMessage(sessionId, {
    kind: "user",
    roleLabel: "user",
    text: "",
    voiceAudioPath: audioPath,
    turnId,
    traceId,
    status: "sending",
  });

  ws.send(
    JSON.stringify(
      makeUserMessage({
        sessionId,
        text: "",
        media: [audioPath],
        turnId,
        traceId,
        debugMode: traceEnabled,
        location: cachedLocation,
        inputMode: "voice",
      }),
    ),
  );

  pendingInputMode = null;
  saveState();
  render();
}

async function sendMessage() {
  const text = elements.composerInput.value.trim();
  const sessionId = state.activeSessionId;
  if (!sessionId || (!text && !state.pendingFiles.length)) {
    return;
  }
  if (!isSocketOpen()) {
    appendMessage(sessionId, {
      kind: "error",
      roleLabel: "error",
      text: "WebSocket is not connected.",
    });
    return;
  }

  const stagedMedia = [];
  for (const file of state.pendingFiles) {
    const staged = await stageFile(file.file);
    stagedMedia.push(staged.path);
  }

  const turnId = randomId("turn-");
  const traceEnabled = isSessionTraceEnabled(findSession(sessionId));
  const traceId = traceEnabled ? randomId("trace-") : null;

  appendMessage(sessionId, {
    kind: "user",
    roleLabel: "user",
    text,
    media: state.pendingFiles.map((item) => ({ previewUrl: item.previewUrl })),
    turnId,
    traceId,
    status: "sending",
  });

  ws.send(
    JSON.stringify(
      makeUserMessage({
        sessionId,
        text,
        media: stagedMedia,
        turnId,
        traceId,
        debugMode: traceEnabled,
        location: cachedLocation,
        inputMode: pendingInputMode,
      }),
    ),
  );

  elements.composerInput.value = "";
  pendingInputMode = null;
  state.pendingFiles = [];
  saveState();
  render();
}

function handleImageSelection(files) {
  state.pendingFiles = Array.from(files).map((file) => ({
    file,
    name: file.name,
    previewUrl: URL.createObjectURL(file),
  }));
  renderAttachmentPreview();
}

// ---------------------------------------------------------------------------
// Voice recording
// ---------------------------------------------------------------------------

const VOICE_MAX_MS = 60_000;
let _voiceState = "IDLE";
let _voiceRecorder = null;
let _voiceStream = null;
let _voiceChunks = [];
let _voiceTimeout = null;

const _VOICE_PLACEHOLDER_DEFAULT = "Type a message for nanobot...";
const _VOICE_PLACEHOLDERS = {
  RECORDING: "Recording — click to stop...",
  TRANSCRIBING: "Transcribing...",
};

function _setVoiceState(next) {
  _voiceState = next;
  elements.voiceBtn.classList.toggle("recording", next === "RECORDING");
  elements.voiceBtn.classList.toggle("transcribing", next === "TRANSCRIBING");
  elements.voiceBtn.disabled = next === "TRANSCRIBING";
  elements.voiceBtn.title =
    next === "RECORDING" ? "Stop recording" : "Voice input";
  elements.voiceBtn.setAttribute(
    "aria-label",
    next === "RECORDING" ? "Stop recording" : "Voice input",
  );
  elements.composerInput.placeholder =
    _VOICE_PLACEHOLDERS[next] ?? _VOICE_PLACEHOLDER_DEFAULT;
}

function _showVoiceError(message) {
  elements.composerInput.placeholder = `⚠ ${message}`;
  window.setTimeout(() => {
    elements.composerInput.placeholder =
      _VOICE_PLACEHOLDERS[_voiceState] ?? _VOICE_PLACEHOLDER_DEFAULT;
  }, 3500);
}

function _stopVoiceStream() {
  if (_voiceStream) {
    for (const track of _voiceStream.getTracks()) track.stop();
    _voiceStream = null;
  }
}

async function _transcribeChunks() {
  _setVoiceState("TRANSCRIBING");
  if (!_voiceChunks.length) {
    _showVoiceError("No audio recorded");
    _setVoiceState("IDLE");
    return;
  }
  const mimeType = _voiceChunks[0]?.type || "audio/webm";
  const blob = new Blob(_voiceChunks, { type: mimeType });
  _voiceChunks = [];
  try {
    if (loadVoiceMode() === "auto") {
      // Auto-send: upload audio, send WS message with audio path (backend does STT)
      const { path } = await stageAudio(blob, state.activeSessionId);
      await sendVoiceMessage(path);
    } else {
      // Confirm mode: transcribe → fill textarea → user confirms
      const response = await fetch("/voice/transcribe", {
        method: "POST",
        headers: { "Content-Type": mimeType },
        body: blob,
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.error || `Transcription failed (${response.status})`);
      }
      const { text } = await response.json();
      if (!text || !text.trim()) {
        _showVoiceError("Nothing recognized");
      } else {
        elements.composerInput.value = text.trim();
        elements.composerInput.focus();
        pendingInputMode = "voice";
      }
    }
  } catch (err) {
    _showVoiceError(err.message || "Transcription failed");
  } finally {
    _setVoiceState("IDLE");
    _voiceRecorder = null;
  }
}

function _stopRecording() {
  if (_voiceTimeout) {
    clearTimeout(_voiceTimeout);
    _voiceTimeout = null;
  }
  if (_voiceRecorder && _voiceRecorder.state !== "inactive") {
    _voiceRecorder.stop();
  }
}

async function _startRecording() {
  try {
    _voiceStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (err) {
    _showVoiceError(
      err.name === "NotAllowedError" ? "Microphone permission denied" : "Cannot access microphone",
    );
    return;
  }

  _voiceChunks = [];
  _voiceRecorder = new MediaRecorder(_voiceStream);

  _voiceRecorder.addEventListener("dataavailable", (e) => {
    if (e.data.size > 0) _voiceChunks.push(e.data);
  });

  _voiceRecorder.addEventListener("stop", () => {
    _stopVoiceStream();
    _transcribeChunks().catch((err) => {
      _showVoiceError(err.message || "Transcription failed");
      _setVoiceState("IDLE");
    });
  });

  _voiceRecorder.start();
  _setVoiceState("RECORDING");
  _voiceTimeout = setTimeout(_stopRecording, VOICE_MAX_MS);
}

elements.voiceBtn.addEventListener("click", () => {
  if (_voiceState === "IDLE") {
    _startRecording().catch((err) => {
      _showVoiceError(err.message || "Recording failed");
      _setVoiceState("IDLE");
    });
  } else if (_voiceState === "RECORDING") {
    _stopRecording();
  }
});

elements.newChatBtn.addEventListener("click", createChat);
elements.traceToggleBtn.addEventListener("click", toggleActiveSessionTrace);
elements.settingsBtn.addEventListener("click", toggleSettingsView);
elements.inspectBtn.addEventListener("click", () => {
  if (state.currentView === "inspector") {
    openChatView();
    return;
  }
  openInspectorView("knowledge").catch((error) => {
    setKnowledgeStatus("disconnected", error.message || "Failed to load knowledge.");
  });
});
elements.inspectorTabKnowledge.addEventListener("click", () => {
  selectInspectorSection("knowledge").catch((error) => {
    setKnowledgeStatus("disconnected", error.message || "Failed to load knowledge.");
  });
});
elements.inspectorTabMemory.addEventListener("click", () => {
  selectInspectorSection("memory").catch((error) => {
    setMemoryStatus("disconnected", error.message || "Failed to load memory.");
  });
});
elements.settingsRefreshBtn.addEventListener("click", () => {
  loadSettings().catch((error) => {
    setSettingsStatus("disconnected", error.message || "Failed to load settings.");
  });
});
elements.knowledgeRefreshBtn.addEventListener("click", () => {
  loadKnowledge().catch((error) => {
    setKnowledgeStatus("disconnected", error.message || "Failed to load knowledge.");
  });
});
elements.memoryRefreshBtn.addEventListener("click", () => {
  loadMemory().catch((error) => {
    setMemoryStatus("disconnected", error.message || "Failed to load memory.");
  });
});
elements.knowledgeIncludeSensitive.addEventListener("change", () => {
  if (state.currentView === "inspector" && state.inspectorSection === "knowledge") {
    loadKnowledge().catch((error) => {
      setKnowledgeStatus("disconnected", error.message || "Failed to load knowledge.");
    });
  }
});
elements.connectBtn.addEventListener("click", connect);
elements.sendBtn.addEventListener("click", () => {
  sendMessage().catch((error) => {
    appendMessage(state.activeSessionId, {
      kind: "error",
      roleLabel: "error",
      text: error.message || "Failed to send message.",
    });
  });
});
elements.composerInput.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
    event.preventDefault();
    elements.sendBtn.click();
  }
});
elements.imageInput.addEventListener("change", (event) => {
  const target = event.target;
  if (target.files) {
    handleImageSelection(target.files);
  }
});
elements.debugTraceRefreshBtn.addEventListener("click", refreshActiveTraceList);
elements.debugCompressionRefreshBtn.addEventListener("click", () => {
  const sessionId = getDebugPanelSessionId();
  if (!sessionId) return;
  renderCompressionSection(sessionId, true).catch(() => {});
});
elements.debugTraceSelect.addEventListener("change", (event) => {
  const traceId = event.target.value;
  const sessionId = getDebugPanelSessionId();
  if (!traceId || !sessionId) {
    return;
  }
  const summaries = Array.isArray(state.traceSummariesBySession[sessionId])
    ? state.traceSummariesBySession[sessionId]
    : [];
  const selected = summaries.find((item) => item.trace_id === traceId);
  openTrace(traceId, selected?.turn_id || traceId, sessionId).catch((error) => {
    showDebugPanelShell(selected?.turn_id || traceId, error.message || "Failed to load trace.");
  });
});
elements.debugCloseBtn.addEventListener("click", () => {
  state.activeTraceId = null;
  renderDebugPanel();
});

bindSidebarResizer();
setSidebarWidth(loadSidebarWidth());
bindDebugResizer();

// Initialize voice mode radio buttons
{
  const voiceModeRadios = document.querySelectorAll('input[name="voice-mode"]');
  const currentVoiceMode = loadVoiceMode();
  for (const radio of voiceModeRadios) {
    radio.checked = radio.value === currentVoiceMode;
    radio.addEventListener("change", () => {
      if (radio.checked) saveVoiceMode(radio.value);
    });
  }
}

render();
setConnectionState("connecting", "Connecting...");
connect();
loadRecoverableSessions().catch((error) => {
  setChatListStatus("disconnected", error.message || "Failed to load chats.");
  render();
});
fetch("https://ipapi.co/json/")
  .then((r) => r.json())
  .then((data) => {
    if (data.city && data.region_code) {
      cachedLocation = `${data.city}, ${data.region_code}`;
    }
  })
  .catch(() => {});
