from __future__ import annotations

import unittest

from watch_health.ingest.ble_hr import parse_heart_rate_measurement


class TestBleHeartRateParser(unittest.TestCase):
    def test_parse_uint8_with_contact_and_rr(self) -> None:
        # flags = 0b00010110 (0x16): 8-bit HR, contact detected (3), RR present
        # bpm = 76 (0x4C)
        # rr = 820 -> 820 * 1000 / 1024 = 800.8 ms
        payload = bytes([0x16, 76]) + (820).to_bytes(2, "little")
        reading = parse_heart_rate_measurement(payload)
        self.assertEqual(reading.bpm, 76)
        self.assertEqual(reading.contact_status, "detected")
        self.assertIsNone(reading.energy_expended_kj)
        self.assertEqual(reading.rr_intervals_ms, (800.8,))

    def test_parse_uint16_with_energy_and_not_detected(self) -> None:
        # flags = 0b00001101 (0x0D): 16-bit HR, contact not_detected (2), energy present
        payload = bytes([0x0D]) + (182).to_bytes(2, "little") + (250).to_bytes(2, "little")
        reading = parse_heart_rate_measurement(payload)
        self.assertEqual(reading.bpm, 182)
        self.assertEqual(reading.contact_status, "not_detected")
        self.assertEqual(reading.energy_expended_kj, 250)
        self.assertEqual(reading.rr_intervals_ms, ())

    def test_reject_short_payload(self) -> None:
        with self.assertRaises(ValueError):
            parse_heart_rate_measurement(b"\x00")
        with self.assertRaises(ValueError):
            parse_heart_rate_measurement(b"\x01\x40")


if __name__ == "__main__":
    unittest.main()
