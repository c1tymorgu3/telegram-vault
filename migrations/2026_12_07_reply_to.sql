-- Alinti izi: mesaj bir baska mesaja yanit olarak yazildiysa hedefin message_id'si.
-- Canli kurulum bu kolonu paneli yeniden baslatmadan once ister; create_all
-- mevcut tabloya kolon eklemez. Idempotent: tekrar kosmak zarar vermez.

ALTER TABLE messages ADD COLUMN IF NOT EXISTS reply_to_message_id bigint;

-- Pencere sorgusu her zaman (chat_id, reply_to_message_id) uzerinden hedefi
-- ariyor; kolon dolu olduktan sonra bu index tek tek aramayi kaldirir.
CREATE INDEX IF NOT EXISTS ix_messages_chat_reply
    ON messages (chat_id, reply_to_message_id)
    WHERE reply_to_message_id IS NOT NULL;
