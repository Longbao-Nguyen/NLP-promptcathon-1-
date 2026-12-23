#!/usr/bin/env python3
"""
Đánh giá các mô hình Intent (TF-IDF + LogReg) và NER (CRF không POS & có POS)
đã huấn luyện trên train.json bằng tập kiểm thử mới: data/test_5_muc.json.
Báo cáo tổng thể + phân tách theo 5 mức độ khó (level 1 -> 5) và ví dụ dự đoán sai.
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

import joblib
from seqeval.metrics import classification_report as seqeval_report
from seqeval.metrics import f1_score as seqeval_f1
from sklearn.metrics import accuracy_score, classification_report, f1_score

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = Path(__file__).resolve().parent / "src"
MODELS_DIR = Path(__file__).resolve().parent / "models"
TEST_PATH = ROOT_DIR / "data" / "test_5_muc.json"

sys.path.insert(0, str(SRC_DIR))
from preprocess import load_teencode_dict, normalize_teencode, normalize_unicode, pos_tag_with_spans
from train_ner import align_bio_labels, sent2features


def main() -> None:
    test_data = json.loads(TEST_PATH.read_text(encoding="utf-8"))
    print(f"Loaded {len(test_data)} samples from {TEST_PATH}")

    # --- 1. INTENT EVALUATION ---
    intent_bundle = joblib.load(MODELS_DIR / "intent_model.pkl")
    vec = intent_bundle["vectorizer"]
    clf = intent_bundle["classifier"]
    teencode_dict = load_teencode_dict()

    X_test_text = [normalize_teencode(r["raw_text"], teencode_dict).lower() for r in test_data]
    y_intent_true = [r["intent"] for r in test_data]
    y_intent_pred = list(clf.predict(vec.transform(X_test_text)))

    overall_intent_f1 = f1_score(y_intent_true, y_intent_pred, average="macro")
    overall_intent_acc = accuracy_score(y_intent_true, y_intent_pred)

    print("\n================ INTENT ON test_5_muc.json ================")
    print(classification_report(y_intent_true, y_intent_pred, digits=4, zero_division=0))
    print(f"Overall Intent Macro-F1 : {overall_intent_f1:.4f}")
    print(f"Overall Intent Accuracy : {overall_intent_acc:.4f}")

    # --- 2. NER EVALUATION ---
    crf_no_pos_obj = joblib.load(MODELS_DIR / "crf_no_pos.pkl")
    crf_with_pos_obj = joblib.load(MODELS_DIR / "crf_with_pos.pkl")
    crf_no_pos = crf_no_pos_obj["model"] if isinstance(crf_no_pos_obj, dict) else crf_no_pos_obj
    crf_with_pos = crf_with_pos_obj["model"] if isinstance(crf_with_pos_obj, dict) else crf_with_pos_obj

    sents = []
    y_ner_true = []
    for r in test_data:
        text = normalize_unicode(r["raw_text"])
        toks = pos_tag_with_spans(text)
        sents.append(toks)
        y_ner_true.append(align_bio_labels(toks, r.get("entities", [])))

    X_no_pos = [sent2features(s, use_pos=False) for s in sents]
    X_with_pos = [sent2features(s, use_pos=True) for s in sents]

    y_pred_no_pos = crf_no_pos.predict(X_no_pos)
    y_pred_with_pos = crf_with_pos.predict(X_with_pos)

    f1_no_pos = seqeval_f1(y_ner_true, y_pred_no_pos)
    f1_with_pos = seqeval_f1(y_ner_true, y_pred_with_pos)

    print("\n================ NER ON test_5_muc.json ================")
    print(f"CRF không POS : Entity-level F1 = {f1_no_pos:.4f}")
    print(f"CRF có POS    : Entity-level F1 = {f1_with_pos:.4f}")
    print(f"Chênh lệch    : {f1_with_pos - f1_no_pos:+.4f}")
    print("\n--- Chi tiết theo thực thể (CRF có POS) ---")
    print(seqeval_report(y_ner_true, y_pred_with_pos, digits=4, zero_division=0))

    # --- 3. BREAKDOWN BY LEVEL (1..5) ---
    by_level = defaultdict(list)
    for idx, r in enumerate(test_data):
        by_level[r.get("level", "unknown")].append(idx)

    print("\n================ PHÂN TÁCH THEO 5 MỨC ĐỘ KHÓ ================")
    print(f"{'Level':<8} {'Count':>6} {'Intent Acc':>12} {'Intent F1':>12} {'NER(noPOS)':>12} {'NER(+POS)':>12}")
    print("-" * 66)
    for lvl in sorted(by_level.keys(), key=lambda x: (str(x))):
        idxs = by_level[lvl]
        yt_i = [y_intent_true[i] for i in idxs]
        yp_i = [y_intent_pred[i] for i in idxs]
        acc_i = accuracy_score(yt_i, yp_i)
        f1_i = f1_score(yt_i, yp_i, average="macro", zero_division=0)

        yt_n = [y_ner_true[i] for i in idxs]
        yp_n0 = [y_pred_no_pos[i] for i in idxs]
        yp_n1 = [y_pred_with_pos[i] for i in idxs]
        f1_n0 = seqeval_f1(yt_n, yp_n0)
        f1_n1 = seqeval_f1(yt_n, yp_n1)

        print(f"Level {lvl:<2} {len(idxs):>6} {acc_i:>12.4f} {f1_i:>12.4f} {f1_n0:>12.4f} {f1_n1:>12.4f}")

    # --- 4. SAMPLE ERRORS ---
    print("\n--- MỘT SỐ LỖI INTENT TIÊU BIỂU (tối đa 5) ---")
    err_i = 0
    for r, yt, yp in zip(test_data, y_intent_true, y_intent_pred):
        if yt != yp:
            err_i += 1
            if err_i <= 5:
                print(f"  [L{r.get('level')}] {r['raw_text']!r} | True={yt} -> Pred={yp}")
    print(f"  Tổng lỗi Intent: {err_i}/{len(test_data)}")

    print("\n--- MỘT SỐ LỖI NER TIÊU BIỂU (CRF có POS, tối đa 5) ---")
    err_n = 0
    for r, sent, yt, yp in zip(test_data, sents, y_ner_true, y_pred_with_pos):
        if yt != yp:
            err_n += 1
            if err_n <= 5:
                diffs = [f"{tok}({t}->{p})" for (tok, _, _, _), t, p in zip(sent, yt, yp) if t != p]
                print(f"  [L{r.get('level')}] {r['raw_text']!r}")
                print(f"      Sai lệch: {', '.join(diffs[:8])}")
    print(f"  Tổng câu có lỗi NER: {err_n}/{len(test_data)}")


if __name__ == "__main__":
    main()
