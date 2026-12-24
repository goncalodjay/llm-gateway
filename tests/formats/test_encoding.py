import gzip
import random
import zlib
from compression import zstd

import pytest

from llm_gateway.formats.encoding import decompress


@pytest.mark.parametrize(
    ("encoding", "compress"),
    [("gzip", gzip.compress), ("deflate", zlib.compress), ("zstd", zstd.compress)],
)
def test_an_interrupted_compressed_answer_keeps_what_arrived(encoding, compress):
    original = random.Random(1).randbytes(600_000)
    compressed = compress(original)
    assert decompress(compressed, encoding) == original
    partial = decompress(compressed[: len(compressed) // 2], encoding)
    assert len(partial) > 100_000
    assert original.startswith(partial)
