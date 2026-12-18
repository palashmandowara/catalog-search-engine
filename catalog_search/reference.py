"""Independent linear BM25 oracle; uses raw product fields and no engine code."""

import math
import unicodedata
from collections import Counter
from collections.abc import Mapping
from heapq import nsmallest


def _tokens(text):
    """Independent character walker; equivalent Unicode word boundaries."""
    result, word = [], []
    for char in unicodedata.normalize("NFKC", str(text).casefold()):
        if char.isalnum():
            word.append(char)
        elif word:
            result.append("".join(word))
            word.clear()
    if word:
        result.append("".join(word))
    return result


def _category(text):
    return unicodedata.normalize("NFKC", text.strip().casefold())


class Scan:
    """Pretokenize raw catalog once, then scan every eligible row for each query."""

    def __init__(self, products):
        self.rows = {}
        self.categories = {}
        self.df = Counter()
        self.lengths = {}
        for obj in products:
            row = obj if isinstance(obj, Mapping) else obj.row()
            document = row["id"]
            text = " ".join([row["title"], row["category"], row.get("description", "")])
            frequencies = Counter(_tokens(text))
            self.rows[document] = frequencies
            self.categories[document] = _category(row["category"])
            self.lengths[document] = sum(frequencies.values())
            self.df.update(frequencies.keys())
        self.avg = (sum(self.lengths.values()) / len(self.rows) if self.rows else 1.0) or 1.0

    def search(self, query, k=10, *, category=""):
        if not isinstance(query, str) or len(query) > 256:
            raise ValueError("Invalid reference query length.")
        if type(k) is not int or not 1 <= k <= 50:
            raise ValueError("Invalid reference result limit.")
        if not isinstance(category, str) or len(category) > 64:
            raise ValueError("Invalid reference category.")
        words = tuple(dict.fromkeys(_tokens(query)))
        if len(words) > 16:
            raise ValueError("Too many reference query words.")
        category = _category(category)
        total = len(self.rows)
        idfs = {
            word: math.log1p((total - self.df[word] + 0.5) / (self.df[word] + 0.5)) for word in words
        }
        candidates = []
        for document, frequencies in self.rows.items():
            if category and self.categories[document] != category:
                continue
            normalizer = 1.2 * (0.25 + 0.75 * self.lengths[document] / self.avg)
            rank = 0.0
            for word in words:
                frequency = frequencies.get(word, 0)
                if frequency != 0:
                    rank += (idfs[word] * (frequency * 2.2)) / (frequency + normalizer)
            if rank:
                candidates.append((-rank, document))
        return [(document, round(-rank, 9)) for rank, document in nsmallest(k, candidates)]
