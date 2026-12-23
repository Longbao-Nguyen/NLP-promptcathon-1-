#!/usr/bin/env python3
"""
Ghép trọn luồng Module 2:
Raw Comment -> Tiền xử lý & POS -> Intent -> NER (CRF + Regex) -> Ghép thuộc tính & Khớp Catalog -> Cập nhật DB -> JSON Output
"""

from pathlib import Path

import joblib

from entity_matcher import CatalogMatcher, group_entities_to_items, merge_regex_entities
from order_manager import OrderManager, classify_comment
from preprocess import load_teencode_dict, normalize_teencode, normalize_unicode, pos_tag_with_spans
from train_ner import bio_to_entities, sent2features

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
MODELS_DIR = ROOT_DIR / "nlp_pipeline" / "models"
DEFAULT_DB_PATH = ROOT_DIR / "database" / "livestream.db"


class LivestreamPipeline:
    def __init__(
        self,
        db_path: Path = DEFAULT_DB_PATH,
        intent_model_path: Path = MODELS_DIR / "intent_model.pkl",
        ner_model_path: Path = MODELS_DIR / "crf_with_pos.pkl",
    ):
        self.teencode_dict = load_teencode_dict()
        intent_bundle = joblib.load(intent_model_path)
        self.vectorizer = intent_bundle["vectorizer"]
        self.intent_clf = intent_bundle["classifier"]

        ner_bundle = joblib.load(ner_model_path)
        self.ner_crf = ner_bundle["model"]
        self.ner_use_pos = ner_bundle.get("use_pos", True)

        self.matcher = CatalogMatcher(db_path)
        self.order_manager = OrderManager(db_path, self.matcher)

    def predict_intent(self, raw_text: str) -> str:
        norm = normalize_teencode(raw_text, self.teencode_dict).lower()
        X = self.vectorizer.transform([norm])
        return str(self.intent_clf.predict(X)[0])

    def predict_entities(self, raw_text: str) -> list[dict]:
        text = normalize_unicode(raw_text)
        tokens_with_spans = pos_tag_with_spans(text)
        if not tokens_with_spans:
            return []
        feats = sent2features(tokens_with_spans, use_pos=self.ner_use_pos)
        bio_tags = self.ner_crf.predict_single(feats)
        crf_ents = bio_to_entities(text, tokens_with_spans, bio_tags)
        return merge_regex_entities(text, crf_ents, self.matcher.valid_sku_prefixes, self.matcher.valid_colors)

    def process_comment(self, comment: dict) -> dict:
        """
        Đầu vào: {"user_id": ..., "content" (hoặc "raw_text"): ..., "timestamp": (optional)}
        Đầu ra: JSON kết quả trích xuất & trạng thái đơn hàng.
        """
        user_id = str(comment["user_id"])
        raw_text = normalize_unicode(comment.get("content") or comment.get("raw_text") or "")
        timestamp = comment.get("timestamp")

        intent = self.predict_intent(raw_text)
        entities = self.predict_entities(raw_text)
        grouped = group_entities_to_items(entities, raw_text)
        matched_items = [self.matcher.match_item(it) for it in grouped["items"]]
        parsed = {
            "phone": grouped["phone"],
            "address": grouped["address"],
            "items": matched_items,
        }

        order_res = self.order_manager.apply(
            user_id=user_id,
            raw_text=raw_text,
            intent=intent,
            entities=entities,
            parsed=parsed,
            timestamp=timestamp,
        )

        if order_res.get("order_id"):
            order_res["items"] = self.order_manager.get_items(order_res["order_id"])

        return {
            "user_id": user_id,
            "timestamp": timestamp,
            "raw_text": raw_text,
            "intent": intent,
            "entities": entities,
            "parsed": parsed,
            "order": order_res,
            "phan_loai": classify_comment(order_res),
        }
