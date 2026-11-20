"""시뮬 PLC 를 MC 프로토콜(3E 바이너리)로 노출하는 TCP 서버.

게이트웨이의 실제 PLC 어댑터(McPlcAdapter)를 장비 없이 시험하기 위한 것입니다.
지원 명령: 일괄 읽기 0401, 일괄 쓰기 1401 (워드/비트 단위).
"""

import socketserver
import struct
import threading

from factory_sim.plc import SimPlc

CODE_TO_KIND = {0x9C: "X", 0x9D: "Y", 0x90: "M", 0xA8: "D"}
END_OK, END_BAD_COMMAND, END_BAD_DEVICE = 0x0000, 0xC059, 0xC056


def _response(end_code: int, data: bytes = b"") -> bytes:
    body = struct.pack("<H", end_code) + data
    return b"\xd0\x00\x00\xff\xff\x03\x00" + struct.pack("<H", len(body)) + body


def handle_frame(plc: SimPlc, data: bytes) -> bytes:
    """요청 데이터부(감시 타이머부터)를 처리해 응답 프레임을 만듭니다."""
    _timer, command, sub = struct.unpack("<HHH", data[:6])
    address = int.from_bytes(data[6:9], "little")
    kind = CODE_TO_KIND.get(data[9])
    count = struct.unpack("<H", data[10:12])[0]
    payload = data[12:]
    if kind is None or address + count > 2048 or (kind != "D" and address + count > 256
                                                    and kind in "XY"):
        return _response(END_BAD_DEVICE)
    if command == 0x0401:
        if sub == 0x0000:  # 워드 단위
            if kind == "D":
                words = plc.read_device("D", address, count)
            else:  # 비트 디바이스를 16점 = 1워드로
                bits = plc.read_device(kind, address, count * 16)
                words = [
                    sum(b << i for i, b in enumerate(bits[w * 16 : w * 16 + 16]))
                    for w in range(count)
                ]
            return _response(END_OK, struct.pack(f"<{count}H", *[w & 0xFFFF for w in words]))
        if sub == 0x0001 and kind != "D":
            bits = plc.read_device(kind, address, count)
            out = bytearray()
            for i in range(0, count, 2):
                out.append((bits[i] << 4) | (bits[i + 1] if i + 1 < count else 0))
            return _response(END_OK, bytes(out))
    elif command == 0x1401:
        if sub == 0x0000 and kind == "D":
            plc.write_device("D", address, list(struct.unpack(f"<{count}h", payload[: count * 2])))
            return _response(END_OK)
        if sub == 0x0001 and kind != "D":
            bits = []
            for byte in payload:
                bits.extend(((byte >> 4) & 1, byte & 1))
            plc.write_device(kind, address, bits[:count])
            return _response(END_OK)
    return _response(END_BAD_COMMAND)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        plc: SimPlc = self.server.plc  # type: ignore[attr-defined]
        sock = self.request
        while True:
            head = self._recv(9)
            if head is None or head[:2] != b"\x50\x00":
                return
            data = self._recv(struct.unpack("<H", head[7:9])[0])
            if data is None:
                return
            sock.sendall(handle_frame(plc, data))

    def _recv(self, n: int) -> bytes | None:
        buf = bytearray()
        while len(buf) < n:
            try:
                chunk = self.request.recv(n - len(buf))
            except OSError:
                return None
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf)


class McSimServer:
    def __init__(self, plc: SimPlc, host: str = "127.0.0.1", port: int = 0) -> None:
        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self._server = socketserver.ThreadingTCPServer((host, port), _Handler)
        self._server.daemon_threads = True
        self._server.plc = plc  # type: ignore[attr-defined]
        address = self._server.server_address
        self.host: str = str(address[0])
        self.port: int = int(address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> "McSimServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
