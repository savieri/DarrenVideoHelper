"""Conservative MPEG-TS continuity-header repair. No packets are discarded.

This does not prove a source complete: the caller must additionally require a
gap-free media timeline, strict full decode, and input/output payload conservation.
Only CC changes at a new PES boundary qualify; errors within PES remain failures.
"""
import hashlib
import os
from pathlib import Path
import uuid


class TransportRepairError(RuntimeError):
    pass


def normalize_ts(source, target):
    source, target = Path(source), Path(target)
    if source.is_symlink() or not source.is_file() or target.exists() or target.is_symlink():
        raise TransportRepairError("Unsafe transport repair source/target; original preserved")
    before = source.stat()
    if before.st_size == 0 or before.st_size % 188:
        raise TransportRepairError("Recovery requires complete 188-byte TS packets")
    temporary = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
    original_last, normalized_last = {}, {}
    resets, packets, changed = [], 0, 0
    source_hash, output_hash, invariant_hash = hashlib.sha256(), hashlib.sha256(), hashlib.sha256()
    try:
        with source.open("rb") as src, temporary.open("xb") as dst:
            while True:
                raw = src.read(188 * 8192)
                if not raw:
                    break
                source_hash.update(raw)
                block = bytearray(raw)
                invariant = bytearray(raw)
                for offset in range(0, len(block), 188):
                    absolute = packets * 188
                    packets += 1
                    if block[offset] != 0x47:
                        raise TransportRepairError(f"TS synchronization lost at byte {absolute}")
                    if block[offset + 1] & 0x80:
                        raise TransportRepairError(f"Transport error indicator at byte {absolute}")
                    if block[offset + 3] & 0xC0:
                        raise TransportRepairError("Scrambled TS is not eligible for local recovery")
                    pid = ((block[offset + 1] & 31) << 8) | block[offset + 2]
                    afc = (block[offset + 3] >> 4) & 3
                    if not afc:
                        raise TransportRepairError("Reserved TS adaptation control")
                    payload_start, discontinuity = 4, False
                    if afc & 2:
                        length = block[offset + 4]
                        if length > 183 or (afc == 3 and length > 182):
                            raise TransportRepairError("Invalid TS adaptation field length")
                        discontinuity = bool(length and block[offset + 5] & 0x80)
                        payload_start += length + 1
                    cc = block[offset + 3] & 15
                    has_payload = bool(afc & 1)
                    previous = original_last.get(pid)
                    if pid != 8191 and previous is not None and not discontinuity:
                        expected = (previous[0] + int(has_payload)) & 15
                        if cc != expected:
                            # A repeated CC must never turn a duplicate packet
                            # into additional PES bytes after normalization.
                            if raw[offset:offset + 188] == previous[1]:
                                raise TransportRepairError("Duplicate transport packet cannot be renumbered")
                            pes_start = (has_payload and bool(block[offset + 1] & 0x40)
                                         and block[offset + payload_start:offset + payload_start + 3] == b"\x00\x00\x01")
                            if not pes_start:
                                raise TransportRepairError(f"Continuity error within PES at byte {absolute}; possible lost payload")
                            if len(resets) >= 4096:
                                raise TransportRepairError("Too many continuity errors for conservative recovery")
                            resets.append({"offset": absolute, "pid": pid, "expected": expected, "actual": cc})
                    original_last[pid] = (cc, raw[offset:offset + 188])
                    if pid == 8191 or pid not in normalized_last or discontinuity:
                        corrected = cc
                    else:
                        corrected = (normalized_last[pid] + int(has_payload)) & 15
                    normalized_last[pid] = corrected
                    if cc != corrected:
                        block[offset + 3] = (block[offset + 3] & 0xF0) | corrected
                        changed += 1
                    # Hash every byte including TS metadata, with only the CC
                    # nibble masked. Construction changes no other source byte.
                    invariant[offset + 3] &= 0xF0
                output_hash.update(block)
                invariant_hash.update(invariant)
                dst.write(block)
            dst.flush()
            os.fsync(dst.fileno())
        after = source.stat()
        if (before.st_size, before.st_ino, before.st_mtime_ns) != (after.st_size, after.st_ino, after.st_mtime_ns):
            raise TransportRepairError("Source changed during transport recovery")
        if not resets:
            raise TransportRepairError("No eligible PES-boundary continuity anomaly")
        if temporary.stat().st_size != before.st_size:
            raise TransportRepairError("Transport recovery changed input length")
        temporary.chmod(0o600)
        # No-overwrite publication of our private normalized copy.
        os.link(temporary, target)
        return {"schema": 1, "sourceSha256": source_hash.hexdigest(), "normalizedSha256": output_hash.hexdigest(),
                "contentExceptCcSha256": invariant_hash.hexdigest(), "inputBytes": before.st_size,
                "outputBytes": before.st_size, "packets": packets, "changedHeaders": changed,
                "boundaryAnomalies": resets, "payloadBytesUnchanged": True, "packetsDiscarded": 0,
                "normalizedPath": str(target)}
    finally:
        temporary.unlink(missing_ok=True)
