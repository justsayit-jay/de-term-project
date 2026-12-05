"""Embed each program item's title and abstract, for the similar-abstracts option of the co-author network page.

    python scripts/build_abstract_embeddings.py

Run it once after the program is loaded and again whenever the program data changes; the page says so
when its copy is out of date. The result is .local/abstract-embeddings.npz (that folder is not committed).
The script needs torch and transformers on top of requirements-dashboard.txt (run with torch 2.12.0 and
transformers 5.15.1); the dashboard itself needs neither and only reads the result. The database is
chosen as for the other commands: DATABASE_URL, the PG* variables, or .local/database-url.

The model, chunking and pooling are those of the October prototype (recommend_similar.py): the pinned
public MiniLM model, every token of a long abstract included, cosine similarity as the score.
"""

import html
import os
from pathlib import Path
import re
import sys

import numpy as np
import psycopg

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.informs_program.__main__ import database_url  # noqa: E402

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
MAX_TOKENS = 256
CACHE = ROOT / ".local/abstract-embeddings.npz"

# Items that took place and have an abstract of their own: no panel roles, placeholders or repeated titles.
CORPUS = """\
SELECT v.presentation_id, v.title, v.abstract
FROM informs.presentation_with_mirasmart v
JOIN informs.presentation p ON p.id = v.presentation_id
WHERE p.kind NOT IN ('panel_role', 'discussant')
  AND v.program_status NOT IN ('no_show', 'cancelled')
  AND btrim(coalesce(v.abstract, '')) <> ''
  AND lower(btrim(v.abstract)) <> lower(btrim(v.title))
  AND lower(btrim(v.abstract, ' .:;!?')) NOT IN ('tbd', 'tba', 'abstract', 'will update', 'coming soon',
                                                'to be informed', 'to be announced', 'to be determined')
ORDER BY v.presentation_id"""

# The page compares this with the value stored beside the vectors, so stale vectors are never used.
FINGERPRINT = f"""\
SELECT md5(string_agg(md5(presentation_id || title || abstract), '' ORDER BY presentation_id))
FROM ({CORPUS}) AS corpus"""


def clean_text(value):
    """Drop formatting tags pasted into some abstracts. A general HTML parser would also erase LaTeX such as <C,X>."""
    text = html.unescape(value)
    text = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>", "", text)
    text = re.sub(r"(?i)</?(?:p|br|div|li|ul|ol|h[1-6]|table|tr|td|blockquote|form|article)(?=[\s/>])[^<>]*>", " ", text)
    text = re.sub(r"(?i)</?(?:span|em|strong|b|i|u|sub|sup|a|font)(?=[\s/>])[^<>]*>", "", text)
    return " ".join(text.split())


def pretrained(loader, **options):
    """Prefer the copy already on this machine; download the pinned revision only when it is missing."""
    try:
        return loader.from_pretrained(MODEL, revision=REVISION, local_files_only=True, **options)
    except OSError:
        return loader.from_pretrained(MODEL, revision=REVISION, **options)


def embed(texts):
    """One unit vector per text: the token-weighted mean of its chunks, so a long abstract is never cut short."""
    import torch
    from transformers import AutoModel, AutoTokenizer

    tokenizer = pretrained(AutoTokenizer)
    model = pretrained(AutoModel, use_safetensors=True).eval()
    chunks, owners = [], []
    for index, text in enumerate(texts):
        ids = tokenizer(text, add_special_tokens=False, truncation=False, verbose=False)["input_ids"]
        for start in range(0, len(ids), MAX_TOKENS - 2):
            part = [tokenizer.cls_token_id, *ids[start:start + MAX_TOKENS - 2], tokenizer.sep_token_id]
            chunks.append({"input_ids": part, "attention_mask": [1] * len(part), "token_type_ids": [0] * len(part)})
            owners.append(index)
    sums = np.zeros((len(texts), model.config.hidden_size))
    for start in range(0, len(chunks), 32):
        batch = tokenizer.pad(chunks[start:start + 32], padding=True, return_tensors="pt")
        with torch.inference_mode():
            output = model(**batch).last_hidden_state
            mask = batch["attention_mask"].unsqueeze(-1).to(output.dtype)
            pooled = ((output * mask).sum(dim=1) / mask.sum(dim=1)).numpy()
        for offset, vector in enumerate(pooled):
            sums[owners[start + offset]] += vector * (len(chunks[start + offset]["input_ids"]) - 2)
        if start % 800 == 0:
            print(f"embedded {start:,} of {len(chunks):,} chunks", flush=True)
    return (sums / np.linalg.norm(sums, axis=1, keepdims=True)).astype(np.float32)


def main():
    with psycopg.connect(database_url(), connect_timeout=5, options="-c default_transaction_read_only=on") as conn:
        # One snapshot for both statements, so the fingerprint describes exactly the rows embedded.
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        fingerprint = conn.execute(FINGERPRINT).fetchone()[0]
        corpus = conn.execute(CORPUS).fetchall()
    vectors = embed([clean_text(title) + "\n" + clean_text(abstract) for _, title, abstract in corpus])
    CACHE.parent.mkdir(exist_ok=True)
    unfinished = CACHE.with_name("unfinished-" + CACHE.name)
    np.savez_compressed(unfinished, presentation_ids=np.array([row[0] for row in corpus], dtype=np.int64),
                        embeddings=vectors, fingerprint=np.array(fingerprint))
    os.replace(unfinished, CACHE)
    print(f"{len(corpus):,} items embedded into {CACHE.relative_to(ROOT).as_posix()}")


if __name__ == "__main__":
    main()
