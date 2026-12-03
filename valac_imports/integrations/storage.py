"""Almacenamiento de documentos: disco local (dry-run/tests) o Supabase Storage privado."""
from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from pathlib import Path

SIGNED_URL_TTL = 600  # 10 minutos (arquitectura §12.1)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Storage(ABC):
    @abstractmethod
    def put(self, path: str, data: bytes, content_type: str) -> str: ...
    @abstractmethod
    def get(self, path: str) -> bytes: ...
    @abstractmethod
    def exists(self, path: str) -> bool: ...
    @abstractmethod
    def signed_url(self, path: str) -> str | None: ...


class LocalStorage(Storage):
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _p(self, path: str) -> Path:
        full = (self.root / path).resolve()
        if self.root.resolve() not in full.parents and full != self.root.resolve():
            raise ValueError(f"ruta fuera del almacenamiento: {path}")
        return full

    def put(self, path, data, content_type):
        p = self._p(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return path

    def get(self, path):
        return self._p(path).read_bytes()

    def exists(self, path):
        return self._p(path).is_file()

    def signed_url(self, path):
        return None


class SupabaseStorage(Storage):
    def __init__(self, client, bucket: str) -> None:
        self._b = client.storage.from_(bucket)

    def put(self, path, data, content_type):
        self._b.upload(path, data, {"content-type": content_type, "upsert": "true"})
        return path

    def get(self, path):
        return self._b.download(path)

    def exists(self, path):
        folder, _, name = path.rpartition("/")
        return any(o.get("name") == name for o in self._b.list(folder or None))

    def signed_url(self, path):
        resp = self._b.create_signed_url(path, SIGNED_URL_TTL)
        return resp.get("signedURL") or resp.get("signedUrl")
