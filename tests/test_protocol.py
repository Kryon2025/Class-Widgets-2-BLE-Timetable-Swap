# -*- coding: utf-8 -*-
"""协议层测试：长度前缀帧、JSON 编解码、GATT 分片与逐字节重组。"""
from __future__ import annotations

import json
import struct
import unittest

import _bootstrap  # noqa: F401

from bridge.protocol import (
    DEFAULT_CHUNK,
    FrameDecoder,
    ProtocolError,
    chunk_bytes,
    decode_payload,
    encode_frame,
    encode_frame_bytes,
    encode_messages,
)


class ProtocolTests(unittest.TestCase):
    def test_roundtrip_chinese(self):
        msg = {"t": "res", "id": 7, "ok": True, "message": "已互换「语文」与「数学」", "state": {"today": {"weekdayName": "周三"}}}
        frame = encode_frame(msg)
        self.assertEqual(struct.unpack(">I", frame[:4])[0], len(frame) - 4)
        decoder = FrameDecoder()
        payloads = decoder.feed(frame)
        self.assertEqual(len(payloads), 1)
        self.assertEqual(decode_payload(payloads[0]), msg)
        self.assertEqual(decoder.pending_bytes, 0)

    def test_split_20_byte_chunks_and_byte_by_byte(self):
        msg = {"t": "event", "event": "state", "state": {"entries": [{"name": "物理" * 20}] * 10}}
        frame = encode_frame(msg)
        chunks = chunk_bytes(frame, DEFAULT_CHUNK)
        self.assertTrue(all(len(c) <= 20 for c in chunks))
        decoder = FrameDecoder()
        got = []
        for chunk in chunks:
            got.extend(decoder.feed(chunk))
        self.assertEqual(len(got), 1)
        self.assertEqual(decode_payload(got[0])["state"]["entries"][0]["name"], "物理" * 20)

        decoder2 = FrameDecoder()
        got2 = []
        for i in range(len(frame)):
            got2.extend(decoder2.feed(frame[i:i + 1]))
        self.assertEqual(len(got2), 1)
        self.assertEqual(decoder2.bytes_received, len(frame))

    def test_multiple_frames_in_one_gatt_write(self):
        messages = [{"t": "hello_ok", "n": i} for i in range(3)]
        data = encode_frame(messages[0]) + encode_frame(messages[1]) + encode_frame(messages[2])
        payloads = FrameDecoder().feed(data)
        self.assertEqual([json.loads(p)["n"] for p in payloads], [0, 1, 2])

    def test_encode_messages_chunks(self):
        chunks = encode_messages([{"t": "a"}, {"t": "b"}], 16)
        self.assertTrue(all(len(c) <= 16 for c in chunks))
        decoder = FrameDecoder()
        payloads = []
        for c in chunks:
            payloads.extend(decoder.feed(c))
        self.assertEqual([json.loads(p)["t"] for p in payloads], ["a", "b"])

    def test_empty_and_oversize_frames_rejected(self):
        with self.assertRaises(ProtocolError):
            FrameDecoder().feed(struct.pack(">I", 0))
        d = FrameDecoder()
        d.feed(b"abc")
        with self.assertRaises(ProtocolError):
            d.feed(struct.pack(">I", 1024 * 1024))
        self.assertEqual(d.pending_bytes, 0)
        with self.assertRaises(ProtocolError):
            encode_frame_bytes(b"x" * (512 * 1024 + 1))

    def test_invalid_json_rejected(self):
        with self.assertRaises(ProtocolError):
            decode_payload(b"not json")
        with self.assertRaises(ProtocolError):
            decode_payload(b"[1,2,3]")

    def test_partial_header(self):
        d = FrameDecoder()
        frame = encode_frame({"t": "ping"})
        self.assertEqual(d.feed(frame[:2]), [])
        self.assertEqual(d.feed(frame[2:3]), [])
        got = d.feed(frame[3:])
        self.assertEqual(len(got), 1)
        self.assertEqual(json.loads(got[0])["t"], "ping")

    def test_chunk_size_bounds(self):
        self.assertEqual(len(chunk_bytes(b"abcdef", 0)), 6)
        self.assertEqual(len(chunk_bytes(b"abcdef", 4)), 2)
        self.assertEqual(chunk_bytes(b"", 20), [b""])


if __name__ == "__main__":
    unittest.main()
