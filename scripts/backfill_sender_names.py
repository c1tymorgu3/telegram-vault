"""Gonderici adi "Hesap <id>" kalmis satirlari Telegram'dan tamamla.

Dinleyici hiz icin mesaj aninda entity cozmuyor (get_entity mesaj basina
5-9 sn olcuyordu); ad bilinmiyorsa satir `Hesap <user_id>` ile yaziliyor.
Bu script her benzersiz user_id icin tek seferlik cozum yapip o kullanicinin
satirlarini gercek ad/kullanici adiyla gunceller.

Telegram'da karsiligi olmayan (silinmis) hesaplar "silinmiş hesap" olarak
isaretlenir; boylece ayni id her turda yeniden denenmez.

Kullanim:
    python -m scripts.backfill_sender_names [--dry-run] [--limit N] [--pause 0.35]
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
from telethon.tl.types import PeerUser  # noqa: E402

import config  # noqa: E402
from database import SessionLocal  # noqa: E402

COPY_SUFFIX = "_namescan"
FALLBACK = "Hesap %"
MISSING = "silinmiş hesap"

UPDATE_PLAIN = text(
    "UPDATE messages SET sender_name = :name, username = :username "
    "WHERE user_id = :uid AND sender_name LIKE :pattern"
)
UPDATE_WITH_BOT = text(
    "UPDATE messages SET sender_name = :name, username = :username, "
    "sender_is_bot = :is_bot "
    "WHERE user_id = :uid AND sender_name LIKE :pattern"
)
LOG_EVERY = 50


def full_name(user) -> str:
    name = " ".join(p for p in (getattr(user, "first_name", None),
                                getattr(user, "last_name", None)) if p).strip()
    return name or getattr(user, "username", None) or f"Hesap {getattr(user, 'id', '')}"


async def pending_ids(limit: int | None) -> list[int]:
    stmt = text(
        "SELECT user_id, count(*) AS n FROM messages "
        "WHERE sender_name LIKE :pattern AND user_id IS NOT NULL "
        "GROUP BY user_id ORDER BY n DESC"
    )
    async with SessionLocal() as session:
        rows = (await session.execute(stmt, {"pattern": FALLBACK})).all()
    ids = [r[0] for r in rows]
    return ids[:limit] if limit else ids


async def has_bot_column(session) -> bool:
    """`sender_is_bot` her kurulumda yok (prod'da var, repo semasinda yok)."""
    rows = (await session.execute(text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'messages' AND column_name = 'sender_is_bot'"
    ))).first() if "postgres" in config.DATABASE_URL else None
    if rows is not None:
        return True
    if "sqlite" not in config.DATABASE_URL:
        return False
    rows = (await session.execute(text("PRAGMA table_info(messages)"))).fetchall()
    return any(r[1] == "sender_is_bot" for r in rows)


async def update_rows(session, user_id: int, name: str, username: str | None,
                      is_bot: bool | None, with_bot: bool) -> int:
    sql = UPDATE_WITH_BOT if with_bot else UPDATE_PLAIN
    result = await session.execute(
        sql,
        {"name": name[:255], "username": (username or None) and username[:255],
         "is_bot": is_bot, "uid": user_id, "pattern": FALLBACK},
    )
    await session.commit()
    return result.rowcount or 0


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="ilk N hesap (buyukten kucuge)")
    ap.add_argument("--pause", type=float, default=0.35, help="istekler arasi bekleme (sn)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    ids = await pending_ids(args.limit)
    print(f"{len(ids)} hesap cozulecek (dry_run={args.dry_run})", flush=True)

    source = f"{config.SESSION_NAME}.session"
    if not await asyncio.to_thread(os.path.exists, source):
        print(f"oturum dosyasi yok: {source}", flush=True)
        return 2
    copy_name = config.SESSION_NAME + COPY_SUFFIX
    await asyncio.to_thread(shutil.copyfile, source, f"{copy_name}.session")

    client = TelegramClient(copy_name, config.API_ID, config.API_HASH)
    resolved = renamed = missing = 0
    try:
        await client.connect()
        if not await client.is_user_authorized():
            print("oturum yetkili degil", flush=True)
            return 2

        async with SessionLocal() as session:
            with_bot = await has_bot_column(session)
            for index, uid in enumerate(ids, start=1):
                try:
                    user = await client.get_entity(PeerUser(uid))
                    name = full_name(user)
                    is_bot = bool(getattr(user, "bot", False))
                    username = getattr(user, "username", None)
                    resolved += 1
                    if not args.dry_run:
                        renamed += await update_rows(session, uid, name, username, is_bot, with_bot)
                except FloodWaitError as exc:
                    print(f"  FloodWait {exc.seconds}s", flush=True)
                    await asyncio.sleep(exc.seconds + 1)
                    continue
                except Exception:
                    # Silinmis/erisilemeyen hesap: tekrar denenmesin diye isaretlenir.
                    missing += 1
                    if not args.dry_run:
                        await update_rows(session, uid, MISSING, None, None, with_bot)
                if index % LOG_EVERY == 0:
                    print(f"  {index}/{len(ids)} | cozulen {resolved} | satir {renamed} "
                          f"| bulunamayan {missing}", flush=True)
                await asyncio.sleep(args.pause)
    finally:
        await client.disconnect()
        pattern = f"{copy_name}.session*"
        for leftover in await asyncio.to_thread(glob.glob, pattern):
            with contextlib.suppress(OSError):
                os.remove(leftover)

    print(f"BITTI: {resolved} hesap cozuldu, {missing} bulunamadi, "
          f"{renamed} satir guncellendi", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
