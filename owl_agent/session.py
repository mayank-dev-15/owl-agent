"""Chat sessions persisted as JSON under ~/.owl-agent/sessions/."""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

from pydantic import BaseModel, Field

from .providers import Msg


class Session(BaseModel):
    id: str
    title: str = "New chat"
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    provider: str = ""
    model: str = ""
    messages: list[Msg] = Field(default_factory=list)

    def touch(self) -> None:
        self.updated_at = time.time()

    def meta(self) -> dict:
        return {"id": self.id, "title": self.title, "created_at": self.created_at,
                "updated_at": self.updated_at, "provider": self.provider,
                "model": self.model, "message_count": len(self.messages)}


class SessionStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, sid: str) -> Path:
        if not re.fullmatch(r"[0-9a-f-]{8,36}", sid):
            raise ValueError("bad session id")
        return self.root / f"{sid}.json"

    def new(self, provider: str = "", model: str = "") -> Session:
        s = Session(id=str(uuid.uuid4()), provider=provider, model=model)
        self.save(s)
        return s

    def save(self, s: Session) -> None:
        s.touch()
        tmp = self._path(s.id).with_suffix(".tmp")
        tmp.write_text(s.model_dump_json(), encoding="utf-8")
        tmp.replace(self._path(s.id))

    def load(self, sid: str) -> Session | None:
        p = self._path(sid)
        if not p.exists():
            return None
        try:
            return Session.model_validate_json(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    def delete(self, sid: str) -> bool:
        p = self._path(sid)
        if p.exists():
            p.unlink()
            return True
        return False

    def list_meta(self) -> list[dict]:
        out = []
        for p in self.root.glob("*.json"):
            try:
                s = Session.model_validate_json(p.read_text(encoding="utf-8"))
                out.append(s.meta())
            except Exception:
                continue
        out.sort(key=lambda m: m["updated_at"], reverse=True)
        return out


def title_from(text: str) -> str:
    text = " ".join((text or "").split())
    if not text:
        return "New chat"
    return (text[:57] + "…") if len(text) > 58 else text
