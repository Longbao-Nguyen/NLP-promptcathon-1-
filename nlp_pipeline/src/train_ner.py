#!/usr/bin/env python3
"""
Huấn luyện & so sánh mô hình NER bằng CRF (sklearn-crfsuite):
- Phiên bản 1: Không dùng POS tag -> models/crf_no_pos.pkl
- Phiên bản 2: Có dùng POS tag (underthesea) -> models/crf_with_pos.pkl
Đánh giá Entity-level F1 trên tập val.json bằng seqeval.
"""

import json
import re
from pathlib import Path

import joblib
import sklearn_crfsuite
from seqeval.metrics import classification_report as seqeval_report
from seqeval.metrics import f1_score as seqeval_f1

from preprocess import normalize_unicode, pos_tag_with_spans

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
TRAIN_PATH = ROOT_DIR / "data" / "processed" / "train.json"
VAL_PATH = ROOT_DIR / "data" / "processed" / "val.json"
MODELS_DIR = ROOT_DIR / "nlp_pipeline" / "models"

PHONE_RE = re.compile(r"\b(0[35789])[0-9]{8}\b")
SKU_PREFIX_RE = re.compile(r"\b[A-Z]{2}\d{2}\b")


def align_bio_labels(tokens_with_spans: list[tuple[str, str, int, int]], entities: list[dict]) -> list[str]:
    """Ánh xạ danh sách entity (start, end, label) sang nhãn BIO cho từng token."""
    labels: list[str] = []
    for i, (_, _, t_start, t_end) in enumerate(tokens_with_spans):
        tag = "O"
        for ent in entities:
            e_start, e_end, e_label = ent["start"], ent["end"], ent["label"]
            if t_start >= e_start and t_end <= e_end:
                if t_start == e_start or (i > 0 and tokens_with_spans[i - 1][3] <= e_start):
                    tag = f"B-{e_label}"
                else:
                    tag = f"I-{e_label}"
                break
        labels.append(tag)
    return labels


def word2features(sent: list[tuple[str, str, int, int]], i: int, use_pos: bool = True) -> dict:
    word, pos, _, _ = sent[i]
    w_lower = word.lower()
    features = {
        "bias": 1.0,
        "word.lower()": w_lower,
        "word.isdigit()": word.isdigit(),
        "word.isupper()": word.isupper(),
        "word.istitle()": word.istitle(),
        "word.len": len(word),
        "is_phone_like": bool(PHONE_RE.fullmatch(word)),
        "is_code_like": bool(SKU_PREFIX_RE.fullmatch(word)),
    }
    if use_pos:
        features["pos"] = pos

    if i > 0:
        prev_word, prev_pos, _, _ = sent[i - 1]
        features.update(
            {
                "-1:word.lower()": prev_word.lower(),
                "-1:word.isdigit()": prev_word.isdigit(),
                "-1:word.isupper()": prev_word.isupper(),
            }
        )
        if use_pos:
            features["-1:pos"] = prev_pos
    else:
        features["BOS"] = True

    if i < len(sent) - 1:
        next_word, next_pos, _, _ = sent[i + 1]
        features.update(
            {
                "+1:word.lower()": next_word.lower(),
                "+1:word.isdigit()": next_word.isdigit(),
                "+1:word.isupper()": next_word.isupper(),
            }
        )
        if use_pos:
            features["+1:pos"] = next_pos
    else:
        features["EOS"] = True

    return features


def sent2features(sent: list[tuple[str, str, int, int]], use_pos: bool = True) -> list[dict]:
    return [word2features(sent, i, use_pos=use_pos) for i in range(len(sent))]


def bio_to_entities(raw_text: str, tokens_with_spans: list[tuple[str, str, int, int]], bio_tags: list[str]) -> list[dict]:
    """Chuyển chuỗi nhãn BIO về danh sách entity {label, text, start, end}."""
    entities: list[dict] = []
    cur_label: str | None = None
    cur_start: int | None = None
    cur_end: int | None = None

    for (_, _, start, end), tag in zip(tokens_with_spans, bio_tags):
        if tag.startswith("B-"):
            if cur_label is not None and cur_start is not None and cur_end is not None:
                entities.append(
                    {
                        "label": cur_label,
                        "text": raw_text[cur_start:cur_end],
                        "start": cur_start,
                        "end": cur_end,
                    }
                )
            cur_label = tag[2:]
            cur_start = start
            cur_end = end
        elif tag.startswith("I-") and cur_label == tag[2:]:
            cur_end = end
        else:
            if cur_label is not None and cur_start is not None and cur_end is not None:
                entities.append(
                    {
                        "label": cur_label,
                        "text": raw_text[cur_start:cur_end],
                        "start": cur_start,
                        "end": cur_end,
                    }
                )
            cur_label = None
            cur_start = None
            cur_end = None

    if cur_label is not None and cur_start is not None and cur_end is not None:
        entities.append(
            {
                "label": cur_label,
                "text": raw_text[cur_start:cur_end],
                "start": cur_start,
                "end": cur_end,
            }
        )
    return entities


def train_and_compare() -> dict:
    train_data = json.loads(TRAIN_PATH.read_text(encoding="utf-8"))
    val_data = json.loads(VAL_PATH.read_text(encoding="utf-8"))

    print("Đang tách từ & gán POS tag cho tập train/val...")
    train_sents = [pos_tag_with_spans(r["raw_text"]) for r in train_data]
    y_train = [align_bio_labels(s, r["entities"]) for s, r in zip(train_sents, train_data)]

    val_sents = [pos_tag_with_spans(r["raw_text"]) for r in val_data]
    y_val = [align_bio_labels(s, r["entities"]) for s, r in zip(val_sents, val_data)]

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    results = {}

    for use_pos, filename in [(False, "crf_no_pos.pkl"), (True, "crf_with_pos.pkl")]:
        key = "with_pos" if use_pos else "no_pos"
        X_train = [sent2features(s, use_pos=use_pos) for s in train_sents]
        X_val = [sent2features(s, use_pos=use_pos) for s in val_sents]

        crf = sklearn_crfsuite.CRF(
            algorithm="lbfgs",
            c1=0.1,
            c2=0.1,
            max_iterations=100,
            all_possible_transitions=True,
        )
        crf.fit(X_train, y_train)
        y_pred = crf.predict(X_val)

        f1 = seqeval_f1(y_val, y_pred)
        report = seqeval_report(y_val, y_pred, digits=4)

        out_path = MODELS_DIR / filename
        joblib.dump({"model": crf, "use_pos": use_pos}, out_path)
        print(f"\n=== CRF NER ({key}) ===")
        print(report)
        print(f"Entity-level F1 ({key}): {f1:.4f} | Saved -> {out_path}")

        results[key] = {
            "f1": f1,
            "report": report,
            "y_val": y_val,
            "y_pred": y_pred,
            "val_sents": val_sents,
        }

    return results


if __name__ == "__main__":
    train_and_compare()
