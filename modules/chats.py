"""Persistent multi-chat store with compactable memory."""

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import config

_store_lock = threading.Lock()
_store = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _title_from(text: str) -> str:
    clean = " ".join((text or "").split())
    if not clean:
        return "New chat"
    return clean[:48] + ("…" if len(clean) > 48 else "")


class ChatStore:
    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root or config.CHATS_DIR)
        self.root.mkdir(exist_ok=True)
        self.index_path = self.root / "index.json"
        self._lock = threading.Lock()

    def _read_index(self) -> list:
        if not self.index_path.exists():
            return []
        try:
            return json.loads(self.index_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []

    def _write_index(self, items: list) -> None:
        self.index_path.write_text(json.dumps(items, indent=2), encoding="utf-8")

    def _chat_path(self, chat_id: str) -> Path:
        return self.root / f"{chat_id}.json"

    def _read_chat(self, chat_id: str) -> Optional[dict]:
        path = self._chat_path(chat_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def _write_chat(self, chat: dict) -> None:
        path = self._chat_path(chat["id"])
        path.write_text(json.dumps(chat, indent=2, ensure_ascii=False), encoding="utf-8")

    def _touch_index(self, chat: dict) -> None:
        items = [i for i in self._read_index() if i.get("id") != chat["id"]]
        items.insert(0, {
            "id": chat["id"],
            "title": chat.get("title") or "New chat",
            "updated_at": chat.get("updated_at"),
            "message_count": len(chat.get("messages") or []),
        })
        self._write_index(items)

    def list_chats(self) -> list:
        with self._lock:
            return self._read_index()

    def create(self, title: str = "New chat") -> dict:
        with self._lock:
            chat = {
                "id": str(uuid.uuid4()),
                "title": title or "New chat",
                "created_at": _now(),
                "updated_at": _now(),
                "memory": "",
                "compacted_until": 0,
                "messages": [],
            }
            self._write_chat(chat)
            self._touch_index(chat)
            return chat

    def get(self, chat_id: str) -> Optional[dict]:
        with self._lock:
            return self._read_chat(chat_id)

    def get_or_create(self, chat_id: Optional[str]) -> dict:
        if chat_id:
            chat = self.get(chat_id)
            if chat:
                return chat
        return self.create()

    def delete(self, chat_id: str) -> bool:
        with self._lock:
            path = self._chat_path(chat_id)
            if path.exists():
                path.unlink()
            items = [i for i in self._read_index() if i.get("id") != chat_id]
            self._write_index(items)
            return True

    def clear_messages(self, chat_id: str) -> Optional[dict]:
        with self._lock:
            chat = self._read_chat(chat_id)
            if not chat:
                return None
            chat["messages"] = []
            chat["memory"] = ""
            chat["compacted_until"] = 0
            chat["updated_at"] = _now()
            self._write_chat(chat)
            self._touch_index(chat)
            return chat

    def clear_all(self) -> None:
        with self._lock:
            for path in self.root.glob("*.json"):
                path.unlink()
            self._write_index([])

    def append_turn(self, chat_id: str, user_text: str, assistant_text: str,
                    display: Optional[dict] = None, sources: Optional[list] = None) -> dict:
        with self._lock:
            chat = self._read_chat(chat_id)
            if not chat:
                raise KeyError(chat_id)
            chat.setdefault("messages", [])
            chat["messages"].append({"role": "user", "content": user_text})
            chat["messages"].append({
                "role": "assistant",
                "content": assistant_text,
                "display": display,
                "sources": sources or [],
            })
            if chat.get("title") in (None, "", "New chat") and user_text.strip():
                chat["title"] = _title_from(user_text)
            chat["updated_at"] = _now()
            self._write_chat(chat)
            self._touch_index(chat)
            return chat

    def llm_history(self, chat_id: str) -> list:
        chat = self.get(chat_id)
        if not chat:
            return []
        keep = config.CHAT_KEEP_RECENT
        return [
            {"role": m["role"], "content": m.get("content", "")}
            for m in (chat.get("messages") or [])[-keep:]
            if m.get("role") in ("user", "assistant")
        ]

    def should_compact(self, chat_id: str) -> bool:
        chat = self.get(chat_id)
        if not chat:
            return False
        messages = chat.get("messages") or []
        compacted_until = int(chat.get("compacted_until") or 0)
        return (
            len(messages) >= config.CHAT_COMPACT_AFTER
            and len(messages) - compacted_until >= config.CHAT_KEEP_RECENT
        )

    def pending_compact_messages(self, chat_id: str) -> list:
        chat = self.get(chat_id)
        if not chat:
            return []
        messages = chat.get("messages") or []
        keep = config.CHAT_KEEP_RECENT
        start = int(chat.get("compacted_until") or 0)
        older = messages[start:-keep] if keep else messages[start:]
        return [
            {"role": m.get("role"), "content": m.get("content", "")}
            for m in older
            if m.get("role") in ("user", "assistant")
        ]

    def attach_document(self, chat_id: str, file_name: str) -> Optional[dict]:
        """Record that a file was added from this chat (scopes its retrieval)."""
        with self._lock:
            chat = self._read_chat(chat_id)
            if not chat:
                return None
            docs = chat.setdefault("documents", [])
            if file_name not in docs:
                docs.append(file_name)
                chat["updated_at"] = _now()
                self._write_chat(chat)
            return chat

    def documents_by_chat(self) -> dict:
        """chat_id -> attached file names, for every chat."""
        with self._lock:
            out = {}
            for item in self._read_index():
                chat = self._read_chat(item.get("id", ""))
                if chat and chat.get("documents"):
                    out[chat["id"]] = list(chat["documents"])
            return out

    def set_memory(self, chat_id: str, memory: str, compacted_until: int) -> dict:
        with self._lock:
            chat = self._read_chat(chat_id)
            if not chat:
                raise KeyError(chat_id)
            chat["memory"] = memory
            chat["compacted_until"] = compacted_until
            chat["updated_at"] = _now()
            self._write_chat(chat)
            self._touch_index(chat)
            return chat


def get_chat_store() -> ChatStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = ChatStore()
    return _store
