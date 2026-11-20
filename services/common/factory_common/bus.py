"""이벤트·텔레메트리 버스.

토픽 규칙: factory/{line_id}/{domain}/{entity}/{metric}  (CLAUDE.md 9.2)
- InProcessBus: 단일 프로세스(개발·테스트·데이터 생성)용. 발행 즉시 구독자를 동기 호출합니다.
- MqttBus: Mosquitto 연동(MQTT_URL 설정 시). 브로커가 필요하며 이 저장소에서는 실행 미검증입니다.
"""

import json
import threading
from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import urlparse

Handler = Callable[[str, dict[str, Any]], None]


def topic_matches(pattern: str, topic: str) -> bool:
    """MQTT 와일드카드(+ 한 단계, # 이후 전체) 매칭."""
    p, t = pattern.split("/"), topic.split("/")
    for i, part in enumerate(p):
        if part == "#":
            return True
        if i >= len(t) or (part != "+" and part != t[i]):
            return False
    return len(p) == len(t)


class EventBus(Protocol):
    def publish(self, topic: str, payload: dict[str, Any]) -> None: ...
    def subscribe(self, pattern: str, handler: Handler) -> None: ...
    def close(self) -> None: ...


class InProcessBus:
    def __init__(self) -> None:
        self._subs: list[tuple[str, Handler]] = []
        self._lock = threading.Lock()

    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subs)
        for pattern, handler in subs:
            if topic_matches(pattern, topic):
                handler(topic, payload)

    def subscribe(self, pattern: str, handler: Handler) -> None:
        with self._lock:
            self._subs.append((pattern, handler))

    def close(self) -> None:
        with self._lock:
            self._subs.clear()


class MqttBus:  # pragma: no cover - 브로커 필요(미검증)
    def __init__(self, url: str) -> None:
        import paho.mqtt.client as mqtt

        parsed = urlparse(url)
        self._subs: list[tuple[str, Handler]] = []
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self._client.on_message = self._on_message
        self._client.on_connect = self._on_connect
        self._client.connect(parsed.hostname or "localhost", parsed.port or 1883)
        self._client.loop_start()

    def _on_connect(self, client: Any, *_: Any) -> None:
        for pattern, _handler in self._subs:
            client.subscribe(pattern)

    def _on_message(self, _client: Any, _userdata: Any, msg: Any) -> None:
        try:
            payload = json.loads(msg.payload)
        except ValueError:
            return
        for pattern, handler in list(self._subs):
            if topic_matches(pattern, msg.topic):
                handler(msg.topic, payload)

    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        self._client.publish(topic, json.dumps(payload, default=str))

    def subscribe(self, pattern: str, handler: Handler) -> None:
        self._subs.append((pattern, handler))
        self._client.subscribe(pattern)

    def close(self) -> None:
        self._client.loop_stop()
        self._client.disconnect()


def create_bus(mqtt_url: str | None) -> EventBus:
    return MqttBus(mqtt_url) if mqtt_url else InProcessBus()


def topic(line_id: str, *parts: str) -> str:
    return "/".join(("factory", line_id, *parts))
