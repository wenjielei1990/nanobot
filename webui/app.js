import {
  DEFAULT_WS_URL,
  extractMedia,
  extractText,
  makeSessionStart,
  makeUserMessage,
  parseEvent,
  randomId,
} from "./protocol.js";

const STORAGE_KEY = "nanobot.localWebUi.v1";

const elements = {
  wsUrl: document.getElementById("ws-url"),
  connectBtn: document.getElementById("connect-btn"),
  connectionState: document.getElementById("connection-state"),
  newChatBtn: document.getElementById("new-chat-btn"),
  chatList: document.getElementById("chat-list"),
  activeChatTitle: document.getElementById("active-chat-title"),
  activeChatMeta: document.getElementById("active-chat-meta"),
  transcript: document.getElementById("transcript"),
  composerInput: document.getElementById("composer-input"),
  sendBtn: document.getElementById("send-btn"),
  imageInput: document.getElementById("image-input"),
  attachmentPreview: document.getElementById("attachment-preview"),
  messageTemplate: document.getElementById("message-template"),
};

const state = loadState();
let ws = null;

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
      const sessions = Array.isArray(parsed.sessions) ? parsed.sessions : [];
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
          pendingFiles: [],
        };
      }
    } catch {
      // fall through to new state
    }
  }

  const sessionId = newSessionId();
  return {
    wsUrl: DEFAULT_WS_URL,
    sessions: [{ id: sessionId, title: "Chat 1", createdAt: new Date().toISOString() }],
    activeSessionId: sessionId,
    messagesBySession: { [sessionId]: [] },
    pendingFiles: [],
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
  return `debug-${randomId()}`;
}

function ensureSession(sessionId) {
  if (!state.messagesBySession[sessionId]) {
    state.messagesBySession[sessionId] = [];
  }
}

function createChat() {
  const nextIndex = state.sessions.length + 1;
  const sessionId = newSessionId();
  state.sessions.unshift({
    id: sessionId,
    title: `Chat ${nextIndex}`,
    createdAt: new Date().toISOString(),
  });
  ensureSession(sessionId);
  state.activeSessionId = sessionId;
  saveState();
  render();
  bindActiveSession();
}

function switchChat(sessionId) {
  state.activeSessionId = sessionId;
  saveState();
  render();
  bindActiveSession();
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
  state.messagesBySession[sessionId].push({
    id: message.id || randomId("msg-"),
    timestamp: message.timestamp || new Date().toISOString(),
    ...message,
  });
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

function removeProgressForTurn(sessionId, turnId) {
  const items = state.messagesBySession[sessionId] || [];
  state.messagesBySession[sessionId] = items.filter(
    (item) => !(item.kind === "progress" && item.turnId === turnId),
  );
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
        });
      }
      return;
    }
    case "assistant.final":
      removeProgressForTurn(sessionId, event.turnId);
      appendMessage(sessionId, {
        kind: "assistant",
        roleLabel: "assistant",
        text: extractText(event),
        media: extractMedia(event),
        turnId: event.turnId,
      });
      saveState();
      renderTranscript();
      return;
    case "turn.complete":
      removeProgressForTurn(sessionId, event.turnId);
      saveState();
      renderTranscript();
      return;
    case "error":
      appendMessage(sessionId, {
        kind: "error",
        roleLabel: "error",
        text: extractText(event) || event.payload?.message || "Unknown error",
        turnId: event.turnId,
      });
      return;
    default:
      return;
  }
}

function renderChatList() {
  elements.chatList.innerHTML = "";
  for (const session of state.sessions) {
    const button = document.createElement("button");
    button.className = `chat-item ${session.id === state.activeSessionId ? "active" : ""}`;
    button.type = "button";
    button.innerHTML = `
      <span class="chat-item-title">${session.title}</span>
      <span class="chat-item-meta">${session.id}</span>
    `;
    button.addEventListener("click", () => switchChat(session.id));
    elements.chatList.appendChild(button);
  }
}

function renderTranscript() {
  const sessionId = state.activeSessionId;
  const messages = sessionId ? state.messagesBySession[sessionId] || [] : [];
  elements.transcript.innerHTML = "";

  for (const entry of messages) {
    const node = elements.messageTemplate.content.firstElementChild.cloneNode(true);
    node.classList.add(entry.kind);
    node.querySelector(".message-meta").innerHTML = `
      <span>${entry.roleLabel || entry.kind}</span>
      <span>${new Date(entry.timestamp).toLocaleTimeString()}</span>
    `;

    const body = node.querySelector(".message-body");
    body.textContent = entry.text || "";
    for (const item of entry.media || []) {
      const img = document.createElement("img");
      img.src = item.previewUrl || item;
      img.alt = "attachment preview";
      body.appendChild(img);
    }
    if (entry.status) {
      const status = document.createElement("div");
      status.className = "message-meta";
      status.textContent = `status: ${entry.status}`;
      body.appendChild(status);
    }
    elements.transcript.appendChild(node);
  }

  elements.transcript.scrollTop = elements.transcript.scrollHeight;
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
  elements.activeChatTitle.textContent = session ? session.title : "No chat selected";
  elements.activeChatMeta.textContent = session ? session.id : "";
}

function render() {
  elements.wsUrl.value = state.wsUrl;
  renderChatList();
  renderHeader();
  renderTranscript();
  renderAttachmentPreview();
}

async function stageFile(file) {
  const endpoint = new URL("/debug/upload", window.location.origin);
  endpoint.searchParams.set("filename", file.name);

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
  const traceId = randomId("trace-");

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
      }),
    ),
  );

  elements.composerInput.value = "";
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

elements.connectBtn.addEventListener("click", connect);
elements.newChatBtn.addEventListener("click", createChat);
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

render();
setConnectionState("connecting", "Connecting...");
connect();
