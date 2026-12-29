"""What request bodies weigh and cost compressed, each by itself, as each is a request of its own.

It runs on bodies the relay kept, after the runner has stopped, so it touches no trial. The C libraries are called
directly: starting a command would cost more than most bodies do."""
import ctypes
import ctypes.util
import time
import zlib

METHODS = ("zstd -1", "zstd -3", "gzip -6", "brotli -5")
REPEATS = 5


def library(name):
    path = ctypes.util.find_library(name)
    assert path, f"lib{name} is needed to say what compression would save"
    return ctypes.CDLL(path)


def methods():
    """{name: (compress, decompress)}, where decompress is also given the size it must come to."""
    size, data = ctypes.c_size_t, ctypes.c_char_p
    zstd, encoder, decoder = library("zstd"), library("brotlienc"), library("brotlidec")
    zstd.ZSTD_compressBound.argtypes, zstd.ZSTD_compressBound.restype = [size], size
    zstd.ZSTD_compress.argtypes, zstd.ZSTD_compress.restype = [data, size, data, size, ctypes.c_int], size
    zstd.ZSTD_decompress.argtypes, zstd.ZSTD_decompress.restype = [data, size, data, size], size
    encoder.BrotliEncoderMaxCompressedSize.argtypes, encoder.BrotliEncoderMaxCompressedSize.restype = [size], size
    encoder.BrotliEncoderCompress.argtypes = [ctypes.c_int] * 3 + [size, data, ctypes.POINTER(size), data]
    decoder.BrotliDecoderDecompress.argtypes = [size, data, ctypes.POINTER(size), data]

    def zstd_at(level):
        def compress(body):
            room = ctypes.create_string_buffer(zstd.ZSTD_compressBound(len(body)))
            used = zstd.ZSTD_compress(room, len(room), body, len(body), level)
            return ctypes.string_at(room, min(used, len(room)))
        return compress

    def zstd_back(small, whole):
        room = ctypes.create_string_buffer(whole)
        used = zstd.ZSTD_decompress(room, whole, small, len(small))
        return ctypes.string_at(room, min(used, whole))

    def brotli(body):
        room = ctypes.create_string_buffer(encoder.BrotliEncoderMaxCompressedSize(len(body)) or len(body) + 1024)
        used = size(len(room))
        # Quality 5, the largest ordinary window, no hint of what the bytes are.
        assert encoder.BrotliEncoderCompress(5, 22, 0, len(body), body, ctypes.byref(used), room), "brotli failed"
        return ctypes.string_at(room, used.value)

    def brotli_back(small, whole):
        room, used = ctypes.create_string_buffer(whole), size(whole)
        assert decoder.BrotliDecoderDecompress(len(small), small, ctypes.byref(used), room) == 1, "brotli failed"
        return ctypes.string_at(room, used.value)

    def gzip(body):
        work = zlib.compressobj(6, zlib.DEFLATED, 31)
        return work.compress(body) + work.flush()

    return {"zstd -1": (zstd_at(1), zstd_back), "zstd -3": (zstd_at(3), zstd_back),
            "gzip -6": (gzip, lambda small, whole: zlib.decompress(small, 31, whole)), "brotli -5": (brotli, brotli_back)}


def timed(work, *given):
    """(result, microseconds of processor time for one of a few repeats)."""
    begin = time.thread_time_ns()
    for _ in range(REPEATS):
        result = work(*given)
    return result, (time.thread_time_ns() - begin) / 1000 / REPEATS


def sizes(bodies, using):
    """{kind: a row for each body}: its size, then for each of METHODS the size, and the time to compress and restore."""
    found = {}
    for kind, body in bodies:
        row = [len(body)]
        for name in METHODS:
            compress, restore = using[name]
            small, there = timed(compress, body)
            again, back = timed(restore, small, len(body))
            assert again == body, f"{name} did not give the body back"
            row += [len(small), round(there, 1), round(back, 1)]
        found.setdefault(kind, []).append(row)
    return found


if __name__ == "__main__":
    # The plan job runs this, so that a missing library ends the run before it has cost anything.
    sample = [("words", b"Count the anvils of Acme. " * 99), ("little", b"{}"), ("bytes", bytes(range(256)) * 9)]
    print(sizes(sample, methods()))
