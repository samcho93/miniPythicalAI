"""객체 저장소(이미지·파형·모델 아티팩트).

- LocalObjectStore: 로컬 폴더(기본 ./data/objects). 개발·테스트용.
- MinioObjectStore: MinIO(S3). MINIO_ENDPOINT 설정 시 사용하며 `minio` 패키지가 필요합니다(실행 미검증).
"""

import io
from pathlib import Path
from typing import Protocol


class ObjectStore(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...


class LocalObjectStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError(f"잘못된 객체 키: {key}")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()


class MinioObjectStore:  # pragma: no cover - MinIO 필요(미검증)
    def __init__(self, endpoint: str, access_key: str, secret_key: str, bucket: str) -> None:
        from minio import Minio

        self._client = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=False)
        self._bucket = bucket
        if not self._client.bucket_exists(bucket):
            self._client.make_bucket(bucket)

    def put(self, key: str, data: bytes) -> None:
        self._client.put_object(self._bucket, key, io.BytesIO(data), len(data))

    def get(self, key: str) -> bytes:
        resp = self._client.get_object(self._bucket, key)
        try:
            return bytes(resp.read())
        finally:
            resp.close()
            resp.release_conn()

    def exists(self, key: str) -> bool:
        try:
            self._client.stat_object(self._bucket, key)
        except Exception:
            return False
        return True


def create_object_store() -> ObjectStore:
    from factory_common.settings import get_settings

    s = get_settings()
    if s.minio_endpoint:
        return MinioObjectStore(
            s.minio_endpoint, s.minio_root_user, s.minio_root_password, s.minio_bucket
        )
    return LocalObjectStore(s.object_dir)
