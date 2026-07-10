#!/usr/bin/env python3
"""CLI wrapper for memstore memory_items.session_id cleanup."""

from __future__ import annotations

from nanobot.maintenance.memory_session_id_migration import main

if __name__ == "__main__":
    raise SystemExit(main())
