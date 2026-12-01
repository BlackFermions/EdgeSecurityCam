from datetime import datetime, timezone
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from src.noc.sia import event_frame, null_frame, pack, unpack
from src.noc.transport import Rejected, exchange, validate_ack
from tools.noc_prueba import find_event, main


NOW = datetime(2026, 12, 1, 19, 50, tzinfo=timezone.utc)


class NocTransportTests(unittest.TestCase):
    def test_explicit_receiver_avoids_none_and_extended_text_is_framed(self):
        frame = event_frame("0001", 9001, "010", NOW, code="RP", partition="0010",
                            text="PRUEBA PILOTO-02", receiver="0")
        body = unpack(frame)
        self.assertIn('"SIA-DCS"9001R0L0#0001', body)
        self.assertIn("Nri0010/RP010][SPRUEBA PILOTO-02]", body)
        self.assertIn('"NULL"0000R0L0#0001[]', unpack(null_frame("0001", NOW, receiver="0")))

    def test_extended_text_cannot_inject_fields_or_controls(self):
        for text in ("texto][BA003", "texto\r", "texto\n", "ñ", "a" * 81):
            with self.subTest(text=text), self.assertRaises(ValueError):
                event_frame("0001", 1, "001", NOW, text=text)
        with self.assertRaises(ValueError):
            event_frame("0001", 1, "001", NOW, receiver="0None")

    def test_ack_must_match_sequence_account_and_crc(self):
        good = pack('"ACK"9001R0L0#0001[]')
        self.assertEqual(validate_ack(good, "0001", 9001), '"ACK"9001R0L0#0001[]')
        for response in (pack('"ACK"9002R0L0#0001[]'), pack('"ACK"9001R0L0#0002[]'),
                         pack('"ACK"9001NoneL0#0001[]'), good[:1] + b"0000" + good[5:]):
            with self.subTest(response=response), self.assertRaises(ValueError):
                validate_ack(response, "0001", 9001)

    def test_nak_and_duh_are_not_success(self):
        for token in ("NAK", "DUH"):
            response = pack(f'"{token}"0000R0L0A0[]_19:50:00,12-01-2026')
            with self.assertRaisesRegex(Rejected, token):
                validate_ack(response, "0001", 9001)

    def test_network_retry_keeps_same_frame_and_stops_at_limit(self):
        frame = event_frame("0001", 9001, "999", NOW, code="RP", receiver="0")
        with patch("src.noc.transport.socket.create_connection", side_effect=TimeoutError("sin respuesta")) as create:
            with self.assertRaisesRegex(ConnectionError, "2 intento"):
                exchange(frame, "127.0.0.1", 5000, "tcp", "0001", 9001, attempts=2)
            self.assertEqual(create.call_count, 2)

    def test_invalid_parameters_are_rejected_before_network(self):
        frame = event_frame("0001", 9001, "999", NOW, code="RP", receiver="0")
        for protocol, timeout, attempts in (("http", 1, 1), ("tcp", float("nan"), 1),
                                            ("tcp", 0, 1), ("tcp", 1, 4)):
            with patch("src.noc.transport.socket.create_connection") as create:
                with self.assertRaises(ValueError):
                    exchange(frame, "127.0.0.1", 5000, protocol, "0001", 9001, timeout, attempts)
                create.assert_not_called()
        with self.assertRaises(ValueError):
            exchange(frame, "127.0.0.1", 5000, "tcp", "0002", 9001)

    def round_trip(self, protocol):
        frame = event_frame("0001", 9001, "999", NOW, code="RP", receiver="0")
        acknowledgement = pack('"ACK"9001R0L0#0001[]')
        errors, received = [], []
        kind = socket.SOCK_STREAM if protocol == "tcp" else socket.SOCK_DGRAM
        with socket.socket(socket.AF_INET, kind) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.settimeout(3)
            if protocol == "tcp":
                listener.listen(1)

            def receiver():
                try:
                    if protocol == "tcp":
                        connection, _ = listener.accept()
                        with connection:
                            connection.settimeout(3)
                            data = bytearray()
                            while b"\r" not in data:
                                chunk = connection.recv(4096)
                                if not chunk:
                                    raise ValueError("EOF de prueba")
                                data.extend(chunk)
                            received.append(bytes(data))
                            # ACK fragmentado: TCP no conserva límites de mensajes.
                            connection.sendall(acknowledgement[:7])
                            connection.sendall(acknowledgement[7:])
                    else:
                        data, address = listener.recvfrom(4096)
                        received.append(data)
                        listener.sendto(acknowledgement, address)
                except Exception as error:
                    errors.append(error)

            worker = threading.Thread(target=receiver, daemon=True)
            worker.start()
            try:
                result = exchange(frame, "127.0.0.1", listener.getsockname()[1], protocol,
                                  "0001", 9001, timeout=2)
            finally:
                worker.join(4)
            self.assertFalse(worker.is_alive())
            self.assertFalse(errors, errors)
            self.assertEqual(received, [frame])
            self.assertTrue(result["confirmado_sia"])

    def test_tcp_loopback_with_fragmented_ack(self):
        self.round_trip("tcp")

    def test_udp_loopback(self):
        self.round_trip("udp")

    def test_api_verification_requires_marker_and_sequence(self):
        event = {"raw_event": '"SIA-DCS"9001R0L0#0001[SPRUEBA-A]', "event_type": "TEST"}
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, limit):
                return json.dumps([event]).encode()
        with patch("tools.noc_prueba.urllib.request.urlopen", return_value=Response()):
            self.assertEqual(find_event("http://noc.invalid", "PRUEBA-A", 9001, seconds=0), event)
            self.assertIsNone(find_event("http://noc.invalid", "PRUEBA-B", 9001, seconds=0))
            self.assertIsNone(find_event("http://noc.invalid", "PRUEBA-A", 9002, seconds=0))

    def test_cli_records_real_ack_and_api_as_separate_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch("tools.noc_prueba.exchange", return_value={"confirmado_sia": True}), \
                    patch("tools.noc_prueba.find_event", return_value=None):
                result = main(["--carpeta", folder, "--host", "127.0.0.1"])
            self.assertEqual(result, 2)
            files = list(Path(folder).glob("*.jsonl"))
            self.assertEqual(len(files), 1)
            record = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertTrue(record["confirmado_sia"])
            self.assertFalse(record["visible_en_api"])
            self.assertEqual(record["codigo"], "RP")
            self.assertEqual(record["particion"], "0010")
            self.assertEqual(record["zona_solicitada"], "010")


if __name__ == "__main__":
    unittest.main()
