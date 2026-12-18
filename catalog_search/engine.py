"""Unicode terms, inverted postings, BM25 scoring, bounded top-k selection."""

import re
import unicodedata
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from heapq import nsmallest
from math import log1p

DOC_MAX = 200_000
QUERY_MAX = 256
TOKEN_LIMIT = 16
TOP_MAX = 50
TERMS = re.compile(r"[^\W_]+", re.UNICODE)
KEY = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")


def tokenize(value):
    return TERMS.findall(unicodedata.normalize("NFKC", value.casefold()))


def category_key(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("Category must be text of at most 64 characters.")
    return unicodedata.normalize("NFKC", value.strip().casefold())


def query_terms(query, k):
    if not isinstance(query, str) or len(query) > QUERY_MAX:
        raise ValueError(f"Query must be text of at most {QUERY_MAX} characters.")
    if type(k) is not int or not 1 <= k <= TOP_MAX:
        raise ValueError(f"Top K must be between 1 and {TOP_MAX}.")
    terms = tuple(dict.fromkeys(tokenize(query)))
    if len(terms) > TOKEN_LIMIT:
        raise ValueError(f"Use at most {TOKEN_LIMIT} unique query terms.")
    return terms


@dataclass(frozen=True, slots=True)
class Product:
    id: str
    title: str
    category: str
    description: str = ""

    @classmethod
    def from_row(cls, data):
        if not isinstance(data, dict) or set(data) - {"id", "title", "category", "description"}:
            raise ValueError("Product must use id, title, category and optional description.")
        caps = {"id": 64, "title": 160, "category": 64, "description": 600}
        fields = {}
        for field, limit in caps.items():
            raw = data.get(field, "")
            if not isinstance(raw, str) or len(raw) > limit:
                raise ValueError(f"{field} must be text no longer than {limit} characters.")
            fields[field] = raw.strip()
        if not KEY.fullmatch(fields["id"]) or not fields["title"] or not fields["category"]:
            raise ValueError("A valid product ID, title and category are required.")
        return cls(**fields)

    def row(self):
        return dict(id=self.id, title=self.title, category=self.category, description=self.description)

    def tokens(self):
        return tokenize(self.title + " " + self.category + " " + self.description)


def weight(total, frequency):
    return log1p((total - frequency + 0.5) / (frequency + 0.5))


def score(tf, length, avg, idf):
    k1, b = 1.2, 0.75
    return idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * length / avg))


