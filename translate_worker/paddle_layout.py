"""PP-DocLayoutV4 ONNX as a local layout provider for BabelDOC's PDF text layer."""
import hashlib
import os
from pathlib import Path
import sys

MODEL = "PP-DocLayoutV4"
WEIGHTS = MODEL + ".onnx"
URL = ("https://huggingface.co/PaddlePaddle/PP-DocLayoutV4_onnx/resolve/"
       "beb3488e0d7f3a3610d5dc9c2277de8fbdf40d1c/inference.onnx")
SHA256 = "47e158c877ba082674a00463e01a52aa84917f3ba5a2c77731688c85eb4b6e75"

# The class order, resize and score threshold come from the same revision's inference.yml.
# Keep captions and notes translatable. Preserve references only on request.
LABELS = (
    "abstract", "algorithm", "aside_text", "chart", "content", "display_formula",
    "doc_title", "figure_title", "footer", "footer_image", "footnote", "formula_number",
    "header", "header_image", "image", "inline_formula", "number", "paragraph_title",
    "reference", "reference_content", "seal", "table", "text", "vertical_text", "vision_footnote",
)
TYPES = {
    "chart": "figure", "image": "figure", "seal": "figure", "table": "table",
    "doc_title": "title", "paragraph_title": "title", "figure_title": "figure_caption",
    "display_formula": "isolate_formula", "formula_number": "isolate_formula",
    "inline_formula": "formula", "vision_footnote": "table_footnote",
    "footer": "abandon", "header": "abandon", "number": "abandon",
    "footer_image": "abandon", "header_image": "abandon",
}


def verified_path():
    if getattr(sys, "frozen", False):
        path = Path(sys.executable).parent / WEIGHTS
    else:
        path = Path(os.environ.get("PAPERSAIL_LAYOUT_MODEL",
                                   Path(__file__).resolve().parents[1] / "dist" / "BabelDocWorker" / WEIGHTS))
    if not path.is_file():
        raise FileNotFoundError(f"缺少 {WEIGHTS}，请重新安装完整引擎包。")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SHA256:
            raise ValueError(f"{WEIGHTS} 校验失败，请重新安装完整引擎包。")
    return path


def kind(index, keep_references):
    label = LABELS[index]
    if keep_references and label in ("reference", "reference_content"):
        return "isolate_formula"
    return TYPES.get(label, "plain text")


def rectangle(quad, width, height):
    xs, ys = quad[::2], quad[1::2]
    x0, y0 = max(0, min(xs)), max(0, min(ys))
    x1, y1 = min(width, max(xs)), min(height, max(ys))
    if x1 > x0 and y1 > y0:
        return x0, y0, x1, y1


def ordered_result(names, boxes):
    from babeldoc.docvision.base_doclayout import YoloResult
    # YoloResult sorts its input in place by score. Preserve the decoded reading
    # order without changing any confidence used by the downstream parser.
    result = YoloResult(names, boxes=[])
    result.boxes.extend(boxes)
    return result


class PaddleLayout:
    stride = 32

    def __init__(self, keep_references=False):
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.log_severity_level = 3  # exported graph contains unused initializers
        self.session = ort.InferenceSession(str(verified_path()), sess_options=options,
                                            providers=["CPUExecutionProvider"])
        self.names = {i: kind(i, keep_references) for i in range(len(LABELS))}

    def predict(self, geometry):
        import cv2
        import numpy as np
        from babeldoc.docvision.base_doclayout import YoloBox
        from translate_worker.paddle_order import compute_reading_order

        rgb = geometry.image
        height, width = rgb.shape[:2]
        image = cv2.resize(rgb, (800, 800), interpolation=cv2.INTER_CUBIC)
        rows, count, queries, relative, adjacent, _ = self.session.run(None, {
            "image": image.transpose(2, 0, 1)[None].astype(np.float32) / 255,
            "im_shape": np.array([[800, 800]], dtype=np.float32),
            "scale_factor": np.array([[800 / height, 800 / width]], dtype=np.float32),
        })
        # The graph already projects the quadrilaterals to raster pixels.
        # Select the highest confidence label for each query before ordering.
        chosen = {}
        for i in rows[:int(count[0]), 1].argsort()[::-1]:
            label, score = rows[i, :2]
            if score < 0.5:
                break
            query = int(queries[0, i])
            rect = rectangle(rows[i, 2:], width, height)
            if rect and query not in chosen:
                coords = tuple(np.float32(geometry.px_len_to_pt(v, axis))
                               for v, axis in zip(rect, "xyxy"))
                chosen[query] = YoloBox(xyxy=coords, conf=score, cls=int(label))
        ranks = compute_reading_order(np.array(list(chosen), dtype=np.int64), relative[0], adjacent[0])
        boxes = list(chosen.values())
        return ordered_result(self.names, [boxes[i] for i in ranks.argsort()])

    def handle_document(self, pages, mupdf_doc, config, save_debug_image):
        from babeldoc.format.pdf.document_il.utils.raster_geometry import with_target_long_edge
        for page in pages:
            config.raise_if_cancelled()
            geometry = with_target_long_edge(mupdf_doc[page.page_number], 72, 1024, normalize_rotation=True)
            result = self.predict(geometry)
            save_debug_image(geometry.image[:, :, ::-1], result, page.page_number + 1)
            yield page, result
