# Migration Guide: Chat Channels -> WebSocket

This repository is now backend-only.

Kept:

1. agent core
2. CLI
3. WebSocket transport

Removed:

1. in-repo chat channel adapters (Telegram/Discord/WhatsApp/Feishu/Email/Matrix/etc.)

## Runtime command change

Use:

```bash
nanobot serve --host 127.0.0.1 --port 18791
```

Notes:

1. `nanobot gateway` remains as a compatibility alias to `nanobot serve`.
2. `nanobot channels ...` commands are removed.

## Config migration

If your old config contains `channels.*` adapter settings, they are ignored.

Only these progress display keys are retained:

1. `channels.sendProgress`
2. `channels.sendToolHints`

## WS integration baseline

Example inbound event:

```json
{
  "protocol_version": "1.0",
  "event_type": "user.message",
  "session_id": "ws:demo",
  "payload": {
    "text": "hello",
    "sender_id": "user"
  }
}
```

Typical outbound sequence:

1. `session.ack`
2. `message.accepted`
3. optional `progress`
4. `assistant.final`
