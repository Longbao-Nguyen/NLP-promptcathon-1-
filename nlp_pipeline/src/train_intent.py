#!/usr/bin/env python3
"""
Huấn luyện & đánh giá mô hình phân loại Ý định (Intent):
- Đặc trưng: TfidfVectorizer(ngram_range=(1, 2), min_df=2) trên văn bản đã chuẩn hóa teencode
- Mô hình: LogisticRegression(class_weight="balanced", max_iter=1000)
- Lưu mô hình: nlp_pipeline/models/intent_model.pkl
"""

import json
from pathlib import Path

import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, f1_score

from preprocess import load_teencode_dict, normalize_teencode

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
TRAIN_PATH = ROOT_DIR / "data" / "processed" / "train.json"
VAL_PATH = ROOT_DIR / "data" / "processed" / "val.json"
MODEL_PATH = ROOT_DIR / "nlp_pipeline" / "models" / "intent_model.pkl"


def load_data(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def train_and_evaluate() -> dict:
    teencode_dict = load_teencode_dict()
    train_data = load_data(TRAIN_PATH)
    val_data = load_data(VAL_PATH)

    X_train = [normalize_teencode(r["raw_text"], teencode_dict).lower() for r in train_data]
    y_train = [r["intent"] for r in train_data]

    X_val = [normalize_teencode(r["raw_text"], teencode_dict).lower() for r in val_data]
    y_val = [r["intent"] for r in val_data]

    vectorizer = TfidfVectorizer(ngram_range=(1, 2), min_df=2)
    X_train_vec = vectorizer.fit_transform(X_train)
    X_val_vec = vectorizer.transform(X_val)

    clf = LogisticRegression(class_weight="balanced", max_iter=1000, random_state=42)
    clf.fit(X_train_vec, y_train)

    y_pred = clf.predict(X_val_vec)
    macro_f1 = f1_score(y_val, y_pred, average="macro")
    report = classification_report(y_val, y_pred, digits=4)

    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"vectorizer": vectorizer, "classifier": clf}, MODEL_PATH)

    print("=== INTENT CLASSIFICATION (VAL SET) ===")
    print(report)
    print(f"Macro-F1: {macro_f1:.4f}")
    print(f"Saved model -> {MODEL_PATH}")

    return {"macro_f1": macro_f1, "report": report, "y_val": y_val, "y_pred": list(y_pred)}


if __name__ == "__main__":
    train_and_evaluate()
