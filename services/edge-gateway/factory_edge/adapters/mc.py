"""MELSEC MC 프로토콜(3E 프레임, 바이너리) 클라이언트와 PLC 어댑터.

지원: 일괄 읽기(0401)·일괄 쓰기(1401), 워드 단위(서브커맨드 0000)·비트 단위(0001).
디바이스 코드는 Q/L/iQ-F 호환 형식(3바이트 주소 + 1바이트 코드)입니다. iQ-R 전용
서브커맨드(0002/0003)는 기종 확정(12장 1번) 후 필요하면 추가합니다.

검증 범위: 저장소의 시뮬 MC 서버(factory_sim.mcserver)와의 통합 테스트만 수행했습니다.
실제 MELSEC CPU 와의 통신은 미검증입니다.
"""

import socket
import struct
import threading

from factory_common.lineconfig import PlcMap

DEVICE_CODES = {"X": 0x9C, "Y": 0x9D, "M": 0x90, "D": 0xA8}
CMD_READ, CMD_WRITE = 0x0401, 0x1401
SUB_WORD, SUB_BIT = 0x0000, 0x0001


class McError(RuntimeError):
    pass


def pack_bits(values: list[int]) -> bytes:
    """비트 단위 데이터: 1점 = 4비트, 한 바이트에 2점(상위 니블이 먼저)."""
    out = bytearray()
    for i in range(0, len(values), 2):
        hi = 1 if values[i] else 0
        lo = 1 if i + 1 < len(values) and values[i + 1] else 0
        out.append((hi << 4) | lo)
    return bytes(out)


def unpack_bits(data: bytes, count: int) -> list[int]:
    bits: list[int] = []
    for byte in data:
        bits.extend(((byte >> 4) & 1, byte & 1))
    return bits[:count]


def device_spec(kind: str, address: int, count: int) -> bytes:
    return address.to_bytes(3, "little") + bytes([DEVICE_CODES[kind]]) + struct.pack("<H", count)


class Mc3EClient:
    def __init__(self, host: str, port: int, timeout: float = 2.0) -> None:
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._lock = threading.Lock()

    def close(self) -> None:
        self._sock.close()

    def _recv(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise McError("PLC 연결이 끊어졌습니다.")
            buf.extend(chunk)
        return bytes(buf)

    def _request(self, command: int, sub: int, body: bytes) -> bytes:
        data = struct.pack("<HHH", 0x0010, command, sub) + body  # 감시 타이머 4초
        # 서브헤더 50 00, 네트워크 00, PC FF, 요구처 모듈 I/O 03FF, 국번 00
        frame = b"\x50\x00\x00\xff\xff\x03\x00" + struct.pack("<H", len(data)) + data
        with self._lock:
            self._sock.sendall(frame)
            head = self._recv(9)
            if head[:2] != b"\xd0\x00":
                raise McError(f"잘못된 응답 서브헤더: {head[:2].hex()}")
            payload = self._recv(struct.unpack("<H", head[7:9])[0])
        end_code = struct.unpack("<H", payload[:2])[0]
        if end_code != 0:
            raise McError(f"PLC 종료 코드 0x{end_code:04X}")
        return payload[2:]

    def read_words(self, kind: str, address: int, count: int) -> list[int]:
        data = self._request(CMD_READ, SUB_WORD, device_spec(kind, address, count))
        return list(struct.unpack(f"<{count}h", data))

    def read_bits(self, kind: str, address: int, count: int) -> list[int]:
        data = self._request(CMD_READ, SUB_BIT, device_spec(kind, address, count))
        return unpack_bits(data, count)

    def write_words(self, kind: str, address: int, values: list[int]) -> None:
        body = device_spec(kind, address, len(values))
        body += struct.pack(f"<{len(values)}H", *[v & 0xFFFF for v in values])
        self._request(CMD_WRITE, SUB_WORD, body)

    def write_bits(self, kind: str, address: int, values: list[int]) -> None:
        body = device_spec(kind, address, len(values)) + pack_bits(values)
        self._request(CMD_WRITE, SUB_BIT, body)


class McPlcAdapter:
    """plc_map.yaml 의 태그를 MC 프로토콜로 읽고 씁니다. 종류별로 한 번에 묶어 읽습니다."""

    def __init__(self, plc_map: PlcMap, host: str, port: int) -> None:
        self.map = plc_map
        self.client = Mc3EClient(host, port)
        self._ranges: dict[str, tuple[int, int]] = {}
        for tag in plc_map.tags.values():
            if tag.type == "block":
                continue
            last = tag.address + (1 if tag.type == "dword" else 0)
            lo, hi = self._ranges.get(tag.kind, (tag.address, last))
            self._ranges[tag.kind] = (min(lo, tag.address), max(hi, last))

    def read_all(self) -> dict[str, int]:
        raw: dict[str, list[int]] = {}
        for kind, (lo, hi) in self._ranges.items():
            count = hi - lo + 1
            read = self.client.read_words if kind == "D" else self.client.read_bits
            raw[kind] = read(kind, lo, count)
        out: dict[str, int] = {}
        for name, tag in self.map.tags.items():
            if tag.type == "block":
                continue
            i = tag.address - self._ranges[tag.kind][0]
            if tag.type == "dword":
                out[name] = (raw["D"][i] & 0xFFFF) | ((raw["D"][i + 1] & 0xFFFF) << 16)
            else:
                out[name] = raw[tag.kind][i]
        return out

    def write(self, tag: str, value: int | bool) -> None:
        t = self.map[tag]
        if t.kind == "D":
            self.client.write_words("D", t.address, [int(value)])
        else:
            self.client.write_bits(t.kind, t.address, [int(bool(value))])

    def write_block(self, tag: str, values: list[int]) -> None:
        t = self.map[tag]
        self.client.write_words(t.kind, t.address, values[: t.length])

    def close(self) -> None:
        self.client.close()
