import zlib
from compression import zstd

READABLE_ENCODINGS = ("gzip", "deflate", "zstd")


class UnreadableBody(Exception):
    pass


def decompress(body: bytes, content_encoding: str) -> bytes:
    encodings = [name.strip().lower() for name in content_encoding.split(",")]
    for encoding in reversed(encodings):
        if encoding in ("", "identity") or not body:
            continue
        try:
            body = _decompress_one(body, encoding)
        except (zlib.error, zstd.ZstdError) as error:
            raise UnreadableBody(encoding) from error
    return body


def _decompress_one(body: bytes, encoding: str) -> bytes:
    if encoding in ("gzip", "x-gzip"):
        return _decompress_members(body, lambda: zlib.decompressobj(wbits=31))
    if encoding == "zstd":
        return _decompress_members(body, zstd.ZstdDecompressor)
    if encoding == "deflate":
        try:
            return zlib.decompressobj().decompress(body)
        except zlib.error:
            return zlib.decompressobj(wbits=-15).decompress(body)
    raise UnreadableBody(encoding)


def _decompress_members(body, new_decompressor) -> bytes:
    output = bytearray()
    while body:
        decompressor = new_decompressor()
        output += decompressor.decompress(body)
        body = decompressor.unused_data
    return bytes(output)