class Index:
    """Never mutated after construction; readers pin one complete generation."""

    def __init__(self, docs, lengths, postings):
        self.docs = docs
        self.lengths = lengths
        self.postings = postings
        self.avg = sum(lengths.values()) / len(docs) if docs else 1.0
        self.avg = self.avg or 1.0
        self.lexicon = tuple(sorted(postings))
        doc_categories = {doc: category_key(p.category) for doc, p in docs.items()}
        self.category_counts = Counter(doc_categories.values())
        self.category_postings = defaultdict(lambda: defaultdict(list))
        for term, entries in postings.items():
            for pair in entries:
                self.category_postings[doc_categories[pair[0]]][term].append(pair)

    @classmethod
    def build(cls, products):
        docs, lengths, postings = {}, {}, defaultdict(list)
        for p in products:
            if p.id in docs:
                raise ValueError(f"Duplicate product ID: {p.id}.")
            if len(docs) >= DOC_MAX:
                raise ValueError(f"Maximum catalog size is {DOC_MAX:,} products.")
            terms = Counter(p.tokens())
            docs[p.id] = p
            lengths[p.id] = sum(terms.values())
            for token, freq in terms.items():
                postings[token].append((p.id, freq))
        return cls(docs, lengths, dict(postings))

    def suggest(self, prefix, k=8):
        if not isinstance(prefix, str) or len(prefix) > 64 or type(k) is not int or not 1 <= k <= 20:
            raise ValueError("Use a prefix of at most 64 characters and a limit of 1 to 20.")
        terms = tokenize(prefix)
        if len(terms) != 1 or len(terms[0]) < 2:
            return []
        first = bisect_left(self.lexicon, terms[0])
        suggestions = []
        for i in range(first, min(first + k, len(self.lexicon))):
            word = self.lexicon[i]
            if not word.startswith(terms[0]):
                break
            suggestions.append({"term": word, "documents": len(self.postings[word])})
        return suggestions

    def search(self, query, k=10, *, category="", explain=False):
        terms = query_terms(query, k)
        category = category_key(category)
        view = self.category_postings.get(category, {}) if category else self.postings
        scores = defaultdict(float)
        idfs = {}
        scanned = 0
        for t in terms:
            postings = view.get(t, ())
            scanned += len(postings)
            # Scores remain comparable to the unfiltered result; only candidates change.
            idf = idfs[t] = weight(len(self.docs), len(self.postings.get(t, ())))
            for doc, tf in postings:
                scores[doc] += score(tf, self.lengths[doc], self.avg, idf)
        top = nsmallest(k, scores, key=lambda d: (-scores[d], d))
        hits = []
        for doc in top:
            product = self.docs[doc]
            hit = dict(**product.row(), score=round(scores[doc], 9))
            if explain:
                frequencies = Counter(product.tokens())
                hit["explanation"] = [
                    {
                        "term": t,
                        "term_frequency": frequencies[t],
                        "document_frequency": len(self.postings[t]),
                        "idf": round(idfs[t], 9),
                        "contribution": round(
                            score(frequencies[t], self.lengths[doc], self.avg, idfs[t]), 9
                        ),
                    }
                    for t in terms
                    if frequencies[t]
                ]
            hits.append(hit)
        return {
            "hits": hits,
            "candidates": len(scores),
            "postings_visited": scanned,
            "category": category,
        }

    def wire(self):
        return {
            "schema": 1,
            "docs": [p.row() for p in self.docs.values()],
            "lengths": self.lengths,
            "postings": self.postings,
        }

    @classmethod
    def from_wire(cls, wire):
        if wire["schema"] != 1 or not isinstance(wire["docs"], list) or len(wire["docs"]) > DOC_MAX:
            raise ValueError("Unsupported snapshot schema.")
        docs = {}
        for row in wire["docs"]:
            p = Product.from_row(row)
            if p.id in docs:
                raise ValueError("Duplicate document in snapshot.")
            docs[p.id] = p
        lengths = wire["lengths"]
        postings = wire["postings"]
        if set(docs) != set(lengths) or any(type(v) is not int or v < 0 for v in lengths.values()):
            raise ValueError("Invalid document lengths.")
        if not isinstance(postings, dict):
            raise ValueError("Invalid postings.")
        return cls(docs, lengths, postings)


class Scan:
    """Linear baseline over pretokenized docs; no query-to-document lookup cache."""

    def __init__(self, products):
        self.rows = {}
        self.categories = {}
        for p in products:
            self.rows[p.id] = Counter(p.tokens())
            self.categories[p.id] = category_key(p.category)
        self.lengths = {i: sum(row.values()) for i, row in self.rows.items()}
        self.avg = (sum(self.lengths.values()) / len(self.rows) if self.rows else 1.0) or 1.0
        self.df = Counter(t for row in self.rows.values() for t in row)

    def search(self, query, k=10, *, category=""):
        terms = query_terms(query, k)
        category = category_key(category)
        idf = {t: weight(len(self.rows), self.df[t]) for t in terms}
        matched = []
        for doc, row in self.rows.items():
            if category and self.categories[doc] != category:
                continue
            rank = 0.0
            for t in terms:
                if row[t]:
                    rank += score(row[t], self.lengths[doc], self.avg, idf[t])
            if rank:
                matched.append((-rank, doc))
        return [(doc, round(-rank, 9)) for rank, doc in nsmallest(k, matched)]
