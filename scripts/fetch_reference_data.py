#!/usr/bin/env python3
"""
Tải dữ liệu nền từ Hugging Face Datasets Server API về thư mục data/raw/:
1. ViLexNorm (uit-nlp/ViLexNorm) -> trích xuất từ điển teencode_dict.json
2. Dữ liệu bình luận TMĐT/MXH tiếng Việt -> lọc 100-150 câu tự nhiên
   phục vụ nhóm HOI_THONG_TIN và KHAC -> ecommerce_comments.json
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT_DIR / "data" / "raw"

HF_ROWS_API = "https://datasets-server.huggingface.co/rows"
HF_SPLITS_API = "https://datasets-server.huggingface.co/splits"

# Từ điển teencode livestream cơ bản để bổ sung/đảm bảo luôn có các từ khóa domain
DOMAIN_TEENCODE = {
    "ko": "không",
    "k": "không",
    "kh": "không",
    "khum": "không",
    "hk": "không",
    "sz": "size",
    "dc": "được",
    "đc": "được",
    "dk": "được",
    "e": "em",
    "c": "chị",
    "cj": "chị",
    "a": "anh",
    "ib": "inbox",
    "nt": "nhắn tin",
    "sdt": "số điện thoại",
    "sđt": "số điện thoại",
    "đc": "địa chỉ",
    "dchi": "địa chỉ",
    "bn": "bao nhiêu",
    "nhiu": "nhiêu",
    "bnhiu": "bao nhiêu",
    "vs": "với",
    "z": "vậy",
    "v": "vậy",
    "ak": "ạ",
    "ạk": "ạ",
    "nhe": "nhé",
    "nha": "nhé",
    "iu": "yêu",
    "cx": "cũng",
    "cg": "cũng",
    "mik": "mình",
    "mk": "mình",
    "mn": "mọi người",
    "sp": "sản phẩm",
    "sl": "số lượng",
    "q1": "Quận 1",
    "q2": "Quận 2",
    "q3": "Quận 3",
    "q4": "Quận 4",
    "q5": "Quận 5",
    "q7": "Quận 7",
    "q10": "Quận 10",
    "q12": "Quận 12",
    "hcm": "Hồ Chí Minh",
    "sg": "Sài Gòn",
    "hn": "Hà Nội",
    "đn": "Đà Nẵng",
    "bt": "Bình Thạnh",
    "gv": "Gò Vấp",
    "td": "Thủ Đức",
    "tb": "Tân Bình",
    "freeship": "miễn phí vận chuyển",
    "fs": "freesize",
    "rep": "trả lời",
    "check": "kiểm tra",
    "order": "đặt hàng",
    "cancel": "hủy",
}


def http_get_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; LivestreamDataPipeline/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_hf_rows(dataset: str, config: str, split: str, max_rows: int = 500) -> list[dict]:
    rows = []
    offset = 0
    batch_size = 100
    while offset < max_rows:
        length = min(batch_size, max_rows - offset)
        params = urllib.parse.urlencode(
            {
                "dataset": dataset,
                "config": config,
                "split": split,
                "offset": offset,
                "length": length,
            }
        )
        url = f"{HF_ROWS_API}?{params}"
        data = http_get_json(url)
        batch = data.get("rows", [])
        if not batch:
            break
        rows.extend(item["row"] for item in batch if "row" in item)
        if len(batch) < length:
            break
        offset += length
    return rows


def get_first_split(dataset: str) -> tuple[str, str] | None:
    params = urllib.parse.urlencode({"dataset": dataset})
    try:
        data = http_get_json(f"{HF_SPLITS_API}?{params}")
        splits = data.get("splits", [])
        if not splits:
            return None
        # Ưu tiên split train
        for s in splits:
            if s.get("split") == "train":
                return s["config"], s["split"]
        return splits[0]["config"], splits[0]["split"]
    except Exception:
        return None


def fetch_vilexnorm() -> dict[str, str]:
    """Tải ViLexNorm từ Hugging Face và trích xuất cặp teencode -> chuẩn."""
    candidates = ["visolex/ViLexNorm", "SEACrowd/vilexnorm", "uit-nlp/ViLexNorm"]
    print("[1/2] Đang tải ViLexNorm từ Hugging Face...")
    teencode_counts: dict[str, Counter] = defaultdict(Counter)
    raw_rows = []
    source_used = None

    for dataset_name in candidates:
        split_info = get_first_split(dataset_name)
        if not split_info:
            continue
        config, split = split_info
        try:
            raw_rows = fetch_hf_rows(dataset_name, config, split, max_rows=600)
            if raw_rows:
                source_used = f"{dataset_name} ({config}/{split})"
                print(f"  -> Đã tải {len(raw_rows)} dòng từ {source_used}.")
                break
        except Exception as exc:
            print(f"  -> Cảnh báo: Không tải được rows từ {dataset_name}: {exc}")

    if not raw_rows:
        print("  -> Cảnh báo: Không tải được ViLexNorm từ Hugging Face, dùng từ điển mặc định.")

    if raw_rows:
        (RAW_DIR / "vilexnorm_raw.json").write_text(
            json.dumps(raw_rows, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        for row in raw_rows:
            orig = row.get("original") or row.get("input") or row.get("text") or ""
            norm = row.get("normalized") or row.get("output") or row.get("target") or ""
            if not isinstance(orig, str) or not isinstance(norm, str):
                continue
            orig_tokens = orig.strip().split()
            norm_tokens = norm.strip().split()
            # Khớp trực tiếp khi số lượng token bằng nhau
            if len(orig_tokens) == len(norm_tokens):
                for o_tok, n_tok in zip(orig_tokens, norm_tokens):
                    o_clean = o_tok.strip(".,!?;:\"'()[]").lower()
                    n_clean = n_tok.strip(".,!?;:\"'()[]").lower()
                    if (
                        o_clean
                        and n_clean
                        and o_clean != n_clean
                        and len(o_clean) <= 15
                        and not o_clean.isdigit()
                    ):
                        teencode_counts[o_clean][n_clean] += 1

    teencode_dict = {}
    for k, counter in teencode_counts.items():
        best_norm, _ = counter.most_common(1)[0]
        teencode_dict[k] = best_norm

    # Gộp với từ điển domain livestream
    merged = {**teencode_dict, **DOMAIN_TEENCODE}
    out_path = RAW_DIR / "teencode_dict.json"
    out_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  -> Đã lưu {len(merged)} mục từ điển teencode vào {out_path}")
    return merged


def fetch_ecommerce_comments() -> list[dict]:
    """
    Tải bình luận TMĐT/MXH tiếng Việt từ Hugging Face.
    Thử lần lượt các dataset công khai phổ biến, lọc 100-150 câu tự nhiên
    cho HOI_THONG_TIN và KHAC.
    """
    candidates = [
        ("uitnlp/vietnamese_students_feedback", "sentence"),
        ("tarudesu/ViCTSD", "Comment"),
        ("sepidmnorozy/Vietnamese_sentiment", "text"),
        ("tmnam20/ViGLUE", "sentence"),
    ]

    print("[2/2] Đang tải bình luận TMĐT/MXH tiếng Việt từ Hugging Face...")
    collected = []
    source_used = None

    for ds_name, text_col_hint in candidates:
        split_info = get_first_split(ds_name)
        if not split_info:
            continue
        config, split = split_info
        try:
            rows = fetch_hf_rows(ds_name, config, split, max_rows=300)
            if not rows:
                continue
            source_used = f"{ds_name} ({config}/{split})"
            print(f"  -> Đã tải {len(rows)} dòng từ {source_used}.")
            # Tìm cột văn bản phù hợp
            sample_keys = list(rows[0].keys())
            text_col = text_col_hint if text_col_hint in sample_keys else None
            if not text_col:
                for k in sample_keys:
                    if isinstance(rows[0][k], str) and len(rows[0][k]) > 5:
                        text_col = k
                        break
            if not text_col:
                continue

            seen = set()
            for row in rows:
                txt = str(row.get(text_col, "")).strip()
                txt = re.sub(r"\s+", " ", txt)
                if not txt or len(txt) < 8 or len(txt) > 140:
                    continue
                if txt.lower() in seen:
                    continue
                seen.add(txt.lower())
                is_question = "?" in txt or any(
                    w in txt.lower()
                    for w in ["bao nhiêu", "không", "ko", "nhỉ", "sao", "ở đâu", "mấy", "có "]
                )
                collected.append(
                    {
                        "source": ds_name,
                        "text": txt,
                        "suggested_intent": "HOI_THONG_TIN" if is_question else "KHAC",
                    }
                )
                if len(collected) >= 140:
                    break
            if len(collected) >= 100:
                break
        except Exception as exc:
            print(f"  -> Bỏ qua {ds_name}: {exc}")

    out_path = RAW_DIR / "ecommerce_comments.json"
    out_path.write_text(json.dumps(collected, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  -> Đã lưu {len(collected)} bình luận tham khảo vào {out_path} (nguồn: {source_used})")
    return collected


def main() -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    fetch_vilexnorm()
    fetch_ecommerce_comments()


if __name__ == "__main__":
    main()
