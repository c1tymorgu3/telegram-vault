"""Alinti baglantisini arsivdeki eski satirlar icin Telegram'dan tamamla.

`reply_to_message_id` kolonu sonradan eklendi; arsivdeki eski satirlarda NULL.
Telegram gecmisi hala duruyorsa her sohbet taranip satirlar yerinde guncellenir
(Telegram'da da bulunmayan mesajlarin alintisi NULL kalir).

Neden oturumun kopyasi: bot ayni anda userbot_session.session dosyasini acik
tutuyor. Iki surec ayni SQLite oturum dosyasina yazarsa yetki anahtari
bozulabiliyor; bu yuzden gecici bir kopya ile baglanip sonunda siliniyor.

Kullanim:
    python -m scripts.backfill_replies [--chat-id -100...] [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import glob
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402
from telethon import TelegramClient  # noqa: E402
from telethon.errors import FloodWaitError  # noqa: E402

import config  # noqa: E402
from database import SessionLocal  # noqa: E402

PAGE = 200
PAUSE = 0.35
BATCH = 500
LOG_EVERY = 2000
COPY_SUFFIX = "_replyscan"

UPDATE = text(
    "UPDATE messages SET reply_to_message_id = :rid "
    "WHERE chat_id = :c AND message_id = :mid "
    "AND reply_to_message_id IS DISTINCT FROM :rid"
)


async def chats_to_scan(only_chat: int | None):
    """(chat_id, satir sayisi, en eski arsiv zamani) listesi."""
    stmt = text(
        "SELECT chat_id, count(*) AS n, min(timestamp) AS oldest "
        "FROM messages GROUP BY chat_id ORDER BY count(*) DESC"
    )
    async with SessionLocal() as session:
        rows = (await session.execute(stmt)).all()
    return [(r[0], r[1], r[2]) for r in rows if only_chat is None or r[0] == only_chat]


async def write_batch(session, buffer: list[dict], dry_run: bool) -> int:
    if not buffer:
        return 0
    if not dry_run:
        await session.execute(UPDATE, buffer)
        await session.commit()
    return len(buffer)


async def scan_chat(client, chat_id: int, oldest, dry_run: bool) -> tuple[int, int]:
    """Sohbeti yeniden eskiye tara; en eski arsiv satirinda dur.

    Daha eski mesajlar arsivde yok; oraya inmek Telegram kotasini bosuna yakar.
    """
    scanned = updated = 0
    buffer: list[dict] = []

    async with SessionLocal() as session:
        async for msg in client.iter_messages(chat_id, limit=None):
            if msg.date is None:
                continue
            if msg.date.replace(tzinfo=None) < oldest:
                break
            scanned += 1
            if msg.reply_to_msg_id:
                buffer.append({"c": chat_id, "mid": msg.id, "rid": msg.reply_to_msg_id})
            if len(buffer) >= BATCH:
                updated += await write_batch(session, buffer, dry_run)
                buffer.clear()
            if scanned % LOG_EVERY == 0:
                print(f"  {scanned} mesaj, {updated} alinti", flush=True)
            if scanned % PAGE == 0:
                await asyncio.sleep(PAUSE)

        updated += await write_batch(session, buffer, dry_run)
    return scanned, updated


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chat-id", type=int, default=None, help="tek sohbet")
    ap.add_argument("--dry-run", action="store_true", help="yazmadan say")
    args = ap.parse_args()

    source = f"{config.SESSION_NAME}.session"
    if not await asyncio.to_thread(os.path.exists, source):
        print(f"oturum dosyasi yok: {source}", flush=True)
        return 2
    copy_name = config.SESSION_NAME + COPY_SUFFIX
    await asyncio.to_thread(shutil.copyfile, source, f"{copy_name}.session")

    chats = await chats_to_scan(args.chat_id)
    print(f"{len(chats)} sohbet taranacak (dry_run={args.dry_run})", flush=True)

    client = TelegramClient(copy_name, config.API_ID, config.API_HASH)
    total_scanned = total_updated = 0
    try:
        await client.connect()
        if not await client.is_user_authorized():
            print("oturum yetkili degil: once login_once.py calistir", flush=True)
            return 2

        for chat_id, n, oldest in chats:
            print(f"chat {chat_id} ({n} satir, en eski {oldest})", flush=True)
            try:
                scanned, updated = await scan_chat(client, chat_id, oldest, args.dry_run)
            except FloodWaitError as exc:
                print(f"  FloodWait {exc.seconds}s bekleniyor", flush=True)
                await asyncio.sleep(exc.seconds)
                scanned, updated = await scan_chat(client, chat_id, oldest, args.dry_run)
            total_scanned += scanned
            total_updated += updated
            print(f"  -> {scanned} mesaj, {updated} alinti", flush=True)
    finally:
        await client.disconnect()
        for leftover in await asyncio.to_thread(glob.glob, f"{copy_name}.session*"):
            with contextlib.suppress(OSError):
                os.remove(leftover)

    print(f"BITTI: {total_scanned} mesaj tarandi, {total_updated} alinti baglandi", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
