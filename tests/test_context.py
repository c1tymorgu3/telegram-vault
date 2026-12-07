"""Mesaj baglami uc noktasinin regresyon testleri.

Arama satiri tek basina donuyordu: hedefin sohbet icindeki oncesi/sonrasi
gorunmuyordu. Burada sorgu davranisi bellek ici SQLite uzerinde dogrulanir:
pencere sinirlari, ayni zaman damgasindaki satirlarin sirasi ve sohbet disi
satirlarin sizmamasi.
"""

import asyncio
import sys
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from database import Base, Message
from routes import messages as messages_mod

CHAT = -1001234567890
OTHER_CHAT = -1009999999999
BASE = datetime(2026, 11, 20, 12, 0, 0)


class _Request:
    """messages.message_context yalnizca request.session'a bakiyor."""

    def __init__(self, authenticated=True):
        self.session = {"authenticated": authenticated}


async def _seed(rows):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with factory() as session:
        session.add_all(rows)
        await session.commit()
        yield session
    await engine.dispose()


def _msg(chat_id, message_id, offset, *, content=None, deleted=False):
    return Message(
        message_id=message_id,
        chat_id=chat_id,
        chat_title="test",
        user_id=1,
        username="tester",
        sender_name="Tester",
        content=content if content is not None else f"m{message_id}",
        timestamp=BASE + timedelta(minutes=offset),
        is_deleted=deleted,
    )


def _run(coro_factory, body):
    async def main():
        async for session in coro_factory():
            return await body(session)
    return asyncio.run(main())


def test_window_returns_target_between_neighbours():
    rows = [_msg(CHAT, i, i) for i in range(1, 11)]

    async def body(session):
        target = await session.get(Message, 5)  # message_id 5 = offset 5
        result = await messages_mod.message_context(
            target.id, _Request(), before=3, after=3, db=session
        )
        assert [m["message_id"] for m in result["results"]] == [2, 3, 4, 5, 6, 7, 8]
        assert result["target_id"] == target.id
        assert result["has_before"] and result["has_after"]

    _run(lambda: _seed(rows), body)


def test_other_chats_never_leak_into_the_window():
    rows = [_msg(CHAT, i, i) for i in range(1, 6)]
    rows += [_msg(OTHER_CHAT, i, i) for i in range(6, 11)]

    async def body(session):
        target = await session.get(Message, 3)
        result = await messages_mod.message_context(
            target.id, _Request(), before=10, after=10, db=session
        )
        assert {m["chat_id"] for m in result["results"]} == {CHAT}
        assert len(result["results"]) == 5
        assert not result["has_before"] and not result["has_after"]

    _run(lambda: _seed(rows), body)


def test_same_timestamp_rows_are_ordered_by_message_id():
    # Ayni saniyede yazilan mesajlar: siralama (timestamp, message_id) ile
    # yapilmazsa pencere tekrar/atlama uretir.
    rows = [
        _msg(CHAT, 100, 0),
        _msg(CHAT, 102, 0),
        _msg(CHAT, 101, 0),
        _msg(CHAT, 103, 0),
    ]

    async def body(session):
        target = await session.get(Message, 2)  # message_id 102
        result = await messages_mod.message_context(
            target.id, _Request(), before=5, after=5, db=session
        )
        assert [m["message_id"] for m in result["results"]] == [100, 101, 102, 103]
        assert [m["id"] for m in result["results"]].count(target.id) == 1

    _run(lambda: _seed(rows), body)


def test_zero_window_returns_only_the_target():
    rows = [_msg(CHAT, i, i) for i in range(1, 4)]

    async def body(session):
        result = await messages_mod.message_context(
            2, _Request(), before=0, after=0, db=session
        )
        assert [m["id"] for m in result["results"]] == [2]
        assert not result["has_before"] and not result["has_after"]

    _run(lambda: _seed(rows), body)


def test_deleted_and_edited_flags_reach_the_client():
    row = _msg(CHAT, 1, 0, content="silindi", deleted=True)
    row.edited_at = BASE

    async def body(session):
        result = await messages_mod.message_context(
            1, _Request(), before=5, after=5, db=session
        )
        item = result["results"][0]
        assert item["is_deleted"] is True
        assert item["edited_at"] is not None
        assert item["timestamp"].endswith("+00:00")

    _run(lambda: _seed([row]), body)


def test_reply_link_resolves_quoted_message():
    """Yanit satiri, alintiladigi mesajin kim oldugunu ve metnini tasimali."""
    quoted = _msg(CHAT, 10, 0, content="satilik hesap var")
    reply = _msg(CHAT, 11, 1, content="fiyat ne")
    reply.reply_to_message_id = 10

    async def body(session):
        ctx = await messages_mod.message_context(
            reply.id, _Request(), before=5, after=5, db=session
        )
        item = next(m for m in ctx["results"] if m["id"] == reply.id)
        assert item["reply_to"]["message_id"] == 10
        assert item["reply_to"]["in_archive"] is True
        assert item["reply_to"]["row_id"] == quoted.id
        assert item["reply_to"]["sender_name"] == "Tester"
        assert item["reply_to"]["content"] == "satilik hesap var"
        # Alintisiz satirda alan hic gelmemeli: arayuz "yanit" cizmesin.
        other = next(m for m in ctx["results"] if m["id"] == quoted.id)
        assert "reply_to" not in other

    _run(lambda: _seed([quoted, reply]), body)


def test_reply_to_message_outside_the_window_is_still_resolved():
    """Pencere disina dusen alinti hedefi de DB'den cozulur."""
    quoted = _msg(CHAT, 1, 0, content="eski mesaj")
    between = _msg(CHAT, 2, 30, content="arada baska mesaj")
    reply = _msg(CHAT, 9, 60, content="ona cevap")
    reply.reply_to_message_id = 1

    async def body(session):
        ctx = await messages_mod.message_context(
            reply.id, _Request(), before=1, after=0, db=session
        )
        # Pencere yalnizca komsuyu tasir; alinti hedefi pencere disinda.
        assert [m["message_id"] for m in ctx["results"]] == [2, 9]
        assert ctx["results"][1]["reply_to"]["content"] == "eski mesaj"
        assert ctx["results"][1]["reply_to"]["in_archive"] is True

    _run(lambda: _seed([quoted, between, reply]), body)


def test_reply_to_a_message_missing_from_the_archive():
    """Arsivde olmayan alinti: yalnizca message_id doner, uydurma metin yok."""
    reply = _msg(CHAT, 5, 0, content="silinmis mesaja cevap")
    reply.reply_to_message_id = 4

    async def body(session):
        ctx = await messages_mod.message_context(
            reply.id, _Request(), before=1, after=1, db=session
        )
        quote = ctx["results"][0]["reply_to"]
        assert quote["in_archive"] is False
        assert quote["row_id"] is None and quote["content"] is None
        assert quote["message_id"] == 4

    _run(lambda: _seed([reply]), body)


def test_auth_and_missing_rows():
    rows = [_msg(CHAT, 1, 0)]

    async def body(session):
        unauth = await messages_mod.message_context(
            1, _Request(False), before=5, after=5, db=session
        )
        assert unauth.status_code == 401
        missing = await messages_mod.message_context(
            999, _Request(), before=5, after=5, db=session
        )
        assert missing.status_code == 404

    _run(lambda: _seed(rows), body)
