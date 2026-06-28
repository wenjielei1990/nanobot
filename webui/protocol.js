export const DEFAULT_WS_URL = "ws://127.0.0.1:18791";

export function randomId(prefix = "") {
  const value =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return prefix ? `${prefix}${value}` : value;
}

export function makeSessionStart(sessionId) {
  return {
    event_type: "session.start",
    session_id: sessionId,
    payload: {},
  };
}

export function makeUserMessage({
  sessionId,
  text,
  media = [],
  turnId,
  traceId = null,
  debugMode = false,
  location = null,
  inputMode = null,
}) {
  const metadata = {
    source: "local-web-ui",
    debug_mode: debugMode,
    client_ts: new Date().toISOString(),
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  };
  if (location) {
    metadata.location = location;
  }
  if (inputMode) {
    metadata.input_mode = inputMode;
  }
  const event = {
    event_type: "user.message",
    session_id: sessionId,
    // The Web UI is an explicit-session client: the selected session id is the
    // session it wants, so send it as requested_session_id (the backend no
    // longer treats the connection's session_id as a session request).
    requested_session_id: sessionId,
    turn_id: turnId,
    payload: {
      text,
      sender_id: "browser-user",
      channel: "ws",
      chat_id: sessionId,
      media,
    },
    metadata,
  };
  if (traceId) {
    event.trace_id = traceId;
  }
  return event;
}

export function makeTraceGet({ sessionId, traceId, requestId }) {
  return {
    event_type: "debug.trace.get",
    session_id: sessionId,
    trace_id: traceId,
    payload: {
      trace_id: traceId,
      request_id: requestId,
    },
    metadata: {
      source: "local-web-ui",
    },
  };
}

export function parseEvent(raw) {
  const event = typeof raw === "string" ? JSON.parse(raw) : raw;
  return {
    eventType: event.event_type,
    sessionId: event.session_id || null,
    turnId: event.turn_id || null,
    traceId: event.trace_id || null,
    seq: typeof event.seq === "number" ? event.seq : null,
    payload: event.payload || {},
    metadata: event.metadata || {},
    raw: event,
  };
}

export function isTurnTerminal(event) {
  return event.eventType === "assistant.final" || event.eventType === "turn.complete";
}

export function extractText(event) {
  return typeof event.payload?.text === "string" ? event.payload.text : "";
}

export function extractMedia(event) {
  return Array.isArray(event.payload?.media)
    ? event.payload.media.filter((item) => typeof item === "string")
    : [];
}
