"""Tek bir sohbetin gecmisini arsive indir (tek seferlik / yeni sohbet).

Canli dinleyici yalnizca acikken gelen mesaji yazar; `backfill_gap` de
"arsivde zaten satiri olan" sohbetlerin boslugunu kapatir. Ikinci bir hesapla
arsive yeni bir sohbet tasindiginda gecmisi cekmek icin bu script kullanilir.

Satirlar `insert_message` ile ayni kurala uyar: (chat_id, message_id) unique,
cakisma tek satiri atlar. Dinleyici acikken kosabilir.

Kullanim:
    python -m scripts.backfill_chat_history --chat-id -1002728819363 [--limit 2000] [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import glob
import os
import shutil
import sys
from datetime import UTC
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.exc import IntegrityError  # noqa: E402
from telethon import TelegramClient, utils  # noqa: E402
from telethon.errors import FloodWaitError  # noqa: E402

import config  # noqa: E402
from database import Message, SessionLocal, init_db  # noqa: E402

BATCH = 200
PAUSE = 0.4
COPY_SUFFIX = "_historyscan"


def display_name(sender) -> str:
    if sender is None:
        return "bilinmeyen"
    name = " ".join(p for p in (getattr(sender, "first_name", None),
                                getattr(sender, "last_name", None)) if p)
    return name or getattr(sender, "username", None) or str(getattr(sender, "id", ""))


async def write_batch(session, chat_id: int, rows: list[dict], dry_run: bool) -> tuple[int, int]:
    """Yaz / cakismayi atla. Donus: (yazilan, zaten_vardi)."""
    written = existing = 0
    for row in rows:
        if dry_run:
            written += 1
            continue
        try:
            async with session.begin_nested():
                session.add(Message(**row))
                await session.flush()
            written += 1
        except IntegrityError:
            existing += 1
    if not dry_run:
        await session.commit()
    return written, existing


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chat-id", type=int, required=True)
    ap.add_argument("--limit", type=int, default=None, help="en yeni N mesaj (bos = tum gecmis)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    await init_db()

    source = f"{config.SESSION_NAME}.session"
    if not await asyncio.to_thread(os.path.exists, source):
        print(f"oturum dosyasi yok: {source}", flush=True)
        return 2
    copy_name = config.SESSION_NAME + COPY_SUFFIX
    await asyncio.to_thread(shutil.copyfile, source, f"{copy_name}.session")

    client = TelegramClient(copy_name, config.API_ID, config.API_HASH)
    scanned = written_total = existing_total = 0
    title = None
    try:
        await client.connect()
        if not await client.is_user_authorized():
            print("oturum yetkili degil", flush=True)
            return 2

        # Kopya oturumda entity onbellegi bos olabiliyor; sohbeti diyalog
        # listesinden cozup onbellegi isitiyoruz, yoksa get_entity patliyor.
        entity = None
        async for dialog in client.iter_dialogs(limit=None):
            if utils.get_peer_id(dialog.entity) == args.chat_id or dialog.id == args.chat_id:
                entity = dialog.entity
                break
        if entity is None:
            print(f"sohbet bulunamadi: {args.chat_id}", flush=True)
            return 2
        title = getattr(entity, "title", None) or f"Chat {args.chat_id}"
        print(f"sohbet: {args.chat_id} | {title}", flush=True)

        buffer: list[dict] = []
        async with SessionLocal() as session:
            async for msg in client.iter_messages(entity, limit=args.limit):
                if not msg.message:
                    continue
                scanned += 1
                sender = msg.sender
                buffer.append({
                    "message_id": msg.id,
                    "chat_id": args.chat_id,
                    "chat_title": title[:255],
                    "user_id": msg.sender_id,
                    "username": getattr(sender, "username", None),
                    "sender_name": display_name(sender)[:255],
                    "content": msg.message,
                    "timestamp": msg.date.astimezone(UTC).replace(tzinfo=None),
                    "reply_to_message_id": msg.reply_to_msg_id,
                })
                if len(buffer) >= BATCH:
                    w, e = await write_batch(session, args.chat_id, buffer, args.dry_run)
                    written_total += w
                    existing_total += e
                    buffer.clear()
                    print(f"  {scanned} tarandi, {written_total} yazildi, "
                          f"{existing_total} zaten vardi", flush=True)
                    await asyncio.sleep(PAUSE)
            if buffer:
                w, e = await write_batch(session, args.chat_id, buffer, args.dry_run)
                written_total += w
                existing_total += e
    except FloodWaitError as exc:
        print(f"FloodWait {exc.seconds}s", flush=True)
        return 3
    finally:
        await client.disconnect()
        pattern = f"{copy_name}.session*"
        for leftover in await asyncio.to_thread(glob.glob, pattern):
            with contextlib.suppress(OSError):
                os.remove(leftover)

    print(f"BITTI: {scanned} tarandi, {written_total} yazildi, "
          f"{existing_total} zaten vardi", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
