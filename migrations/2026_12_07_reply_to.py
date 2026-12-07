"""Migration: messages.reply_to_message_id (+ kismi index).

Alinti baglantisi arsivde tutulmuyordu; panelde yalnizca kronolojik komsular
gorunuyordu. Kolon eklenir, alan canli dinleyicide ve backfill'de doldurulur.
Bu dosya kolonu ve index'i acar; mevcut satirlar NULL kalir (Telegram'dan
tamamlanmasi icin scripts/backfill_replies.py).

Postgres hedef. SQLite'ta ADD COLUMN IF NOT EXISTS yok; kolon PRAGMA ile
kontrol edilir, kismi index de orada desteklendigi icin aynen kurulur.

Kullanim:  ./.venv/Scripts/python.exe migrations/2026_12_07_reply_to.py [--dry-run]
"""

import asyncio
import pathlib
import sys

from sqlalchemy import text

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import config  # noqa: E402
from database import engine  # noqa: E402

IS_SQLITE = "sqlite" in config.DATABASE_URL

COLUMN_PG = "ALTER TABLE messages ADD COLUMN IF NOT EXISTS reply_to_message_id BIGINT"
INDEX = ("CREATE INDEX IF NOT EXISTS ix_messages_chat_reply "
         "ON messages (chat_id, reply_to_message_id) "
         "WHERE reply_to_message_id IS NOT NULL")


async def column_exists(conn) -> bool:
    if IS_SQLITE:
        rows = (await conn.execute(text("PRAGMA table_info(messages)"))).fetchall()
        return any(row[1] == "reply_to_message_id" for row in rows)
    found = (await conn.execute(text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'messages' AND column_name = 'reply_to_message_id'"
    ))).first()
    return found is not None


async def main(dry_run: bool) -> int:
    async with engine.begin() as conn:
        if await column_exists(conn):
            print("atlandi: messages.reply_to_message_id zaten var")
        elif dry_run:
            print("uygulanacak: messages.reply_to_message_id")
        else:
            await conn.execute(text(COLUMN_PG if not IS_SQLITE else
                                    "ALTER TABLE messages ADD COLUMN reply_to_message_id BIGINT"))
            print("uygulandi: messages.reply_to_message_id")

        if dry_run:
            print("uygulanacak: ix_messages_chat_reply")
        else:
            await conn.execute(text(INDEX))
            print("uygulandi: ix_messages_chat_reply")
    await engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main("--dry-run" in sys.argv)))
