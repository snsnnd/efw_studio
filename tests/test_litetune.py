import unittest

from efw_studio.litetune import (
    DEFAULT_MAX_DECODED_FRAME,
    LiteTuneProtocolError,
    LiteTuneStatus,
    LiteTuneStreamParser,
    LiteTuneType,
    build_discover_frame,
    decode_wire_frame,
    encode_frame,
    parse_command_response,
    parse_register_begin,
    parse_status,
)


def register_begin_payload(version=(0, 5, 0), *, max_frame=256, name="g431"):
    encoded_name = name.encode("utf-8")
    return (
        bytes(version)
        + max_frame.to_bytes(2, "little")
        + (0x0F).to_bytes(4, "little")
        + bytes((1,))
        + (2).to_bytes(2, "little")
        + (3).to_bytes(2, "little")
        + bytes((len(encoded_name),))
        + encoded_name
    )


class LiteTuneHostTest(unittest.TestCase):
    def test_round_trip_preserves_zero_bytes_and_fields(self):
        wire = encode_frame(LiteTuneType.LOG_TEXT, 7, b"a\x00b\x00c")
        frame = decode_wire_frame(wire)
        self.assertEqual(frame.type, LiteTuneType.LOG_TEXT)
        self.assertEqual(frame.frame_id, 7)
        self.assertEqual(frame.payload, b"a\x00b\x00c")

    def test_cobs_full_block_has_no_extra_empty_block(self):
        payload = b"A" * 241
        wire = encode_frame(0x12, 0x0101010101010101, payload)
        # 11-byte header + 241-byte payload + 2-byte CRC = one full 254-byte
        # COBS block, followed by the wire delimiter.
        self.assertEqual(len(wire), 256)
        self.assertEqual(decode_wire_frame(wire).payload, payload)

    def test_stream_parser_handles_fragmentation_and_coalescing(self):
        first = encode_frame(LiteTuneType.LOG_TEXT, 1, b"first")
        second = encode_frame(LiteTuneType.LOG_TEXT, 2, b"second")
        parser = LiteTuneStreamParser()

        self.assertEqual(parser.feed(first[:3]).frames, ())
        self.assertEqual(parser.feed(first[3:] + second).errors, ())
        batch = parser.feed(b"")
        self.assertEqual([frame.frame_id for frame in batch.frames], [])
        self.assertEqual(parser.last_frame_id, 2)

    def test_crc_error_is_reported_and_next_frame_is_still_parsed(self):
        damaged = bytearray(encode_frame(LiteTuneType.LOG_TEXT, 1, b"payload"))
        damaged[-2] ^= 0x01
        valid = encode_frame(LiteTuneType.LOG_TEXT, 2, b"valid")
        batch = LiteTuneStreamParser().feed(bytes(damaged) + valid)
        self.assertEqual([error.status for error in batch.errors], [LiteTuneStatus.CRC_ERROR])
        self.assertEqual([frame.frame_id for frame in batch.frames], [2])

    def test_malformed_cobs_reports_frame_decode_error(self):
        with self.assertRaises(LiteTuneProtocolError) as context:
            decode_wire_frame(b"\x03\x01\x00")
        self.assertEqual(context.exception.status, LiteTuneStatus.FRAME_DECODE_ERROR)

    def test_oversized_frame_is_bounded_and_resynchronizes(self):
        encoded_limit = DEFAULT_MAX_DECODED_FRAME + DEFAULT_MAX_DECODED_FRAME // 254 + 1
        oversized = (b"\x01" * (encoded_limit + 1)) + b"\x00"
        valid = encode_frame(LiteTuneType.LOG_TEXT, 1, b"valid")
        batch = LiteTuneStreamParser().feed(oversized + valid)
        self.assertEqual([error.status for error in batch.errors], [LiteTuneStatus.TOO_LARGE])
        self.assertEqual([frame.frame_id for frame in batch.frames], [1])

    def test_version_mismatch_has_protocol_error_code(self):
        frame = decode_wire_frame(
            encode_frame(LiteTuneType.REGISTER_BEGIN, 1, register_begin_payload((0, 4, 0)))
        )
        with self.assertRaises(LiteTuneProtocolError) as context:
            parse_register_begin(frame)
        self.assertEqual(context.exception.status, LiteTuneStatus.VERSION_UNSUPPORTED)

        batch = LiteTuneStreamParser().feed(
            encode_frame(LiteTuneType.REGISTER_BEGIN, 1, register_begin_payload((0, 4, 0)))
        )
        self.assertEqual([error.status for error in batch.errors], [LiteTuneStatus.VERSION_UNSUPPORTED])
        self.assertEqual(batch.frames, ())

    def test_stream_parser_rejects_duplicate_and_out_of_order_ids(self):
        parser = LiteTuneStreamParser()
        first = parser.feed(encode_frame(LiteTuneType.LOG_TEXT, 9, b"first"))
        self.assertEqual([frame.frame_id for frame in first.frames], [9])
        batch = parser.feed(
            encode_frame(LiteTuneType.LOG_TEXT, 9, b"duplicate")
            + encode_frame(LiteTuneType.LOG_TEXT, 8, b"old")
            + encode_frame(LiteTuneType.LOG_TEXT, 10, b"new")
        )
        self.assertEqual([error.status for error in batch.errors], [LiteTuneStatus.REPLAY, LiteTuneStatus.REPLAY])
        self.assertEqual([frame.frame_id for frame in batch.frames], [10])

    def test_status_and_command_response_preserve_error_codes(self):
        for status in (
            LiteTuneStatus.VERSION_UNSUPPORTED,
            LiteTuneStatus.BUSY,
            LiteTuneStatus.CRC_ERROR,
            LiteTuneStatus.CONFLICT,
        ):
            frame = decode_wire_frame(encode_frame(LiteTuneType.STATUS, int(status) + 1, bytes((status,))))
            self.assertEqual(parse_status(frame), status)

        response = decode_wire_frame(
            encode_frame(
                LiteTuneType.CMD_RESPONSE,
                8,
                (3).to_bytes(8, "little") + (0x100).to_bytes(2, "little") + bytes((LiteTuneStatus.DENIED,)) + b"no",
            )
        )
        parsed = parse_command_response(response)
        self.assertEqual(parsed.request_frame_id, 3)
        self.assertEqual(parsed.cmd_id, 0x100)
        self.assertEqual(parsed.status, LiteTuneStatus.DENIED)
        self.assertEqual(parsed.payload, b"no")

    def test_discover_builder_matches_mcu_payload_layout(self):
        frame = decode_wire_frame(
            build_discover_frame(
                1,
                host_max_decoded_frame=256,
                requested_features=0x0F,
                response_timeout_ms=100,
                host_name="host",
            )
        )
        self.assertEqual(frame.type, LiteTuneType.DISCOVER)
        self.assertEqual(frame.frame_id, 1)
        self.assertEqual(frame.payload[:3], bytes((0, 5, 0)))
        self.assertEqual(int.from_bytes(frame.payload[3:5], "little"), 256)
        self.assertEqual(int.from_bytes(frame.payload[5:9], "little"), 0x0F)
        self.assertEqual(int.from_bytes(frame.payload[9:11], "little"), 100)
        self.assertEqual(frame.payload[11:], b"\x04host")


if __name__ == "__main__":
    unittest.main()
