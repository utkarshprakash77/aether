"""Event transport: Kafka when AETHER_KAFKA_BOOTSTRAP is set, else an in-process queue with the same interface."""
from __future__ import annotations
import json, queue
from ..config import get_settings


class InMemoryBus:
    name = "in-memory"
    def __init__(self): self.q: queue.Queue = queue.Queue()
    def send(self, key: str, event: dict): self.q.put(event)
    def poll(self, max_records: int, timeout: float = .2) -> list[dict]:
        out = []
        try:
            out.append(self.q.get(timeout=timeout))
            while len(out) < max_records: out.append(self.q.get_nowait())
        except queue.Empty: pass
        return out
    def flush(self): ...
    def close(self): ...


class KafkaBus:
    name = "kafka"
    def __init__(self, bootstrap: str, topic: str, group: str = "aether-scorer"):
        from kafka import KafkaConsumer, KafkaProducer
        self.topic = topic
        self.p = KafkaProducer(bootstrap_servers=bootstrap, key_serializer=str.encode, value_serializer=lambda v: json.dumps(v, default=str).encode(), linger_ms=20)
        self.c = KafkaConsumer(topic, bootstrap_servers=bootstrap, group_id=group, auto_offset_reset="earliest", enable_auto_commit=False,
                               value_deserializer=lambda b: json.loads(b.decode()))
    def send(self, key, event): self.p.send(self.topic, key=str(key), value=event)       # keyed by customer => per-customer ordering
    def poll(self, max_records, timeout=.5):
        recs = self.c.poll(timeout_ms=int(timeout * 1000), max_records=max_records)
        out = [r.value for lst in recs.values() for r in lst]
        if out: self.c.commit()                                                       # at-least-once; store is idempotent
        return out
    def flush(self): self.p.flush()
    def close(self): self.p.close(); self.c.close()


def make_bus():
    s = get_settings()
    if s.kafka_bootstrap:
        try: return KafkaBus(s.kafka_bootstrap, s.kafka_topic)
        except Exception: pass
    return InMemoryBus()
