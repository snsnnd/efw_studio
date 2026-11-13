# LiteTune Host framing

`efw_studio.litetune` is the Host/Studio-side parser for the existing MCU
LiteTune wire format. It is intentionally not part of the G431 target image
and is not used by the ASCII CLI.

## Wire contract

- Each frame is COBS encoded and terminated by `0x00`.
- The decoded bytes are little-endian `magic (u16)`, `type (u8)`,
  `frame_id (u64)`, payload, and CRC-16/MCRF4XX (u16).
- `frame_id == 0` is reserved. The streaming parser rejects duplicate and
  out-of-order IDs as `CONFLICT` (`REPLAY` is an alias for that wire code).
- Protocol version is negotiated in `REGISTER_BEGIN`; the current exact
  version is `0.5.0`.
- `STATUS` and `CMD_RESPONSE` preserve the MCU `lt_status_t` error code.

The streaming parser accepts fragmented/coalesced input, keeps only one
bounded in-progress frame, reports malformed frames, and resynchronizes at the
next delimiter. It does not issue commands or connect the binary protocol to
the target CLI.
