import io
import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from PIL import Image, ImageDraw
from pypdf import PdfReader

from backend.services.ocr_service import (
    CANDIDATE_GEMINI_MODELS,
    _detect_sideways_rotation_angle,
    _prepare_image_bytes_for_ocr,
    normalize_image_orientation,
    transcribe_with_gemini,
)
from backend.services.pdf_service import (
    _render_chart_to_drawing,
    _sanitize_for_helvetica,
    generate_notebook_pdf,
)


class TestOcrAndPdfFixes(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_candidate_models_keep_fast_flash_lite_first(self):
        self.assertEqual(CANDIDATE_GEMINI_MODELS[0], "gemini-3.5-flash-lite")
        self.assertIn("gemini-3.6-flash", CANDIDATE_GEMINI_MODELS)

    def test_large_image_is_capped_to_2048px_for_ocr(self):
        path = os.path.join(self.temp_dir.name, "large.jpg")
        img = Image.new("RGB", (4000, 3000), color="white")
        img.save(path, format="JPEG")
        raw_bytes, mime = _prepare_image_bytes_for_ocr(path)
        self.assertEqual(mime, "image/jpeg")
        with Image.open(io.BytesIO(raw_bytes)) as prepared:
            self.assertLessEqual(max(prepared.size), 2048)

    @patch("backend.services.ocr_service.log_llm_telemetry")
    @patch("google.genai.Client")
    def test_transcribe_with_gemini_sets_timeout_on_fast_model(self, mock_client_cls, _mock_telemetry):
        path = os.path.join(self.temp_dir.name, "sample.jpg")
        Image.new("RGB", (400, 500), color="white").save(path, format="JPEG")

        mock_interaction = MagicMock()
        mock_interaction.output_text = "# Sample Heading\nContent line."
        mock_client = mock_client_cls.return_value
        mock_client.interactions.create.return_value = mock_interaction

        result = transcribe_with_gemini(path, api_key="fake-key")
        self.assertEqual(result, "# Sample Heading\nContent line.")
        mock_client_cls.assert_called_once_with(api_key="fake-key", http_options={"timeout": 20000})
        call_kwargs = mock_client.interactions.create.call_args.kwargs
        self.assertEqual(call_kwargs["model"], "gemini-3.5-flash-lite")
        self.assertEqual(call_kwargs["timeout"], 20.0)

    def test_exif_transpose_fixes_rotated_jpeg(self):
        path = os.path.join(self.temp_dir.name, "exif_rotated.jpg")
        img = Image.new("RGB", (600, 400), color="white")
        exif = img.getexif()
        exif[274] = 6  # Rotate 90 deg CW to become portrait 400x600
        img.save(path, format="JPEG", exif=exif.tobytes())

        changed = normalize_image_orientation(path, save_back=True)
        self.assertTrue(changed)
        with Image.open(path) as fixed:
            self.assertEqual(fixed.size, (400, 600))

    def test_sideways_ruled_page_detection_and_upright_preservation(self):
        sideways = Image.new("L", (640, 440), color=245)
        draw = ImageDraw.Draw(sideways)
        for x in range(40, 620, 22):
            draw.line((x, 20, x, 420), fill=40, width=3)
        angle = _detect_sideways_rotation_angle(sideways)
        self.assertIn(angle, (90, 270))

        sideways_path = os.path.join(self.temp_dir.name, "sideways.jpg")
        sideways.convert("RGB").save(sideways_path, format="JPEG")
        raw_bytes, mime = _prepare_image_bytes_for_ocr(sideways_path)
        self.assertEqual(mime, "image/jpeg")
        with Image.open(io.BytesIO(raw_bytes)) as upright:
            self.assertEqual(upright.size, (440, 640))

        upright_wide = Image.new("L", (640, 440), color=245)
        draw_u = ImageDraw.Draw(upright_wide)
        for y in range(30, 410, 22):
            draw_u.line((20, y, 620, y), fill=40, width=3)
        self.assertEqual(_detect_sideways_rotation_angle(upright_wide), 0)

    def test_helvetica_sanitization_removes_unsupported_glyphs(self):
        cleaned = _sanitize_for_helvetica("Point (x\u0304, y\u0304) with w\u2081 &nbsp; \u2192 10\u2079")
        self.assertIn("x_bar", cleaned)
        self.assertIn("y_bar", cleaned)
        self.assertIn("w1", cleaned)
        self.assertIn("->", cleaned)
        self.assertNotIn("\u25a0", cleaned)

    def test_chart_drawings_support_all_five_types(self):
        specs = [
            {
                "type": "line",
                "title": "Overfitting vs Underfitting",
                "xLabel": "Model Complexity",
                "yLabel": "Prediction Error",
                "series": [
                    {"name": "Train", "smooth": True, "points": [[1, 8], [4, 2], [8, 0.5]]},
                    {"name": "Test", "smooth": True, "areaFill": True, "points": [[1, 8.5], [4, 2.6], [8, 7.5]]},
                ],
            },
            {
                "type": "scatter",
                "title": "Hyperplane & Curved Boundary",
                "xLabel": "Accuracy",
                "yLabel": "Interpretability",
                "crosshairs": {"x": 5, "y": 5, "xLabel": "x_bar", "yLabel": "y_bar"},
                "trendLine": [[1, 9], [3, 6], [5, 5], [7, 3], [9, 2]],
                "series": [
                    {"name": "Class 1", "points": [[1, 8], [2, 7]]},
                    {"name": "Class 2", "points": [[7, 2], [8, 1]]},
                ],
                "pointLabels": [{"x": 2, "y": 8, "label": "Linear Regression"}, {"x": 8, "y": 2, "label": "Deep NN"}],
            },
            {
                "type": "boxplot",
                "title": "IQR & Outliers",
                "axisLabel": "Distribution",
                "boxes": [{"label": "X", "min": 10, "q1": 25, "median": 50, "q3": 75, "max": 90, "outliers": [105]}],
            },
            {"type": "bar", "title": "Histogram", "labels": ["A", "B", "C"], "values": [10, 25, 15]},
            {"type": "vectors", "title": "Dot Product", "vectors": [{"label": "w1", "x": 3, "y": 4}, {"label": "w2", "x": 5, "y": 0}], "angleLabel": "theta"},
        ]
        for spec in specs:
            drawing = _render_chart_to_drawing(json.dumps(spec))
            self.assertIsNotNone(drawing, f"Failed drawing for chart type {spec['type']}")

    def test_notebook_pdf_handles_br_tables_math_charts_and_bullets(self):
        page_content = """# Chi-Square & $R^2$ Plots

1. First numbered item
2. Second numbered item

- **Key Insight:** Verified totals match $x_i^2$, $x_{bar}$, and $\\pm \\frac{\\sqrt{6}}{\\sqrt{n_i + n_{i+1}}}$ with P < 0.05 & $10^9$.

---

| Hypothesis | H_0 True | H_0 False |
| --- | --- | --- |
| Reject $H_0$ | Type I error<br>Prob = $\\alpha$ | Correct<br>Prob = $1 - \\beta$ |

$$\\text{Precision} = \\frac{TP}{TP + FP}$$

$$\\begin{cases} 0 & \\text{if invalid} \\\\ \\text{dist} & \\text{if valid} \\end{cases}$$

```chart
{"type": "scatter", "title": "Non-linear vs Zero Correlation", "xLabel": "X", "yLabel": "Y", "series": [{"name": "Class A", "points": [[1,5],[2,2],[3,1]]}, {"name": "Class B", "points": [[6,4],[7,1],[8,2]]}], "trendLine": [[1,4],[4,3],[8,2]]}
```

```mermaid
flowchart TD
    direction LR
    A[(Data)] --> B[(Sample 1)] --> M1[Model 1]
    A --> C[(Sample 2)] --> M2[Model 2]
    style A fill:#f9f
```
"""
        nb = {
            "title": "Audit & <Verification> Notebook",
            "subject_tag": "AI & ML",
            "pages": [{"page_number": 1, "title": "Chi-Square & <Plots>", "content": page_content}],
        }
        buf = io.BytesIO()
        generate_notebook_pdf(nb, buf)
        pdf_bytes = buf.getvalue()
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        reader = PdfReader(io.BytesIO(pdf_bytes))
        extracted = "\n".join(page.extract_text() or "" for page in reader.pages)

        self.assertIn("Key Insight:", extracted)
        self.assertNotIn("Key Insight:**", extracted)
        self.assertNotIn("SUPOPEN", extracted)
        self.assertNotIn("SUBOPEN", extracted)
        self.assertNotIn("<b>1.</b>", extracted)
        self.assertNotIn("<br>", extracted)
        self.assertNotIn("begin{cases}", extracted)
        self.assertNotIn("frac{", extracted)
        self.assertIn("TP + FP", extracted)
        self.assertIn("Non-linear vs Zero Correlation", extracted)
        self.assertIn("[Diagram]", extracted)
        self.assertIn("Data -> Sample 2 -> Model 2", extracted)
        self.assertNotIn("direction LR", extracted)
        self.assertNotIn("style A", extracted)
        self.assertNotIn("```chart", extracted)
        self.assertNotIn("&nbsp;", extracted)
        self.assertNotIn("\u25a0", extracted)
        self.assertNotIn("\n•\n", extracted)


if __name__ == "__main__":
    unittest.main()
