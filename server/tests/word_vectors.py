"""A stand-in embedding model: texts with the same words get near vectors."""

import re
from zlib import crc32

SIZE = 64


def word_vector(text: str, size: int = SIZE) -> list[float]:
    vector = [0.0] * size
    for word in re.findall(r"\w+", text.casefold()):
        vector[crc32(word.encode()) % size] += 1.0
    vector[0] += 0.01  # cosine distance needs a vector that is not zero
    return vector
