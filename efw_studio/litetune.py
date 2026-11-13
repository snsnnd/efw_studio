"""Bounded Host-side LiteTune framing and handshake helpers.

The MCU implementation lives in ``efw/include/efw/debug/litetune``.  This
module deliberately stays in the Host/Studio package: the ASCII target CLI
and this binary control plane are separate transports.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Optional


PROTO_VERSION = (0, 5, 0)
MAGIC = 0xA55A
RAW_FRAME_HEADER_SIZE = 11
RAW_FRAME_CRC_SIZE = 2
RAW_FRAME_MIN_SIZE = RAW_FRAME_HEADER_SIZE + RAW_FRAME_CRC_SIZE
DEFAULT_MAX_DECODED_FRAME = 256
MAX_U64 = (1 << 64) - 1


class LiteTuneType(IntEnum):
    INVALID = 0x00
    DISCOVER = 0x01
    REGISTER_BEGIN = 0x02
    REGISTER_LOG_LAYOUT = 0x03
    REGISTER_PARAM_DESC = 0x04
    REGISTER_CMD_DESC = 0x05
    REGISTER_END = 0x06
    STATUS = 0x07
    LOG_REPORT = 0x11
    LOG_TEXT = 0x12
    PARAM_SET = 0x21
    PARAM_GET = 0x22
    PARAM_REPORT = 0x23
    CMD_REQUEST = 0x31
    CMD_RESPONSE = 0x32


class LiteTuneStatus(IntEnum):
    OK = 0x00
    ACCEPTED = 0x01
    PARTIAL_OK = 0x02

    VERSION_UNSUPPORTED = 0x10
    UNKNOWN_TYPE = 0x11
    BAD_PAYLOAD = 0x13
    NOT_FOUND = 0x14
    TYPE_MISMATCH = 0x15
    RANGE_ERROR = 0x16
    BUSY = 0x18
    STORAGE_ERROR = 0x19
    DENIED = 0x1A
    EXEC_ERROR = 0x1B
    TOO_LARGE = 0x1C
    UNSUPPORTED = 0x1D
    TIMEOUT = 0x1E
    CONFLICT = 0x1F
    # Replay has no extra wire code; it is reported as a protocol conflict.
    REPLAY = CONFLICT
    NOT_READY = 0x20
    INVALID_STATE = 0x21
    FRAME_DECODE_ERROR = 0x22
    CRC_ERROR = 0x23
    RX_OVERFLOW = 0x24
    TX_DROP = 0x25

    UNKNOWN_ERROR = 0x7F


class LiteTuneProtocolError(ValueError):
    """A framing or protocol error carrying the MCU-compatible error code."""

    def __init__(self, status: LiteTuneStatus, message: str):
        self.status = status
        super().__init__(f"{status.name} (0x{int(status):02x}): {message}")


@dataclass(frozen=True)
class LiteTuneFrame:
    """A validated frame whose payload is independent of the receive buffer."""

    type: int
    frame_id: int
    payload: bytes


@dataclass(frozen=True)
class LiteTuneRegisterBegin:
    version: tuple[int, int, int]
    max_decoded_frame: int
    enabled_features: int
    log_layout_count: int
    param_count: int
    cmd_count: int
    device_name: str


@dataclass(frozen=True)
class LiteTuneCommandResponse:
    request_frame_id: int
    cmd_id: int
    status: LiteTuneStatus
    payload: bytes


@dataclass(frozen=True)
class LiteTuneParseBatch:
    frames: tuple[LiteTuneFrame, ...]
    errors: tuple[LiteTuneProtocolError, ...]


def _validate_frame_limit(max_decoded_frame: int) -> int:
    if not isinstance(max_decoded_frame, int) or isinstance(max_decoded_frame, bool):
        raise ValueError("max_decoded_frame must be an integer")
    if not RAW_FRAME_MIN_SIZE <= max_decoded_frame <= 0xFFFF:
        raise ValueError("max_decoded_frame must fit a valid LiteTune frame")
    return max_decoded_frame


def _as_bytes(value: object, label: str) -> bytes:
    try:
        return bytes(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise LiteTuneProtocolError(LiteTuneStatus.BAD_PAYLOAD, f"{label} is not bytes-like") from exc


def _version(value: tuple[int, int, int] | list[int]) -> tuple[int, int, int]:
    if len(value) != 3 or any(not isinstance(item, int) or isinstance(item, bool) or not 0 <= item <= 0xFF for item in value):
        raise ValueError("version must contain three u8 values")
    return (int(value[0]), int(value[1]), int(value[2]))


def _protocol_error(status: LiteTuneStatus, message: str) -> LiteTuneProtocolError:
    return LiteTuneProtocolError(status, message)


def _status_from_wire(value: int) -> LiteTuneStatus:
    try:
        return LiteTuneStatus(value)
    except ValueError as exc:
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, f"unknown status code 0x{value:02x}") from exc


def crc16_mcrf4xx(data: bytes) -> int:
    """Return the CRC used by ``lt_crc16_mcrf4xx`` in the MCU implementation."""

    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc & 0xFFFF


def _cobs_encoded_max_len(raw_len: int) -> int:
    # This is the encoded length without the zero delimiter.
    return raw_len + raw_len // 254 + 1


def _cobs_encode(raw: bytes) -> bytes:
    encoded = bytearray()
    code_index = 0
    encoded.append(0)
    code = 1

    for index, byte in enumerate(raw):
        if byte == 0:
            encoded[code_index] = code
            code_index = len(encoded)
            encoded.append(0)
            code = 1
            continue

        encoded.append(byte)
        code += 1
        if code == 0xFF:
            encoded[code_index] = code
            if index == len(raw) - 1:
                return bytes(encoded)
            code_index = len(encoded)
            encoded.append(0)
            code = 1

    encoded[code_index] = code
    return bytes(encoded)


def _cobs_decode(encoded: bytes, max_decoded_frame: int) -> bytes:
    if not encoded or 0 in encoded:
        raise _protocol_error(LiteTuneStatus.FRAME_DECODE_ERROR, "COBS frame is empty or contains a delimiter")

    decoded = bytearray()
    read_index = 0
    while read_index < len(encoded):
        code = encoded[read_index]
        if code == 0:
            raise _protocol_error(LiteTuneStatus.FRAME_DECODE_ERROR, "COBS code is zero")
        read_index += 1
        block_end = read_index + code - 1
        if block_end > len(encoded):
            raise _protocol_error(LiteTuneStatus.FRAME_DECODE_ERROR, "COBS block exceeds frame")
        block = encoded[read_index:block_end]
        if len(decoded) + len(block) > max_decoded_frame:
            raise _protocol_error(LiteTuneStatus.TOO_LARGE, "decoded frame exceeds configured bound")
        decoded.extend(block)
        read_index = block_end
        if code != 0xFF and read_index < len(encoded):
            if len(decoded) >= max_decoded_frame:
                raise _protocol_error(LiteTuneStatus.TOO_LARGE, "decoded frame exceeds configured bound")
            decoded.append(0)
    return bytes(decoded)


def _pack_str8(value: str, label: str) -> bytes:
    if not isinstance(value, str) or "\x00" in value:
        raise LiteTuneProtocolError(LiteTuneStatus.BAD_PAYLOAD, f"{label} must be a NUL-free string")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise LiteTuneProtocolError(LiteTuneStatus.BAD_PAYLOAD, f"{label} is not valid UTF-8") from exc
    if len(encoded) > 0xFF:
        raise LiteTuneProtocolError(LiteTuneStatus.TOO_LARGE, f"{label} exceeds 255 bytes")
    return bytes((len(encoded),)) + encoded


def _read_str8(payload: bytes, offset: int, label: str) -> tuple[str, int]:
    if offset >= len(payload):
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, f"{label} length is missing")
    length = payload[offset]
    start = offset + 1
    end = start + length
    if end > len(payload):
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, f"{label} exceeds payload")
    try:
        value = payload[start:end].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, f"{label} is not valid UTF-8") from exc
    return value, end


def encode_frame(
    frame_type: int | LiteTuneType,
    frame_id: int,
    payload: bytes = b"",
    *,
    max_decoded_frame: int = DEFAULT_MAX_DECODED_FRAME,
) -> bytes:
    """Build one COBS-delimited LiteTune frame."""

    max_decoded_frame = _validate_frame_limit(max_decoded_frame)
    if not isinstance(frame_type, int) or isinstance(frame_type, bool) or not 0 <= frame_type <= 0xFF:
        raise LiteTuneProtocolError(LiteTuneStatus.BAD_PAYLOAD, "frame type must fit u8")
    if not isinstance(frame_id, int) or isinstance(frame_id, bool) or not 1 <= frame_id <= MAX_U64:
        raise LiteTuneProtocolError(LiteTuneStatus.BAD_PAYLOAD, "frame_id must be a non-zero u64")
    payload_bytes = _as_bytes(payload, "payload")
    raw_without_crc = (
        MAGIC.to_bytes(2, "little")
        + bytes((frame_type,))
        + frame_id.to_bytes(8, "little")
        + payload_bytes
    )
    if len(raw_without_crc) + RAW_FRAME_CRC_SIZE > max_decoded_frame:
        raise LiteTuneProtocolError(LiteTuneStatus.TOO_LARGE, "payload exceeds configured frame bound")
    crc = crc16_mcrf4xx(raw_without_crc)
    raw = raw_without_crc + crc.to_bytes(2, "little")
    return _cobs_encode(raw) + b"\x00"


def _parse_raw_frame(raw: bytes, max_decoded_frame: int) -> LiteTuneFrame:
    if len(raw) > max_decoded_frame:
        raise _protocol_error(LiteTuneStatus.TOO_LARGE, "decoded frame exceeds configured bound")
    if len(raw) < RAW_FRAME_MIN_SIZE:
        raise _protocol_error(LiteTuneStatus.FRAME_DECODE_ERROR, "raw frame is shorter than its header and CRC")
    if int.from_bytes(raw[:2], "little") != MAGIC:
        raise _protocol_error(LiteTuneStatus.FRAME_DECODE_ERROR, "frame magic does not match")
    received_crc = int.from_bytes(raw[-RAW_FRAME_CRC_SIZE:], "little")
    calculated_crc = crc16_mcrf4xx(raw[:-RAW_FRAME_CRC_SIZE])
    if received_crc != calculated_crc:
        raise _protocol_error(LiteTuneStatus.CRC_ERROR, "frame CRC does not match")
    frame_id = int.from_bytes(raw[3:RAW_FRAME_HEADER_SIZE], "little")
    if frame_id == 0:
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, "frame_id zero is reserved")
    return LiteTuneFrame(raw[2], frame_id, bytes(raw[RAW_FRAME_HEADER_SIZE:-RAW_FRAME_CRC_SIZE]))


def _decode_encoded_frame(encoded: bytes, max_decoded_frame: int) -> LiteTuneFrame:
    if len(encoded) > _cobs_encoded_max_len(max_decoded_frame):
        raise _protocol_error(LiteTuneStatus.TOO_LARGE, "encoded frame exceeds configured bound")
    return _parse_raw_frame(_cobs_decode(encoded, max_decoded_frame), max_decoded_frame)


def decode_wire_frame(
    wire: bytes,
    *,
    max_decoded_frame: int = DEFAULT_MAX_DECODED_FRAME,
) -> LiteTuneFrame:
    """Decode exactly one COBS-delimited wire frame."""

    max_decoded_frame = _validate_frame_limit(max_decoded_frame)
    wire_bytes = _as_bytes(wire, "wire")
    if not wire_bytes or wire_bytes[-1] != 0 or 0 in wire_bytes[:-1]:
        raise _protocol_error(LiteTuneStatus.FRAME_DECODE_ERROR, "wire input must contain one trailing delimiter")
    return _decode_encoded_frame(wire_bytes[:-1], max_decoded_frame)


def build_discover_frame(
    frame_id: int,
    *,
    host_max_decoded_frame: int = DEFAULT_MAX_DECODED_FRAME,
    requested_features: int = 0,
    response_timeout_ms: int = 0,
    host_name: str = "efw-host",
    version: tuple[int, int, int] = PROTO_VERSION,
    max_decoded_frame: int = DEFAULT_MAX_DECODED_FRAME,
) -> bytes:
    """Build the Host discovery frame consumed by ``lt_init_handle_discover``."""

    version = _version(version)
    if not isinstance(host_max_decoded_frame, int) or not 0 <= host_max_decoded_frame <= 0xFFFF:
        raise LiteTuneProtocolError(LiteTuneStatus.BAD_PAYLOAD, "host_max_decoded_frame must fit u16")
    if host_max_decoded_frame < RAW_FRAME_MIN_SIZE:
        raise LiteTuneProtocolError(LiteTuneStatus.BAD_PAYLOAD, "host_max_decoded_frame is below frame minimum")
    if not isinstance(requested_features, int) or not 0 <= requested_features <= 0xFFFFFFFF:
        raise LiteTuneProtocolError(LiteTuneStatus.BAD_PAYLOAD, "requested_features must fit u32")
    if not isinstance(response_timeout_ms, int) or not 0 <= response_timeout_ms <= 0xFFFF:
        raise LiteTuneProtocolError(LiteTuneStatus.BAD_PAYLOAD, "response_timeout_ms must fit u16")
    payload = (
        bytes(version)
        + host_max_decoded_frame.to_bytes(2, "little")
        + requested_features.to_bytes(4, "little")
        + response_timeout_ms.to_bytes(2, "little")
        + _pack_str8(host_name, "host_name")
    )
    return encode_frame(frame_type=LiteTuneType.DISCOVER, frame_id=frame_id, payload=payload, max_decoded_frame=max_decoded_frame)


def parse_register_begin(
    frame: LiteTuneFrame,
    *,
    expected_version: Optional[tuple[int, int, int]] = PROTO_VERSION,
) -> LiteTuneRegisterBegin:
    """Validate and decode the MCU registration/version announcement."""

    if not isinstance(frame, LiteTuneFrame) or frame.type != LiteTuneType.REGISTER_BEGIN:
        raise _protocol_error(LiteTuneStatus.TYPE_MISMATCH, "frame is not REGISTER_BEGIN")
    payload = frame.payload
    if len(payload) < 15:
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, "REGISTER_BEGIN payload is truncated")
    version = (payload[0], payload[1], payload[2])
    max_decoded_frame = int.from_bytes(payload[3:5], "little")
    enabled_features = int.from_bytes(payload[5:9], "little")
    log_layout_count = payload[9]
    param_count = int.from_bytes(payload[10:12], "little")
    cmd_count = int.from_bytes(payload[12:14], "little")
    device_name, offset = _read_str8(payload, 14, "device_name")
    if offset != len(payload):
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, "REGISTER_BEGIN has trailing bytes")
    if expected_version is not None and version != _version(expected_version):
        raise _protocol_error(LiteTuneStatus.VERSION_UNSUPPORTED, f"unsupported protocol version {version!r}")
    if max_decoded_frame < RAW_FRAME_MIN_SIZE:
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, "MCU frame limit is below frame minimum")
    return LiteTuneRegisterBegin(
        version,
        max_decoded_frame,
        enabled_features,
        log_layout_count,
        param_count,
        cmd_count,
        device_name,
    )


def parse_status(frame: LiteTuneFrame) -> LiteTuneStatus:
    """Decode a STATUS frame, preserving MCU error codes verbatim."""

    if not isinstance(frame, LiteTuneFrame) or frame.type != LiteTuneType.STATUS:
        raise _protocol_error(LiteTuneStatus.TYPE_MISMATCH, "frame is not STATUS")
    if len(frame.payload) != 1:
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, "STATUS payload must contain one byte")
    return _status_from_wire(frame.payload[0])


def parse_command_response(frame: LiteTuneFrame) -> LiteTuneCommandResponse:
    """Decode a CMD_RESPONSE and expose its embedded status code."""

    if not isinstance(frame, LiteTuneFrame) or frame.type != LiteTuneType.CMD_RESPONSE:
        raise _protocol_error(LiteTuneStatus.TYPE_MISMATCH, "frame is not CMD_RESPONSE")
    if len(frame.payload) < 11:
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, "CMD_RESPONSE payload is truncated")
    request_frame_id = int.from_bytes(frame.payload[:8], "little")
    if request_frame_id == 0:
        raise _protocol_error(LiteTuneStatus.BAD_PAYLOAD, "request_frame_id zero is reserved")
    cmd_id = int.from_bytes(frame.payload[8:10], "little")
    status = _status_from_wire(frame.payload[10])
    return LiteTuneCommandResponse(request_frame_id, cmd_id, status, frame.payload[11:])


class LiteTuneStreamParser:
    """Incrementally parse a bounded COBS-delimited Host receive stream.

    A malformed or replayed frame is reported in the returned batch and does
    not prevent a later delimiter-terminated frame from being parsed.
    """

    def __init__(
        self,
        *,
        max_decoded_frame: int = DEFAULT_MAX_DECODED_FRAME,
        expected_version: Optional[tuple[int, int, int]] = PROTO_VERSION,
        reject_replay: bool = True,
    ) -> None:
        self.max_decoded_frame = _validate_frame_limit(max_decoded_frame)
        self.expected_version = None if expected_version is None else _version(expected_version)
        self.reject_replay = reject_replay
        self._encoded = bytearray()
        self._drop_until_delimiter = False
        self._last_frame_id: Optional[int] = None

    @property
    def last_frame_id(self) -> Optional[int]:
        return self._last_frame_id

    def reset(self) -> None:
        self._encoded.clear()
        self._drop_until_delimiter = False
        self._last_frame_id = None

    def _validate_semantics(self, frame: LiteTuneFrame) -> None:
        if frame.type == LiteTuneType.REGISTER_BEGIN:
            parse_register_begin(frame, expected_version=self.expected_version)
        elif frame.type == LiteTuneType.STATUS:
            parse_status(frame)
        elif frame.type == LiteTuneType.CMD_RESPONSE:
            parse_command_response(frame)

    def feed(self, data: bytes | bytearray | memoryview) -> LiteTuneParseBatch:
        try:
            incoming = memoryview(data).cast("B")
        except (TypeError, ValueError) as exc:
            raise LiteTuneProtocolError(LiteTuneStatus.BAD_PAYLOAD, "stream input is not bytes-like") from exc

        frames: list[LiteTuneFrame] = []
        errors: list[LiteTuneProtocolError] = []
        encoded_limit = _cobs_encoded_max_len(self.max_decoded_frame)

        for byte in incoming:
            if byte == 0:
                if self._drop_until_delimiter:
                    self._drop_until_delimiter = False
                    self._encoded.clear()
                    continue
                if not self._encoded:
                    errors.append(_protocol_error(LiteTuneStatus.FRAME_DECODE_ERROR, "empty frame delimiter"))
                    continue
                encoded = bytes(self._encoded)
                self._encoded.clear()
                try:
                    frame = _decode_encoded_frame(encoded, self.max_decoded_frame)
                    self._validate_semantics(frame)
                    if (
                        self.reject_replay
                        and self._last_frame_id is not None
                        and frame.frame_id <= self._last_frame_id
                    ):
                        raise _protocol_error(
                            LiteTuneStatus.CONFLICT,
                            f"frame_id {frame.frame_id} is not newer than {self._last_frame_id}",
                        )
                except LiteTuneProtocolError as exc:
                    errors.append(exc)
                else:
                    self._last_frame_id = frame.frame_id
                    frames.append(frame)
                continue

            if self._drop_until_delimiter:
                continue
            if len(self._encoded) >= encoded_limit:
                self._encoded.clear()
                self._drop_until_delimiter = True
                errors.append(_protocol_error(LiteTuneStatus.TOO_LARGE, "encoded frame exceeds configured bound"))
                continue
            self._encoded.append(byte)

        return LiteTuneParseBatch(tuple(frames), tuple(errors))


__all__ = [
    "DEFAULT_MAX_DECODED_FRAME",
    "LiteTuneCommandResponse",
    "LiteTuneFrame",
    "LiteTuneParseBatch",
    "LiteTuneProtocolError",
    "LiteTuneRegisterBegin",
    "LiteTuneStatus",
    "LiteTuneStreamParser",
    "LiteTuneType",
    "MAGIC",
    "PROTO_VERSION",
    "RAW_FRAME_CRC_SIZE",
    "RAW_FRAME_HEADER_SIZE",
    "RAW_FRAME_MIN_SIZE",
    "build_discover_frame",
    "crc16_mcrf4xx",
    "decode_wire_frame",
    "encode_frame",
    "parse_command_response",
    "parse_register_begin",
    "parse_status",
]
